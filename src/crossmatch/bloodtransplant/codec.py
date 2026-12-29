"""One text format for cases and observations, shared by the oracle, the worker and the check.

A **case** is everything a call reads: its arguments, the Globals state, and stdin. On one
line, space-separated:

    per parameter   scalar: 1 token  |  struct: its leaves  |  buffer: length, then each
                    element's leaves  |  string: hex of its bytes (no NUL), `-` if empty
    globals         the leaves of every Globals field (when the function needs them)
    stdin           hex, `-` if empty (when the function does I/O)

An **observation** is everything a call changes or returns:

    return value leaves, then each mutable parameter's leaves after the call, then the
    Globals leaves after the call, then stdout and stderr as hex (when it does I/O)

Every observation decodes into labelled leaves (`return.x`, `out[3]`, `g.hist[2]`,
`stdout`), so a difference is reported by name.
"""

from __future__ import annotations

import dataclasses as dc
from collections.abc import Sequence
from typing import Any

from ..model import CFunction, CType
from ..vtypes import VT, Shape, StructT, flatten, leaves, unflatten, vt_from_dict, vt_to_dict
from .values import decode, encode, render, same


@dc.dataclass(frozen=True)
class ParamSpec:
    name: str
    shape: Shape


@dc.dataclass(frozen=True)
class FnSpec:
    """Everything the oracle and the worker need to call a function, without the AST."""

    name: str
    symbol: str
    params: tuple[ParamSpec, ...]
    ret: VT | None
    globals_t: StructT | None
    needs_io: bool
    reads_stdin: bool
    const_globals: tuple[str, ...] = ()  # Globals fields the oracle must not assign

    @classmethod
    def of(cls, fn: CFunction, const_globals: Sequence[str] | None = None) -> FnSpec:
        params = []
        for p in fn.params:
            shape = p.shape if p.shape is not None else Shape("scalar", p.ctype)
            params.append(ParamSpec(p.name, shape))
        return cls(fn.name, fn.export_symbol, tuple(params), fn.ret_vt,
                   fn.globals_t if fn.needs_globals else None, fn.needs_io, fn.reads_stdin,
                   tuple(fn.const_globals if const_globals is None else const_globals))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "symbol": self.symbol,
            "params": [{"name": p.name, "shape": p.shape.to_dict()} for p in self.params],
            "ret": vt_to_dict(self.ret) if self.ret is not None else None,
            "globals": self.globals_t.to_dict() if self.globals_t else None,
            "needs_io": self.needs_io, "reads_stdin": self.reads_stdin,
            "const_globals": list(self.const_globals),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FnSpec:
        g = vt_from_dict(d["globals"]) if d["globals"] else None
        return cls(
            d["name"], d["symbol"],
            tuple(ParamSpec(p["name"], Shape.from_dict(p["shape"])) for p in d["params"]),
            vt_from_dict(d["ret"]) if d["ret"] else None,
            g if isinstance(g, StructT) else None, d["needs_io"], d["reads_stdin"],
            tuple(d.get("const_globals", ())),
        )

    @property
    def scalar_only(self) -> bool:
        return (self.globals_t is None and not self.needs_io and isinstance(self.ret, CType)
                and all(p.shape.kind == "scalar" for p in self.params))


@dc.dataclass(frozen=True)
class Case:
    args: tuple[Any, ...]
    globals: dict[str, Any] | None = None
    stdin: bytes = b""


# -- cases ---------------------------------------------------------------------------------


def _hex(b: bytes) -> str:
    return b.hex() if b else "-"


def _unhex(tok: str) -> bytes:
    return b"" if tok == "-" else bytes.fromhex(tok)


def _encode_value(t: VT, v: Any) -> list[str]:
    return [encode(lt, lv) for (_, lt), lv in zip(leaves(t, ""), flatten(t, v), strict=True)]


def encode_case(spec: FnSpec, case: Case) -> str:
    toks: list[str] = []
    for p, v in zip(spec.params, case.args, strict=True):
        s = p.shape
        if s.kind == "scalar":
            toks.append(encode(s.vt, v))
        elif s.kind == "struct":
            toks += _encode_value(s.vt, v)
        elif s.kind == "buffer":
            toks.append(str(len(v)))
            for item in v:
                toks += _encode_value(s.vt, item)
        else:  # cstring: bytes without the NUL
            toks.append(_hex(bytes(b & 0xFF for b in v)))
    if spec.globals_t is not None:
        toks += _encode_value(spec.globals_t, case.globals)
    if spec.needs_io:
        toks.append(_hex(case.stdin))
    return " ".join(toks)


class _Reader:
    def __init__(self, toks: Sequence[str]) -> None:
        self.toks = list(toks)
        self.at = 0

    def take(self) -> str:
        if self.at >= len(self.toks):
            raise ValueError("observation ended early")
        tok = self.toks[self.at]
        self.at += 1
        return tok

    def value(self, t: VT) -> Any:
        lv = [decode(lt, self.take()) for _, lt in leaves(t, "")]
        return unflatten(t, lv)[0]


def decode_case(spec: FnSpec, line: str) -> Case:
    r = _Reader(line.split())
    args: list[Any] = []
    for p in spec.params:
        s = p.shape
        if s.kind == "scalar":
            args.append(decode(s.vt, r.take()))
        elif s.kind == "struct":
            args.append(r.value(s.vt))
        elif s.kind == "buffer":
            n = int(r.take())
            args.append([r.value(s.vt) for _ in range(n)])
        else:
            raw = _unhex(r.take())
            signed = isinstance(s.vt, CType) and s.vt.signed
            args.append([b - 256 if signed and b > 127 else b for b in raw])
    g = r.value(spec.globals_t) if spec.globals_t is not None else None
    stdin = _unhex(r.take()) if spec.needs_io else b""
    return Case(tuple(args), g, stdin)


# -- observations --------------------------------------------------------------------------


@dc.dataclass(frozen=True)
class Leaf:
    label: str
    ctype: CType | None  # None for byte streams
    value: Any


def mutable_parts(spec: FnSpec, case: Case) -> list[tuple[str, VT, int]]:
    """(label, element type, count) of every mutable parameter, in parameter order."""
    out = []
    for p, v in zip(spec.params, case.args, strict=True):
        if p.shape.mutable:
            count = len(v) if p.shape.kind == "buffer" else 1
            out.append((p.name, p.shape.vt, count if p.shape.kind == "buffer" else -1))
    return out


def decode_observation(spec: FnSpec, case: Case, tokens: Sequence[str]) -> list[Leaf]:
    r = _Reader(tokens)
    out: list[Leaf] = []
    if spec.ret is not None:
        for label, lt in leaves(spec.ret, "return"):
            out.append(Leaf(label, lt, decode(lt, r.take())))
    for name, vt, count in mutable_parts(spec, case):
        if count < 0:
            for label, lt in leaves(vt, name):
                out.append(Leaf(label, lt, decode(lt, r.take())))
        else:
            for i in range(count):
                for label, lt in leaves(vt, f"{name}[{i}]"):
                    out.append(Leaf(label, lt, decode(lt, r.take())))
    if spec.globals_t is not None:
        for label, lt in leaves(spec.globals_t, "g"):
            out.append(Leaf(label, lt, decode(lt, r.take())))
    if spec.needs_io:
        out.append(Leaf("stdout", None, _unhex(r.take())))
        out.append(Leaf("stderr", None, _unhex(r.take())))
    if r.at != len(r.toks):
        raise ValueError(f"{len(r.toks) - r.at} extra tokens in observation")
    return out


def initial_tokens(spec: FnSpec, case: Case) -> list[str]:
    """The mutable parameters and globals as they are before the call, encoded like the
    matching part of an observation."""
    toks: list[str] = []
    for p, v in zip(spec.params, case.args, strict=True):
        if not p.shape.mutable:
            continue
        if p.shape.kind == "buffer":
            for item in v:
                toks += _encode_value(p.shape.vt, item)
        else:
            toks += _encode_value(p.shape.vt, v)
    if spec.globals_t is not None:
        toks += _encode_value(spec.globals_t, case.globals)
    return toks


def state_changed(spec: FnSpec, case: Case, obs: Sequence[Leaf]) -> bool:
    """Did the call change any mutable parameter or global? A port that did nothing would
    differ from C on such a case, so agreeing on it is evidence even if C's answers are
    all the same (a function that resets a struct always leaves zeros)."""
    start = len(leaves(spec.ret, "return")) if spec.ret is not None else 0
    before = initial_tokens(spec, case)
    after = [encode(lf.ctype, lf.value) for lf in obs[start:start + len(before)]
             if lf.ctype is not None]
    return after != before


def first_difference(a: Sequence[Leaf], b: Sequence[Leaf], ulps: int = 0) -> int | None:
    """Index of the first leaf where `a` (C) and `b` (Blood) differ, or None."""
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        if x.ctype is None:
            if x.value != y.value:
                return i
        elif not same(x.ctype, x.value, y.value, ulps):
            return i
    return None


def render_leaf(leaf: Leaf) -> str:
    if leaf.ctype is None:
        return repr(leaf.value.decode("utf-8", "backslashreplace")) if leaf.value else "''"
    return render(leaf.ctype, leaf.value)


def observation_key(obs: Sequence[Leaf]) -> str:
    """A canonical string for counting distinct observations."""
    parts = []
    for leaf in obs:
        if leaf.ctype is None:
            parts.append(leaf.value.hex())
        else:
            parts.append(encode(leaf.ctype, leaf.value) if leaf.ctype.kind != "float"
                         else ("nan" if leaf.value != leaf.value else encode(leaf.ctype,
                                                                             leaf.value)))
    return " ".join(parts)


def render_case(spec: FnSpec, case: Case, limit: int = 12) -> str:
    """`name(arg, ...)` for reports; long buffers are elided."""

    def one(s: Shape, v: Any) -> str:
        if s.kind == "scalar":
            return render(s.vt, v)
        if s.kind == "struct":
            return _render_value(s.vt, v)
        if s.kind == "cstring":
            raw = bytes(b & 0xFF for b in v)
            return repr(raw.decode("latin-1"))
        items = [_render_value(s.vt, x) for x in v[:limit]]
        more = ", ..." if len(v) > limit else ""
        return "[" + ", ".join(items) + more + "]"

    args = ", ".join(one(p.shape, v) for p, v in zip(spec.params, case.args, strict=True))
    extra = []
    if case.globals is not None:
        extra.append("globals " + _render_value(spec.globals_t, case.globals))
    if spec.needs_io and case.stdin:
        extra.append(f"stdin {case.stdin!r}")
    return f"{spec.name}({args})" + (" with " + ", ".join(extra) if extra else "")


def _render_value(t: VT, v: Any) -> str:
    if isinstance(t, CType):
        return render(t, v)
    if isinstance(t, StructT):
        return "{" + ", ".join(f"{f.name}: {_render_value(f.type, v[f.name])}"
                               for f in t.fields) + "}"
    return "[" + ", ".join(_render_value(t.elem, x) for x in v) + "]"
