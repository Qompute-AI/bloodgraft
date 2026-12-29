"""Core data model shared by BloodTyping, BloodGraft and BloodTransplant.

The model is deliberately plain data: frozen dataclasses with `to_dict`, so every stage can
be serialized, diffed, cached and fed to a language model without custom code.
"""

from __future__ import annotations

import ctypes
import dataclasses as dc
import re
from typing import Any

# The scan targets LP64 (macOS arm64/x86-64, Linux). `long` is 64 bits there.
_LONG_BITS = ctypes.sizeof(ctypes.c_long) * 8

BLOOD_KEYWORDS = frozenset(
    """
    fn let if else match for while loop return type struct enum test pub priv move mut is in
    break continue fail needs fails from where requires ensures namespace linear true false
    self region recur trait impl layer service provide defer errdefer try catch assert
    """.split()
)


def blood_ident(name: str) -> str:
    """A C identifier as a Blood identifier (reserved words get a trailing underscore)."""
    return name + "_" if name in BLOOD_KEYWORDS else name


@dc.dataclass(frozen=True)
class CType:
    """A C type reduced to what porting needs."""

    kind: str  # int | float | bool | void | pointer | record | other
    bits: int = 0
    signed: bool = False
    text: str = ""
    volatile: bool = False
    plain_char: bool = False

    @property
    def blood(self) -> str | None:
        """The Blood type for this C type, or None when there is no faithful scalar mapping."""
        if self.kind == "int":
            return f"{'i' if self.signed else 'u'}{self.bits}"
        if self.kind == "float":
            return f"f{self.bits}" if self.bits in (32, 64) else None
        if self.kind == "bool":
            return "bool"
        return None

    @property
    def ctypes_type(self) -> Any:
        if self.kind == "int":
            return getattr(ctypes, f"c_{'int' if self.signed else 'uint'}{self.bits}")
        if self.kind == "float":
            return ctypes.c_float if self.bits == 32 else ctypes.c_double
        if self.kind == "bool":
            return ctypes.c_bool
        raise TypeError(f"no ctypes mapping for {self.text!r}")

    @property
    def c_name(self) -> str:
        """A C spelling that is valid in generated harness and proxy code."""
        if self.kind == "int":
            return f"{'int' if self.signed else 'uint'}{self.bits}_t"
        if self.kind == "float":
            return "float" if self.bits == 32 else "double"
        if self.kind == "bool":
            return "bool"
        if self.kind == "void":
            return "void"
        raise TypeError(f"no scalar C name for {self.text!r}")

    @property
    def is_scalar(self) -> bool:
        return self.blood is not None

    def to_dict(self) -> dict[str, Any]:
        return {"c": self.text, "blood": self.blood, "kind": self.kind}


def parse_ctype(qual: str, desugared: str | None = None) -> CType:
    """Parse a clang `qualType` (using `desugaredQualType` when a typedef hides the base)."""
    text = (desugared or qual).strip()
    volatile = bool(re.search(r"\bvolatile\b", text))
    base = re.sub(r"\b(const|volatile|restrict|__restrict)\b", " ", text)
    base = " ".join(base.split())
    if "*" in base or "(" in base or "[" in base:
        return CType("pointer", text=text, volatile=volatile)
    if base == "void":
        return CType("void", text=text)
    if base in ("_Bool", "bool"):
        return CType("bool", bits=8, text=text, volatile=volatile)
    if base == "float":
        return CType("float", bits=32, text=text, volatile=volatile)
    if base == "double":
        return CType("float", bits=64, text=text, volatile=volatile)
    if base.startswith(("struct ", "union ", "enum ")):
        return CType("record", text=text, volatile=volatile)
    toks = base.split()
    if toks and all(t in {"unsigned", "signed", "short", "long", "int", "char"} for t in toks):
        unsigned = "unsigned" in toks
        if "char" in toks:
            explicit = "signed" in toks or unsigned
            return CType(
                "int", 8, signed=not unsigned, text=text, volatile=volatile,
                plain_char=not explicit,
            )
        if "short" in toks:
            bits = 16
        elif toks.count("long") >= 2:
            bits = 64
        elif "long" in toks:
            bits = _LONG_BITS
        else:
            bits = 32
        return CType("int", bits, signed=not unsigned, text=text, volatile=volatile)
    return CType("other", text=text, volatile=volatile)


@dc.dataclass(frozen=True)
class Blocker:
    """A reason a function cannot be ported as it stands."""

    code: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


@dc.dataclass(frozen=True)
class Param:
    """One C parameter. `ctype` is its C type as written; `shape` says how it is passed
    (a `crossmatch.vtypes.Shape`), or is None when it has no supported shape."""

    name: str
    ctype: CType
    shape: Any = None

    @property
    def blood_name(self) -> str:
        return blood_ident(self.name)

    @property
    def blood_decl(self) -> str:
        if self.shape is None:
            return f"{self.blood_name}: {self.ctype.blood}"
        mut = "mut " if self.shape.mutable else ""
        return f"{mut}{self.blood_name}: {self.shape.blood_type()}"

    @property
    def export_decl(self) -> str:
        """The declaration in the `@export` wrapper: a struct passed by value is `move`."""
        if self.shape is not None and self.shape.kind == "struct" and self.shape.mode == "value":
            return f"move {self.blood_name}: {self.shape.blood_type()}"
        return self.blood_decl

    @property
    def call_arg(self) -> str:
        mut = "mut " if self.shape is not None and self.shape.mutable else ""
        return f"{mut}{self.blood_name}"


@dc.dataclass(frozen=True)
class CFunction:
    name: str
    ret: CType  # the C return type as written; for structs, see `ret_vt`
    params: tuple[Param, ...]
    file: str
    line: int
    internal: bool
    source: str
    calls: tuple[str, ...] = ()
    blockers: tuple[Blocker, ...] = ()
    features: tuple[str, ...] = ()
    complexity: int = 1
    unsigned_arith: bool = False
    # C `const` integer globals the body reads: (name, Blood type, value)
    constants: tuple[tuple[str, str, int], ...] = ()
    # Return value type: a scalar CType or a vtypes.StructT; None for `void`.
    ret_vt: Any = "same"
    # Mutable globals: those read or written here, and whether the function needs the
    # Globals state at all (directly or through a ported callee).
    globals_used: tuple[str, ...] = ()
    needs_globals: bool = False
    globals_t: Any = None  # vtypes.StructT for the file's Globals, when needs_globals
    # C initial values of the Globals fields, and the fields that are `const` in C.
    global_inits: Any = dc.field(default=None, compare=False, hash=False, repr=False)
    const_globals: tuple[str, ...] = ()
    # Constant tables (`static const T name[N]`) read here.
    tables: tuple[str, ...] = ()
    # I/O through stdio, directly or through a ported callee.
    needs_io: bool = False
    reads_stdin: bool = False
    io_calls: tuple[str, ...] = ()
    # Functions called here that this file does not define (and libc does not provide).
    external_calls: tuple[str, ...] = ()
    ast: dict[str, Any] | None = dc.field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.ret_vt == "same":
            object.__setattr__(self, "ret_vt", None if self.ret.kind == "void" else self.ret)

    @property
    def portable(self) -> bool:
        return not self.blockers

    @property
    def blood_name(self) -> str:
        return blood_ident(self.name)

    @property
    def export_symbol(self) -> str:
        return f"cm_{self.name}"

    @property
    def is_void(self) -> bool:
        return self.ret_vt is None

    @property
    def scalar_only(self) -> bool:
        """True for the original scalar-in, scalar-out functions."""
        return (not self.needs_globals and not self.needs_io and self.ret_vt is not None
                and isinstance(self.ret_vt, CType)
                and all(p.shape is None or p.shape.kind == "scalar" for p in self.params))

    def _ret_text(self) -> str | None:
        if self.ret_vt is None:
            return ""
        blood = getattr(self.ret_vt, "blood", None)
        return None if blood is None else f" -> {blood}"

    def _params(self, export: bool) -> list[str] | None:
        decls = ["mut g: Globals"] if self.needs_globals else []
        for p in self.params:
            if p.shape is None and p.ctype.blood is None:
                return None
            decls.append(p.export_decl if export else p.blood_decl)
        return decls

    def signature(self, name: str | None = None, export: bool = False) -> str | None:
        params = self._params(export)
        ret = self._ret_text()
        if params is None or ret is None:
            return None
        needs = " needs { CIo }" if self.needs_io else ""
        return f"fn {name or self.blood_name}({', '.join(params)}){ret}{needs}"

    @property
    def blood_signature(self) -> str | None:
        return self.signature()

    def call_args(self) -> str:
        args = ["mut g"] if self.needs_globals else []
        args += [p.call_arg for p in self.params]
        return ", ".join(args)

    @property
    def c_signature(self) -> str:
        params = ", ".join(f"{p.ctype.text} {p.name}" for p in self.params) or "void"
        return f"{self.ret.text} {self.name}({params})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "file": self.file,
            "line": self.line,
            "internal": self.internal,
            "c_signature": self.c_signature,
            "blood_signature": self.blood_signature,
            "params": [
                {"name": p.name, **p.ctype.to_dict(),
                 "shape": p.shape.to_dict() if p.shape is not None else None}
                for p in self.params
            ],
            "returns": self.ret.to_dict(),
            "calls": list(self.calls),
            "portable": self.portable,
            "blockers": [b.to_dict() for b in self.blockers],
            "features": list(self.features),
            "complexity": self.complexity,
            "constants": [{"name": n, "blood": t, "value": v} for n, t, v in self.constants],
            "globals": list(self.globals_used),
            "needs_globals": self.needs_globals,
            "tables": list(self.tables),
            "needs_io": self.needs_io,
            "io_calls": list(self.io_calls),
        }

