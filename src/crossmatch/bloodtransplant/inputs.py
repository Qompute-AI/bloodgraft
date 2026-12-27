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
