"""Candidates: the Blood port as seen through the C ABI that `blood build --emit-header` gives.

A candidate is anything that can answer the same calls as the C function. In production it
is a Blood cdylib; in tests it can be any shared library with the same exports. Blood traps
(overflow, division by zero, bounds) return zero and set a thread-local trap code, which the
worker reads after every call.

Calls run in a child process (`worker.py`). A port that crashes or hangs is reported as a
failing input, not as a dead Crossmatch.
"""

from __future__ import annotations

import dataclasses as dc
import json
import select
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Any, Protocol

from ..model import CFunction
from .values import decode, encode


class CandidateError(RuntimeError):
    pass


@dc.dataclass(frozen=True)
class CandidateResult:
    status: str  # ok | trap | crash | hang | skipped
    value: Any = None
    detail: str = ""


class Candidate(Protocol):
    def prepare(self) -> None: ...

    def call_all(self, cases: Sequence[tuple[Any, ...]]) -> list[CandidateResult]: ...


def _spec(fn: CFunction) -> str:
    def t(c):
        return {"kind": c.kind, "bits": c.bits, "signed": c.signed, "text": c.text}

    return json.dumps({"params": [t(p.ctype) for p in fn.params], "ret": t(fn.ret)})


class _Worker:
    def __init__(self, library: Path, symbol: str, spec: str) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "crossmatch.bloodtransplant.worker", str(library), symbol, spec],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            bufsize=1,
        )
        self.out: IO[str] = self.proc.stdout  # type: ignore[assignment]
        self.inp: IO[str] = self.proc.stdin  # type: ignore[assignment]

    def readline(self, timeout: float) -> str | None:
        ready, _, _ = select.select([self.out], [], [], timeout)
        if not ready:
            return None
        return self.out.readline()

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        for f in (self.inp, self.out):
            try:
                f.close()
            except OSError:
                pass


class DylibCandidate:
    def __init__(
        self,
        library: Path | str,
        fn: CFunction,
        symbol: str | None = None,
        timeout: float = 5.0,
        max_failures: int = 5,
    ) -> None:
        self.library = Path(library)
        self.fn = fn
        self.symbol = symbol or fn.export_symbol
        self.timeout = timeout
        self.max_failures = max_failures
        self._spec = _spec(fn)

    def _start(self) -> _Worker:
        w = _Worker(self.library, self.symbol, self._spec)
        line = w.readline(60.0)
        if line is None or not line.startswith("ready"):
            w.kill()
            detail = (line or "worker did not start").strip()
            raise CandidateError(
                detail[6:] if detail.startswith("error ") else
                f"{self.library.name} cannot be used: {detail}"
            )
        return w

    def prepare(self) -> None:
        if not self.library.exists():
            raise CandidateError(f"{self.library} does not exist")
        self._start().kill()

    def call_all(self, cases: Sequence[tuple[Any, ...]]) -> list[CandidateResult]:
        out: list[CandidateResult] = []
        failures = 0
        worker: _Worker | None = None
        try:
            for case in cases:
                if failures >= self.max_failures:
                    out.append(CandidateResult("skipped"))
                    continue
                if worker is None:
                    worker = self._start()
                line_in = " ".join(
                    encode(p.ctype, v) for p, v in zip(self.fn.params, case, strict=True)
                )
                try:
                    worker.inp.write(line_in + "\n")
                    worker.inp.flush()
                except BrokenPipeError:
                    reply = ""
                else:
                    reply = worker.readline(self.timeout)
                if reply is None:
                    out.append(CandidateResult("hang", detail=f"no answer in {self.timeout}s"))
                    worker.kill()
                    worker, failures = None, failures + 1
                elif reply == "":
                    out.append(CandidateResult("crash", detail="the port crashed"))
                    worker.kill()
                    worker, failures = None, failures + 1
                elif reply.startswith("ok "):
                    out.append(CandidateResult("ok", decode(self.fn.ret, reply[3:].strip())))
                elif reply.startswith("trap"):
                    out.append(CandidateResult("trap", detail=reply.strip()))
                else:
                    out.append(CandidateResult("crash", detail=f"unexpected reply {reply!r}"))
                    worker.kill()
                    worker, failures = None, failures + 1
        finally:
            if worker is not None:
                worker.kill()
        return out
