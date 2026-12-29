"""Value types beyond scalars: C structs and fixed arrays, and the shapes of parameters.

A value type (`VT`) is a scalar `CType`, a `StructT` or an `ArrayT`. Every value type can be
flattened into *leaves*, its scalar parts in declaration order. The oracle, the candidate
worker and the comparison all use the same leaf order, so a difference can always be named
(`b.lo.x`, `out[3]`, `g.hist[2]`).
"""

from __future__ import annotations

import ctypes
import dataclasses as dc
import re
from typing import Any, ClassVar, Union

from .model import CType, blood_ident

MAX_LEAVES = 4096


@dc.dataclass(frozen=True)
class Field:
    name: str  # the C field name
    type: VT

    @property
    def blood_name(self) -> str:
        return blood_ident(self.name)


@dc.dataclass(frozen=True)
class StructT:
    """A C struct as a `@repr(C)` Blood struct."""

    kind: ClassVar[str] = "struct"
    name: str  # Blood type name, e.g. `BoxT`
    c_spelling: str  # how C names it, e.g. `box_t` or `struct point`
    fields: tuple[Field, ...]

    @property
    def blood(self) -> str:
        return self.name

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "struct", "name": self.name, "c": self.c_spelling,
                "fields": [{"name": f.name, "type": vt_to_dict(f.type)} for f in self.fields]}


@dc.dataclass(frozen=True)
class ArrayT:
    kind: ClassVar[str] = "array"
    elem: VT
    n: int

    @property
    def blood(self) -> str:
        return f"[{blood_type(self.elem)}; {self.n}]"

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "array", "elem": vt_to_dict(self.elem), "n": self.n}


VT = Union[CType, StructT, ArrayT]  # noqa: UP007 - used at runtime in isinstance checks


def blood_type(t: VT) -> str:
    if isinstance(t, CType):
        if t.blood is None:
            raise TypeError(f"no Blood type for {t.text!r}")
        return t.blood
    return t.blood


def is_value_type(t: Any) -> bool:
    return isinstance(t, (StructT, ArrayT)) or (isinstance(t, CType) and t.is_scalar)


# -- leaves --------------------------------------------------------------------------------


def leaves(t: VT, label: str) -> list[tuple[str, CType]]:
    """(label, scalar type) for every scalar inside `t`, in C declaration order."""
    if isinstance(t, CType):
        return [(label, t)]
    out: list[tuple[str, CType]] = []
    if isinstance(t, StructT):
        for f in t.fields:
            out += leaves(f.type, f"{label}.{f.name}")
    else:
        for i in range(t.n):
            out += leaves(t.elem, f"{label}[{i}]")
    return out


def leaf_count(t: VT) -> int:
    if isinstance(t, CType):
        return 1
    if isinstance(t, StructT):
        return sum(leaf_count(f.type) for f in t.fields)
    return t.n * leaf_count(t.elem)


def flatten(t: VT, value: Any) -> list[Any]:
    """Python value (number, dict of fields, list of elements) to leaf values."""
    if isinstance(t, CType):
        return [value]
    out: list[Any] = []
    if isinstance(t, StructT):
        for f in t.fields:
            out += flatten(f.type, value[f.name])
    else:
        for i in range(t.n):
            out += flatten(t.elem, value[i])
    return out


def unflatten(t: VT, leaf_values: list[Any], at: int = 0) -> tuple[Any, int]:
    """Inverse of `flatten`: returns the value and the index after it."""
    if isinstance(t, CType):
        return leaf_values[at], at + 1
    if isinstance(t, StructT):
        d: dict[str, Any] = {}
        for f in t.fields:
            d[f.name], at = unflatten(f.type, leaf_values, at)
        return d, at
    items = []
    for _ in range(t.n):
        v, at = unflatten(t.elem, leaf_values, at)
        items.append(v)
    return items, at


# -- C and ctypes --------------------------------------------------------------------------


def c_leaf_exprs(t: VT, expr: str) -> list[tuple[str, CType]]:
    """C lvalue expressions for every leaf of `expr` of type `t`, in leaf order."""
    if isinstance(t, CType):
        return [(expr, t)]
    out: list[tuple[str, CType]] = []
    if isinstance(t, StructT):
        for f in t.fields:
            out += c_leaf_exprs(f.type, f"{expr}.{f.name}")
    else:
        for i in range(t.n):
            out += c_leaf_exprs(t.elem, f"{expr}[{i}]")
    return out


def c_decl(t: VT, name: str) -> str:
    """A C declaration of `name` with type `t`, using the original C spellings."""
    if isinstance(t, ArrayT):
        dims = ""
        inner: VT = t
        while isinstance(inner, ArrayT):
            dims += f"[{inner.n}]"
            inner = inner.elem
        return c_decl(inner, name + dims)
    if isinstance(t, StructT):
        return f"{t.c_spelling} {name}"
    return f"{t.c_name} {name}"


def c_type_name(t: VT) -> str:
    if isinstance(t, StructT):
        return t.c_spelling
    if isinstance(t, CType):
        return t.c_name
    raise TypeError("arrays have no standalone C type name here")


def ctypes_type(t: VT, cache: dict[str, Any] | None = None) -> Any:
    cache = {} if cache is None else cache
    if isinstance(t, CType):
        return t.ctypes_type
    if isinstance(t, ArrayT):
        return ctypes_type(t.elem, cache) * t.n
    if t.name not in cache:
        cls = type(t.name, (ctypes.Structure,), {})
        cache[t.name] = cls
        cls._fields_ = [(f.name, ctypes_type(f.type, cache)) for f in t.fields]
    return cache[t.name]


def ctypes_get(t: VT, obj: Any) -> Any:
    """Read a ctypes object into the Python value form used by `flatten`."""
    if isinstance(t, CType):
        return obj.value if hasattr(obj, "value") else obj
    if isinstance(t, StructT):
        return {f.name: ctypes_get(f.type, getattr(obj, f.name)) for f in t.fields}
    return [ctypes_get(t.elem, obj[i]) for i in range(t.n)]


def ctypes_make(t: VT, value: Any, cache: dict[str, Any]) -> Any:
    ct = ctypes_type(t, cache)
    if isinstance(t, CType):
        return ct(value)
    obj = ct()
    _ctypes_fill(t, obj, value)
    return obj


def _ctypes_fill(t: VT, obj: Any, value: Any) -> None:
    if isinstance(t, StructT):
        for f in t.fields:
            if isinstance(f.type, CType):
                setattr(obj, f.name, value[f.name])
            else:
                _ctypes_fill(f.type, getattr(obj, f.name), value[f.name])
    elif isinstance(t, ArrayT):
        for i in range(t.n):
            if isinstance(t.elem, CType):
                obj[i] = value[i]
            else:
                _ctypes_fill(t.elem, obj[i], value[i])


# -- C layout ------------------------------------------------------------------------------


def c_layout(t: VT) -> tuple[int, int]:
    """(size, alignment) in bytes under the LP64 C ABI, for `sizeof` in ported code."""
    if isinstance(t, CType):
        size = 1 if t.kind == "bool" else t.bits // 8
        return size, size
    if isinstance(t, ArrayT):
        size, align = c_layout(t.elem)
        return size * t.n, align
    offset, align = 0, 1
    for f in t.fields:
        fs, fa = c_layout(f.type)
        offset = -(-offset // fa) * fa + fs
        align = max(align, fa)
    return -(-offset // align) * align, align


def c_sizeof(t: VT) -> int:
    return c_layout(t)[0]


# -- serialization -------------------------------------------------------------------------


def vt_to_dict(t: VT) -> dict[str, Any]:
    if isinstance(t, CType):
        return {"kind": t.kind, "bits": t.bits, "signed": t.signed, "text": t.text}
    return t.to_dict()


def vt_from_dict(d: dict[str, Any]) -> VT:
    if d["kind"] == "struct":
        return StructT(d["name"], d["c"], tuple(
            Field(f["name"], vt_from_dict(f["type"])) for f in d["fields"]))
    if d["kind"] == "array":
        return ArrayT(vt_from_dict(d["elem"]), d["n"])
    return CType(d["kind"], d["bits"], d["signed"], d["text"])


def pascal(name: str) -> str:
    """A C identifier as a Blood type name: `box_t` -> `BoxT`, `point` -> `Point`."""
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", name) if p]
    out = "".join(p[:1].upper() + p[1:] for p in parts) or "T"
    return out if out[0].isalpha() else "T" + out


def field_ident(name: str) -> str:
    return blood_ident(name)


# -- parameter shapes ----------------------------------------------------------------------


@dc.dataclass(frozen=True)
class Shape:
    """How one C parameter is passed, in C and in Blood.

    kind     scalar | struct | buffer | cstring
    vt       the scalar or struct type, or the element type of a buffer or string
    mode     struct: value | in | inout;  buffer: in | inout;  cstring: in
    length   buffer: the name of the parameter that holds its length
    fixed    buffer: a fixed element count
    """

    kind: str
    vt: VT
    mode: str = "in"
    length: str | None = None
    fixed: int | None = None

    @property
    def mutable(self) -> bool:
        return self.mode == "inout"

    @property
    def is_pointer(self) -> bool:
        if self.kind in ("buffer", "cstring"):
            return True
        return self.kind == "struct" and self.mode != "value"

    def blood_type(self) -> str:
        if self.kind in ("buffer", "cstring"):
            return f"[{blood_type(self.vt)}]"
        return blood_type(self.vt)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "vt": vt_to_dict(self.vt), "mode": self.mode,
                "length": self.length, "fixed": self.fixed}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Shape:
        return cls(d["kind"], vt_from_dict(d["vt"]), d["mode"], d["length"], d["fixed"])
