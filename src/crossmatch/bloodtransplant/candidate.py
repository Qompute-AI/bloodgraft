"""Candidates: the Blood port as seen through the C ABI that `blood build --emit-header` gives.

A candidate is anything that can answer the same calls as the C function. In production it
is a Blood cdylib loaded with ctypes; in tests it can be any shared library with the same
exports. Blood traps (overflow, division by zero, bounds) return zero and set a thread-local
trap code, which is read after every call.
"""

from __future__ import annotations

import ctypes
import dataclasses as dc
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from ..model import CFunction


class CandidateError(RuntimeError):
    pass


@dc.dataclass(frozen=True)
class CandidateResult:
    status: str  # ok | trap
    value: Any = None
    detail: str = ""


class Candidate(Protocol):
    def prepare(self) -> None: ...

    def call_all(self, cases: Sequence[tuple[Any, ...]]) -> list[CandidateResult]: ...


class DylibCandidate:
    def __init__(self, library: Path | str, fn: CFunction, symbol: str | None = None) -> None:
        self.library = Path(library)
        self.fn = fn
        self.symbol = symbol or fn.export_symbol
        self._lib: ctypes.CDLL | None = None
        self._f: Any = None

    def prepare(self) -> None:
        if self._f is not None:
            return
        try:
            lib = ctypes.CDLL(str(self.library))
        except OSError as exc:
            raise CandidateError(f"cannot load {self.library}: {exc}") from exc
        try:
            f = getattr(lib, self.symbol)
        except AttributeError as exc:
            raise CandidateError(
                f"{self.library.name} does not export `{self.symbol}`"
            ) from exc
        f.argtypes = [p.ctype.ctypes_type for p in self.fn.params]
        f.restype = self.fn.ret.ctypes_type
        self._lib, self._f = lib, f
        self._trap_code = getattr(lib, "blood_last_trap_code", None)
        if self._trap_code is not None:
            self._trap_code.restype = ctypes.c_int32
            self._trap_code.argtypes = []
        self._trap_msg = getattr(lib, "blood_last_trap_msg", None)
        if self._trap_msg is not None:
            self._trap_msg.restype = ctypes.c_char_p
            self._trap_msg.argtypes = []

    def call_all(self, cases: Sequence[tuple[Any, ...]]) -> list[CandidateResult]:
        self.prepare()
        out = []
        for args in cases:
            value = self._f(*args)
            code = self._trap_code() if self._trap_code else 0
            if code:
                msg = self._trap_msg() if self._trap_msg else None
                text = msg.decode("utf-8", "replace") if msg else f"trap code {code}"
                out.append(CandidateResult("trap", detail=f"trap {code}: {text}"))
            else:
                out.append(CandidateResult("ok", value))
        return out
