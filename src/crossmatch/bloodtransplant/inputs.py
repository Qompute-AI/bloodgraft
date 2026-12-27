"""Deterministic input generation: edge cases first, then seeded random, with ties.

The generator mirrors what finds bugs in practice: boundaries of the type, values that sit
next to each other (so `a == b` and `a == b + 1` paths run), and a spread of magnitudes.
"""

from __future__ import annotations

import itertools
import math
import random
import struct
from collections.abc import Sequence
from typing import Any

from ..model import CType
from .values import encode

_SMALL = (0, 1, 2, 3, 7, 10, 100)
_BIT_EDGES = (7, 8, 15, 16, 31, 32, 63)


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _int_range(t: CType) -> tuple[int, int]:
    if t.signed:
        return -(2 ** (t.bits - 1)), 2 ** (t.bits - 1) - 1
    return 0, 2**t.bits - 1


def edge_values(t: CType) -> list[Any]:
    if t.kind == "bool":
        return [False, True]
    if t.kind == "int":
        lo, hi = _int_range(t)
        vals = {lo, lo + 1, hi, hi - 1}
        vals.update(_SMALL)
        for k in _BIT_EDGES:
            vals.update((2**k - 1, 2**k, 2**k + 1))
        if t.signed:
            vals.update(-v for v in list(vals) if v > 0)
        vals = {v for v in vals if lo <= v <= hi}
        return sorted(vals, key=lambda v: (abs(v), v < 0))
    if t.kind == "float":
        dmax = 3.4028234663852886e38 if t.bits == 32 else 1.7976931348623157e308
        tiny = 1.1754943508222875e-38 if t.bits == 32 else 2.2250738585072014e-308
        denorm = 1.401298464324817e-45 if t.bits == 32 else 5e-324
        base = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1.5, 2.0, 3.0, 10.0, 0.1, 1e-5, 1e5,
                tiny, denorm, dmax, -dmax, math.inf, -math.inf, math.nan]
        if t.bits == 32:
            base = [_f32(x) if math.isfinite(x) else x for x in base]
        return base
    raise TypeError(f"no generator for {t.text!r}")


Range = tuple[float, float] | None


def _edges_in(t: CType, r: Range) -> list[Any]:
    vals = edge_values(t)
    if r is None or t.kind == "bool":
        return vals
    lo, hi = r
    if t.kind == "int":
        lo, hi = int(lo), int(hi)
    keep = [v for v in vals if not (isinstance(v, float) and math.isnan(v)) and lo <= v <= hi]
    for v in (lo, hi):
        if v not in keep:
            keep.append(v)
    return keep


def _random_value(t: CType, rng: random.Random, r: Range = None) -> Any:
    if t.kind == "bool":
        return rng.random() < 0.5
    if r is not None:
        lo, hi = r
        if t.kind == "int":
            return rng.randint(int(lo), int(hi))
        x = rng.uniform(lo, hi)
        return _f32(x) if t.bits == 32 else x
    if t.kind == "int":
        lo, hi = _int_range(t)
        roll = rng.random()
        if roll < 0.34:
            return max(lo, min(hi, rng.randint(-100, 100)))
        if roll < 0.67:
            return rng.randint(lo, hi)
        edge = rng.choice(edge_values(t))
        return max(lo, min(hi, edge + rng.randint(-3, 3)))
    roll = rng.random()
    if roll < 0.4:
        x = rng.uniform(-1e3, 1e3)
    elif roll < 0.9:
        x = rng.choice((-1, 1)) * 10 ** rng.uniform(-30, 30)
    else:
        return rng.choice(edge_values(t))
    return _f32(x) if t.bits == 32 and abs(x) < 3.4e38 else x


def _tie(t: CType, prev: Any, rng: random.Random, r: Range = None) -> Any:
    if t.kind == "bool":
        return prev if isinstance(prev, bool) else bool(prev)
    if t.kind == "int":
        lo, hi = _int_range(t)
        if r is not None:
            lo, hi = max(lo, int(r[0])), min(hi, int(r[1]))
        return max(lo, min(hi, int(prev) + rng.choice((0, 0, 1, -1, 2))))
    if isinstance(prev, float) and math.isfinite(prev) and (r is None or r[0] <= prev <= r[1]):
        return prev
    return _random_value(t, rng, r)


def _key(types: Sequence[CType], case: tuple[Any, ...]) -> tuple[str, ...]:
    return tuple(encode(t, v) for t, v in zip(types, case, strict=True))


def generate_inputs(
    types: Sequence[CType],
    seed: int = 0,
    n_random: int = 200,
    max_edge_combos: int = 300,
    ranges: Sequence[Range] | None = None,
) -> list[tuple[Any, ...]]:
    """Edge combinations first, then seeded random cases (a third of them tied).

    `ranges` restricts a parameter to an inclusive (low, high) domain, for functions whose
    cost explodes (naive `fib`) or whose contract is narrower than their type.
    """
    if not types:
        return [()]
    rng = random.Random(seed)
    rs: list[Range] = list(ranges) if ranges else [None] * len(types)
    edges = [_edges_in(t, r) for t, r in zip(types, rs, strict=True)]
    combos = list(itertools.product(*edges))
    if len(combos) > max_edge_combos:
        head, rest = combos[:24], combos[24:]
        combos = head + rng.sample(rest, max_edge_combos - len(head))
    cases: list[tuple[Any, ...]] = list(combos)
    for _ in range(n_random):
        row: list[Any] = []
        for i, t in enumerate(types):
            if i > 0 and rng.random() < 0.34:
                row.append(_tie(t, row[rng.randrange(i)], rng, rs[i]))
            else:
                row.append(_random_value(t, rng, rs[i]))
        cases.append(tuple(row))
    seen: set[tuple[str, ...]] = set()
    out = []
    for c in cases:
        k = _key(types, c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# -- cases for any shape (ADR 0005) ----------------------------------------------------------

_LENGTHS = (0, 1, 2, 3, 7, 8, 16)
_MAX_RANDOM_LENGTH = 64
_TEXT_ALPHABET = b"0123456789+-abcxyzABCXYZ .,:;=_/\t\n"
_TEXT_SNIPPETS = (b"0", b"7", b"42", b"-1", b"+12", b"123456", b"2147483647", b"99999999999",
                  b"0x1f", b"abc", b"Hello", b" 12 ", b"a=1", b"", b"\t", b"z", b"9a",
                  b"007", b"-", b"1.5")


def _byte_like(t: CType) -> bool:
    return t.kind == "int" and t.bits == 8


def _text_bytes(rng: random.Random, n: int) -> list[int]:
    if rng.random() < 0.5:
        snip = rng.choice(_TEXT_SNIPPETS)
        raw = (snip * (n // max(len(snip), 1) + 1))[:n] if snip else b""
        raw = raw + bytes(rng.choice(_TEXT_ALPHABET) for _ in range(n - len(raw)))
    else:
        raw = bytes(rng.choice(_TEXT_ALPHABET) for _ in range(n))
    return list(raw[:n])


def _as_elem(t: CType, b: int) -> int:
    return b - 256 if t.signed and b > 127 else b


def _value(t: Any, rng: random.Random, mode: str, k: int, r: Range = None) -> Any:
    """A value of any value type. `mode` is edge | zero | random; `k` picks among edges."""
    from ..vtypes import ArrayT, StructT

    if isinstance(t, StructT):
        return {f.name: _value(f.type, rng, mode, k + i, None) for i, f in enumerate(t.fields)}
    if isinstance(t, ArrayT):
        if _byte_like(t.elem) if isinstance(t.elem, CType) else False:
            if mode == "zero":
                return [0] * t.n
            if mode == "edge" and k % 2 == 0:
                return [_as_elem(t.elem, b) for b in _text_bytes(rng, t.n)]
        return [_value(t.elem, rng, mode, k + i, None) for i in range(t.n)]
    if mode == "zero":
        return False if t.kind == "bool" else (0.0 if t.kind == "float" else 0)
    if mode == "edge":
        edges = _edges_in(t, r)
        return edges[k % len(edges)]
    return _random_value(t, rng, r)


def _buffer(t: Any, n: int, rng: random.Random, mode: str, k: int) -> list[Any]:
    if isinstance(t, CType) and _byte_like(t) and mode != "zero" and (mode == "edge" or
                                                                       rng.random() < 0.5):
        return [_as_elem(t, b) for b in _text_bytes(rng, n)]
    return [_value(t, rng, mode, k + i) for i in range(n)]


def _cstring(t: CType, rng: random.Random, mode: str, k: int) -> list[int]:
    if mode == "zero":
        return []
    if mode == "edge":
        snip = _TEXT_SNIPPETS[k % len(_TEXT_SNIPPETS)]
        return [_as_elem(t, b) for b in snip]
    n = rng.choice((0, 1, 2, 3, 5, 8, 12, 24))
    if rng.random() < 0.75:
        raw = _text_bytes(rng, n)
    else:
        raw = [rng.randint(1, 255) for _ in range(n)]
    return [_as_elem(t, b) for b in raw if b != 0]


def generate_cases(
    spec: Any,
    seed: int = 0,
    n_random: int = 200,
    domains: dict[str, tuple[float, float]] | None = None,
    global_inits: dict[str, Any] | None = None,
    n_edge: int = 60,
) -> list[Any]:
    """Cases for any function shape (see `codec.FnSpec`), deduplicated, edge cases first.

    `domains` restricts a scalar parameter, including a length parameter, to (low, high).
    `global_inits` are the C initializers: the first case starts from them, and `const`
    globals always have them.
    """
    from .codec import Case, encode_case

    domains = domains or {}
    global_inits = global_inits or {}
    if spec.scalar_only:
        types = [p.shape.vt for p in spec.params]
        tuples = generate_inputs(types, seed=seed, n_random=n_random,
                                 ranges=[domains.get(p.name) for p in spec.params])
        return [Case(t) for t in tuples]

    rng = random.Random(seed)
    length_params = {p.shape.length for p in spec.params
                     if p.shape.kind == "buffer" and p.shape.length}
    by_name = {p.name: p for p in spec.params}

    def lengths(mode: str, k: int) -> dict[str, int]:
        out = {}
        for i, name in enumerate(sorted(length_params)):
            t = by_name[name].shape.vt
            lo, hi = 0, _MAX_RANDOM_LENGTH
            if name in domains:
                lo, hi = max(0, int(domains[name][0])), int(domains[name][1])
            if isinstance(t, CType) and t.kind == "int":
                hi = min(hi, 2 ** (t.bits - (1 if t.signed else 0)) - 1)
            if mode == "random":
                out[name] = rng.randint(lo, max(lo, hi))
            else:
                choices = [n for n in _LENGTHS if lo <= n <= hi] or [lo]
                out[name] = choices[(k + i) % len(choices)]
        return out

    def globals_value(mode: str, k: int) -> dict[str, Any] | None:
        g = spec.globals_t
        if g is None:
            return None
        value = {}
        for i, f in enumerate(g.fields):
            if f.name in spec.const_globals or (mode == "init" and f.name in global_inits):
                value[f.name] = global_inits[f.name]
            else:
                value[f.name] = _value(f.type, rng, "zero" if mode == "init" else mode, k + i)
        return value

    def stdin(mode: str, k: int) -> bytes:
        if not spec.reads_stdin:
            return b""
        if mode in ("init", "zero"):
            return b""
        if mode == "edge":
            return _TEXT_SNIPPETS[k % len(_TEXT_SNIPPETS)] + (b"\n" if k % 3 == 0 else b"")
        return bytes(_text_bytes(rng, rng.choice((0, 1, 2, 4, 8))))

    def one(mode: str, k: int) -> Any:
        vmode = "zero" if mode == "init" else mode
        lens = lengths("edge" if mode == "init" else mode, k)
        args: list[Any] = []
        for i, p in enumerate(spec.params):
            s = p.shape
            if s.kind == "scalar":
                if p.name in lens:
                    args.append(lens[p.name])
                else:
                    args.append(_value(s.vt, rng, vmode, k + i, domains.get(p.name)))
            elif s.kind == "struct":
                args.append(_value(s.vt, rng, vmode, k + i))
            elif s.kind == "buffer":
                n = lens[s.length] if s.length else (s.fixed or 1)
                args.append(_buffer(s.vt, n, rng, vmode, k + i))
            else:
                args.append(_cstring(s.vt, rng, vmode, k + i))
        return Case(tuple(args), globals_value(mode, k), stdin(vmode, k))

    cases = [one("init", 0)]
    cases += [one("edge", k) for k in range(n_edge)]
    cases += [one("random", k) for k in range(n_random)]
    seen: set[str] = set()
    out = []
    for c in cases:
        key = encode_case(spec, c)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out
