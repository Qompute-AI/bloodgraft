"""Exact, text-safe encoding of scalar values, and the equality used to compare results.

Floats travel as their IEEE-754 bit patterns in hex, so no decimal rounding can hide a
difference. Two NaNs compare equal (C and Blood need not agree on payload or sign), but
`0.0` and `-0.0` do not.
"""

from __future__ import annotations

import math
import struct
from typing import Any

from ..model import CType


def encode(t: CType, v: Any) -> str:
    if t.kind == "int":
        return str(int(v))
    if t.kind == "bool":
        return "1" if v else "0"
    if t.kind == "float":
        if t.bits == 32:
            return f"{struct.unpack('<I', struct.pack('<f', v))[0]:08x}"
        return f"{struct.unpack('<Q', struct.pack('<d', v))[0]:016x}"
    raise TypeError(f"cannot encode {t.text!r}")


def decode(t: CType, s: str) -> Any:
    if t.kind == "int":
        return int(s)
    if t.kind == "bool":
        return s.strip() not in ("0", "")
    if t.kind == "float":
        if t.bits == 32:
            return struct.unpack("<f", struct.pack("<I", int(s, 16)))[0]
        return struct.unpack("<d", struct.pack("<Q", int(s, 16)))[0]
    raise TypeError(f"cannot decode {t.text!r}")


def _ordered(t: CType, x: float) -> int:
    """Map a float to an integer such that adjacent floats are adjacent integers."""
    if t.bits == 32:
        i = struct.unpack("<i", struct.pack("<f", x))[0]
        return i if i >= 0 else -(2**31) - i
    i = struct.unpack("<q", struct.pack("<d", x))[0]
    return i if i >= 0 else -(2**63) - i


def same(t: CType, a: Any, b: Any, ulps: int = 0) -> bool:
    """Exact equality, except NaN == NaN. With `ulps` > 0 floats may differ by that many steps."""
    if t.kind == "float":
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        if ulps > 0:
            try:
                return abs(_ordered(t, a) - _ordered(t, b)) <= ulps
            except OverflowError:
                return a == b
        fmt = "<f" if t.bits == 32 else "<d"
        try:
            return struct.pack(fmt, a) == struct.pack(fmt, b)
        except OverflowError:
            return a == b
    return bool(a == b)


def render(t: CType, v: Any) -> str:
    if t.kind == "bool":
        return "true" if v else "false"
    if t.kind == "float":
        if math.isnan(v):
            return "nan"
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        return repr(v)
    return str(v)


def magnitude(t: CType, v: Any) -> float:
    """How 'large' a value is, for choosing the smallest counterexample."""
    if t.kind == "float":
        return float("inf") if (math.isnan(v) or math.isinf(v)) else abs(v)
    return abs(int(v))
