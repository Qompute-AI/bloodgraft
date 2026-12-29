"""Turn a clang AST into `CFunction` records with Blood shapes and portability verdicts.

See ADR 0005 for the shape rules. In short: scalars pass as they are; structs by value or
through pointers become `@repr(C)` Blood structs; pointers to scalars become slices whose
length comes from a length parameter, constant indices, single-element use, a NUL
terminator, or an explicit `--shape` override; mutable globals become fields of one
`Globals` state struct; constant tables become Blood constants; stdio becomes `needs { CIo }`.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import hashlib
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..model import Blocker, CFunction, CType, Param, parse_ctype
from ..vtypes import VT, ArrayT, Field, Shape, StructT
from .clang import dump_ast, eval_int_exprs
from .graph import BehaviorGraph
from .types import PointerT, TypeEnv, Unresolved

_UNSIGNED_ARITH_OPS = {"+", "-", "*", "<<", "+=", "-=", "*=", "<<=", "++", "--"}
_BRANCH_KINDS = {
    "IfStmt", "ForStmt", "WhileStmt", "DoStmt", "CaseStmt", "ConditionalOperator",
}
_FEATURE_KINDS = {
    "ForStmt": "loop", "WhileStmt": "loop", "DoStmt": "loop", "SwitchStmt": "switch",
    "ConditionalOperator": "ternary", "IfStmt": "branch", "CallExpr": "call",
    "ArraySubscriptExpr": "array", "MemberExpr": "member",
}
_LENGTH_NAMES = re.compile(
    r"^(n|len|length|size|sz|count|cnt|num|nbytes|nelem|nmemb|cap|capacity|max|limit)$")

# stdio streams as clang sees them on Darwin and glibc.
STDOUT_NAMES = {"__stdoutp", "stdout"}
STDERR_NAMES = {"__stderrp", "stderr"}
STDIN_NAMES = {"__stdinp", "stdin"}
_STREAMS = STDOUT_NAMES | STDERR_NAMES | STDIN_NAMES
# function -> (index of the FILE * argument or None, reads stdin)
IO_FUNCTIONS: dict[str, tuple[int | None, bool]] = {
    "printf": (None, False), "puts": (None, False), "putchar": (None, False),
    "fprintf": (0, False), "fputs": (1, False), "fputc": (1, False), "putc": (1, False),
    "fwrite": (3, False), "fflush": (0, False),
    "getchar": (None, True), "getc": (0, True), "fgetc": (0, True),
}
# libc functions the rules translate: memory and strings (to loops and helpers), and the
# libm functions whose results are exact IEEE operations, so Blood gives the same bits.
LIBC_MEMORY = {"memset", "memcpy", "memmove", "memcmp", "strlen", "strcmp", "strncmp"}
LIBC_MATH = {
    "fabs", "fabsf", "sqrt", "sqrtf", "floor", "floorf", "ceil", "ceilf", "trunc", "truncf",
    "__inline_isfinitef", "__inline_isfinited", "__inline_isnanf", "__inline_isnand",
    "__inline_isinff", "__inline_isinfd",
    "__inline_isfinitel", "__inline_isnanl", "__inline_isinfl",
    "__builtin_isfinite", "__builtin_isnan", "__builtin_isinf", "__builtin_isinf_sign",
}
KNOWN_LIBC = LIBC_MEMORY | LIBC_MATH


@dc.dataclass(frozen=True)
class GlobalVar:
    """A file-scope variable the ports can see."""

    name: str
    vt: VT
    const: bool
    init: Any  # Python value (number, dict, list) or None when not a constant expression
    static: bool

    def to_dict(self) -> dict[str, Any]:
        from ..vtypes import blood_type

        return {"name": self.name, "blood": blood_type(self.vt), "const": self.const,
                "static": self.static}


@dc.dataclass(frozen=True)
class ScanReport:
    path: str
    sha256: str
    functions: tuple[CFunction, ...]
    graph: BehaviorGraph
    structs: tuple[StructT, ...] = ()
    globals_t: StructT | None = None
    globals: tuple[GlobalVar, ...] = ()
    tables: dict[str, tuple[ArrayT, list[Any]]] = dc.field(default_factory=dict)
    char_signed: bool = True
    # Other C files linked in: functions imported from them keep their own `file`.
    links: tuple[str, ...] = ()

    def function(self, name: str) -> CFunction:
        for f in self.functions:
            if f.name == name:
                return f
        raise KeyError(name)

    def portable(self) -> list[CFunction]:
        return [f for f in self.functions if f.portable]

    def imported(self, fn: CFunction) -> bool:
        """True for a function brought in from a linked file."""
        return bool(fn.file) and Path(fn.file).resolve() != Path(self.path).resolve()

    def global_var(self, name: str) -> GlobalVar:
        for g in self.globals:
            if g.name == name:
                return g
        raise KeyError(name)

    def to_dict(self) -> dict[str, Any]:
        from ..vtypes import blood_type

        own = [f for f in self.functions if not self.imported(f)]
        return {
            "schema": "crossmatch.scan/2",
            "path": self.path,
            "sha256": self.sha256,
            "char_signed": self.char_signed,
            "links": list(self.links),
            "functions": [f.to_dict() for f in self.functions],
            "structs": [s.to_dict() for s in self.structs],
            "globals": [g.to_dict() for g in self.globals],
            "tables": {n: blood_type(t) for n, (t, _) in self.tables.items()},
            "graph": self.graph.to_dict(),
            "summary": {
                "functions": len(own),
                "portable": sum(f.portable for f in own),
                "blocked": sum(not f.portable for f in own),
                "imported": len(self.functions) - len(own),
            },
        }


def scan_file(
    path: str | os.PathLike[str],
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
    shapes: Mapping[str, str] | None = None,
    link: Sequence[str | os.PathLike[str]] = (),
) -> ScanReport:
    """Scan one C file. `shapes` maps `FUNCTION.PARAM` to `len:NAME`, `fixed:N`, `cstring`
    or `single`, overriding the inferred length of a pointer parameter. `link` names other
    C files of the same program: a call to one of their non-static functions imports that
    function, and the functions of its own file it calls, instead of blocking the caller."""
    src = Path(path).resolve()
    data = src.read_bytes()
    root = dump_ast(src, include_dirs, defines)
    scanner = _Scanner(root, src, data, dict(shapes or {}))
    scanner.include_dirs, scanner.defines = include_dirs, defines
    scanner.linked = [_scan_linked(p, include_dirs, defines, shapes)
                      for p in dict.fromkeys(Path(p).resolve() for p in link) if p != src]
    return scanner.run()


_LINK_CACHE: dict[tuple[Any, ...], ScanReport] = {}
_LINK_CACHE_SIZE = 32


def _scan_linked(path: Path, include_dirs: Sequence[Path], defines: Sequence[str],
                 shapes: Mapping[str, str] | None) -> ScanReport:
    """Scan a linked file once per content and configuration: scanning a project links the
    same few files into many callers."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size, tuple(map(str, include_dirs)),
           tuple(defines), tuple(sorted((shapes or {}).items())))
    rep = _LINK_CACHE.get(key)
    if rep is None:
        rep = scan_file(path, include_dirs, defines, shapes)
        if len(_LINK_CACHE) >= _LINK_CACHE_SIZE:
            _LINK_CACHE.pop(next(iter(_LINK_CACHE)))
        _LINK_CACHE[key] = rep
    return rep


def _same_file(a: str | None, b: Path) -> bool:
    if not a:
        return False
    try:
        return Path(a).resolve() == b
    except OSError:  # pragma: no cover
        return False


def _strip(n: dict[str, Any]) -> dict[str, Any]:
    while n.get("kind") in ("ImplicitCastExpr", "ParenExpr", "ConstantExpr") and n.get("inner"):
        n = n["inner"][0]
    return n


def _int_value(n: dict[str, Any]) -> int | None:
    """The value of an integer constant expression made of literals and unary signs."""
    n = _strip(n)
    kind = n.get("kind")
    if kind in ("IntegerLiteral", "CharacterLiteral"):
        return int(n["value"])
    if kind == "UnaryOperator" and n.get("opcode") in ("-", "+", "~") and n.get("inner"):
        v = _int_value(n["inner"][0])
        if v is None:
            return None
        return -v if n["opcode"] == "-" else (~v if n["opcode"] == "~" else v)
    return None


def _float_value(n: dict[str, Any]) -> float | None:
    n = _strip(n)
    if n.get("kind") == "FloatingLiteral":
        return float(n["value"])
    if n.get("kind") == "UnaryOperator" and n.get("opcode") == "-" and n.get("inner"):
        v = _float_value(n["inner"][0])
        return None if v is None else -v
    iv = _int_value(n)
    return None if iv is None else float(iv)


_ESC = {"n": 10, "t": 9, "r": 13, "0": 0, "\\": 92, '"': 34, "'": 39, "a": 7, "b": 8,
        "f": 12, "v": 11}


def c_string_bytes(literal: str) -> bytes:
    """Bytes of a C string literal as clang prints it (with quotes and C escapes)."""
    body = literal[1:-1] if literal.startswith('"') else literal
    out = bytearray()
    i = 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out += c.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt == "x":
            j = i + 2
            while j < len(body) and body[j] in "0123456789abcdefABCDEF":
                j += 1
            out.append(int(body[i + 2:j], 16) & 0xFF)
            i = j
        elif nxt in "01234567":
            j = i + 1
            while j < len(body) and j < i + 4 and body[j] in "01234567":
                j += 1
            out.append(int(body[i + 1:j], 8) & 0xFF)
            i = j
        else:
            out.append(_ESC.get(nxt, ord(nxt)))
            i += 2
    return bytes(out)


def _init_value(vt: VT, n: dict[str, Any] | None) -> Any:
    """Evaluate a constant initializer into the Python value form; None if not constant."""
    if n is None:
        return _zero(vt)
    n = _strip(n)
    if isinstance(vt, CType):
        if vt.kind == "float":
            return _float_value(n)
        v = _int_value(n)
        return None if v is None else (bool(v) if vt.kind == "bool" else v)
    if isinstance(vt, ArrayT) and n.get("kind") == "StringLiteral":
        raw = c_string_bytes(n["value"]) + b"\0"
        vals = [b if b < 128 or not (isinstance(vt.elem, CType) and vt.elem.signed) else b - 256
                for b in raw[: vt.n]]
        return vals + [0] * (vt.n - len(vals))
    if n.get("kind") != "InitListExpr":
        return None
    items = n.get("inner", [])
    if isinstance(vt, ArrayT):
        vals = []
        for i in range(vt.n):
            v = _init_value(vt.elem, items[i]) if i < len(items) else _zero(vt.elem)
            if v is None:
                return None
            vals.append(v)
        return vals
    d = {}
    for i, f in enumerate(vt.fields):
        v = _init_value(f.type, items[i]) if i < len(items) else _zero(f.type)
        if v is None:
            return None
        d[f.name] = v
    return d


def _zero(vt: VT) -> Any:
    if isinstance(vt, CType):
        return False if vt.kind == "bool" else (0.0 if vt.kind == "float" else 0)
    if isinstance(vt, ArrayT):
        return [_zero(vt.elem) for _ in range(vt.n)]
    return {f.name: _zero(f.type) for f in vt.fields}


@dc.dataclass
class _Use:
    """How a pointer parameter is used in the body."""

    deref: bool = False  # *p, p->f
    literal_indices: set[int] = dc.field(default_factory=set)
    dynamic_index: bool = False
    arithmetic: bool = False
    null_check: bool = False
    passed: bool = False
    written: bool = False


@dc.dataclass
class _BodyInfo:
    calls: list[str] = dc.field(default_factory=list)
    blockers: list[Blocker] = dc.field(default_factory=list)
    features: set[str] = dc.field(default_factory=set)
    complexity: int = 1
    unsigned_arith: bool = False
    constants: list[str] = dc.field(default_factory=list)
    enum_constants: list[str] = dc.field(default_factory=list)
    tables: list[str] = dc.field(default_factory=list)
    globals_used: list[str] = dc.field(default_factory=list)
    io_calls: list[str] = dc.field(default_factory=list)
    external: list[str] = dc.field(default_factory=list)
    reads_stdin: bool = False
    uses: dict[str, _Use] = dc.field(default_factory=dict)
    assigned_params: set[str] = dc.field(default_factory=set)


class _Scanner:
    def __init__(self, root: dict[str, Any], src: Path, data: bytes, shapes: dict[str, str]):
        self.top = root.get("inner", [])
        self.src = src
        self.data = data
        self.shapes = shapes
        self.env = TypeEnv(self.top)
        _annotate_enum_types(root, self.env)
        self.defined = {
            n["name"] for n in self.top
            if n.get("kind") == "FunctionDecl" and _same_file(n.get("_file"), src)
            and _has_body(n)
        }
        self.include_dirs: Sequence[Path] = ()
        self.defines: Sequence[str] = ()
        self.extents: dict[str, int | None] = {}
        self.consts: dict[str, tuple[CType, int]] = {}
        self.tables: dict[str, tuple[ArrayT, list[Any]]] = {}
        self.globals: dict[str, GlobalVar] = {}
        self.global_blockers: dict[str, Blocker] = {}
        self.linked: list[ScanReport] = []
        self._collect_globals()

    # -- globals --------------------------------------------------------------------------
    def _collect_globals(self) -> None:
        for n in self.top:
            if n.get("kind") != "VarDecl" or not n.get("name"):
                continue
            name = n["name"]
            if name in _STREAMS:
                continue
            qual = n.get("type", {}).get("qualType", "")
            const = qual.strip().startswith("const ")
            init = n["inner"][0] if n.get("inner") else None
            try:
                vt = self.env.resolve(qual)
            except Unresolved as exc:
                self.global_blockers[name] = Blocker("global-state", f"`{name}`: {exc.detail}")
                continue
            if isinstance(vt, PointerT):
                self.global_blockers[name] = Blocker(
                    "global-state", f"`{name}` is a pointer; pointer globals have no shape")
                continue
            if n.get("storageClass") == "extern" and init is None and not _same_file(
                    n.get("_file"), self.src):
                self.global_blockers[name] = Blocker(
                    "global-state", f"`{name}` is defined in another file")
                continue
            value = _init_value(vt, init)
            if value is None:
                if const:
                    self.global_blockers[name] = Blocker(
                        "global-state", f"const `{name}` has an initializer Crossmatch cannot "
                                        "evaluate")
                    continue
                value = _zero(vt)
            if const and isinstance(vt, CType) and vt.kind == "int" and isinstance(value, int):
                self.consts[name] = (vt, value)
                continue
            if const and isinstance(vt, ArrayT) and isinstance(vt.elem, CType) and value:
                self.tables[name] = (vt, value)
                continue
            self.globals[name] = GlobalVar(name, vt, const, value,
                                           n.get("storageClass") == "static")

    # -- main -----------------------------------------------------------------------------
    def _declared_extents(self) -> None:
        """`uint8_t out[8]` is a pointer to clang but a promise of 8 elements to the reader.
        Evaluate every declared parameter size (numbers, macros, enums, `sizeof`)."""
        exprs: list[str] = []
        for n in self.top:
            if (n.get("kind") == "FunctionDecl" and _same_file(n.get("_file"), self.src)
                    and _has_body(n)):
                for p in n["inner"]:
                    if p.get("kind") == "ParmVarDecl":
                        e = self._param_bracket(p)
                        if e is not None and not e.isdigit():
                            exprs.append(e)
        self.extents = dict(eval_int_exprs(self.src, exprs, self.include_dirs, self.defines))

    def _param_bracket(self, p: dict[str, Any]) -> str | None:
        """The text inside the last `[...]` of a parameter's declarator, if it has one."""
        begin, end = p.get("_begin"), p.get("_end")
        if begin is None or end is None:
            return None
        text = self.data[begin:end].decode("utf-8", "replace")
        m = re.search(r"\[\s*(?:static\s+)?([^\[\]]+?)\s*\]\s*$", text)
        return m.group(1) if m else None

    def declared_extent(self, p: dict[str, Any]) -> int | None:
        e = self._param_bracket(p)
        if e is None:
            return None
        if e.isdigit():
            return int(e)
        v = self.extents.get(e)
        return v if v is not None and v > 0 else None

    def run(self) -> ScanReport:
        self._declared_extents()
        funcs: list[CFunction] = []
        seen: set[str] = set()
        for n in self.top:
            if n.get("kind") != "FunctionDecl" or not _same_file(n.get("_file"), self.src):
                continue
            if n.get("isImplicit") or not _has_body(n) or n["name"] in seen:
                continue
            seen.add(n["name"])
            funcs.append(self._function(n))
        funcs = self._import_linked(funcs)
        funcs = self._propagate(funcs)
        used = [g for g in self.globals.values()
                if any(g.name in f.globals_used for f in funcs if f.portable)]
        globals_t = None
        if used:
            globals_t = StructT("Globals", "struct crossmatch_globals",
                                tuple(Field(g.name, g.vt) for g in used))
            inits = {g.name: g.init for g in used}
            consts = tuple(g.name for g in used if g.const)
            funcs = [dc.replace(f, globals_t=globals_t, global_inits=inits, const_globals=consts)
                     if f.needs_globals else f for f in funcs]
        graph = BehaviorGraph.build({f.name: f.calls for f in funcs})
        return ScanReport(
            str(self.src), hashlib.sha256(self.data).hexdigest(), tuple(funcs), graph,
            structs=tuple(self.env.structs()), globals_t=globals_t,
            globals=tuple(used), tables=self.tables, char_signed=self.env.char_signed,
            links=tuple(r.path for r in self.linked),
        )

    def _function(self, fn: dict[str, Any]) -> CFunction:
        parm_nodes = [p for p in fn["inner"] if p.get("kind") == "ParmVarDecl"]
        body = next(c for c in fn["inner"] if c.get("kind") == "CompoundStmt")
        begin, end = fn.get("_begin"), body.get("_end")
        text = self.data[begin:end].decode("utf-8", "replace") if begin is not None and end else ""
        qual = fn.get("type", {}).get("qualType", "")
        ret_text = (fn.get("type", {}).get("desugaredQualType") or qual).split("(")[0].strip()
        blockers: list[Blocker] = []
        if "..." in qual:
            blockers.append(Blocker("variadic", "variadic functions are not supported"))
        if fn["name"] == "main":
            blockers.append(Blocker("entry-point", "`main` is the program's entry point and "
                                    "stays in C"))

        info = self._analyze_body(body, {p["id"]: p["name"] for p in parm_nodes})

        # return type
        ret_c = parse_ctype(ret_text)
        ret_vt: Any = None
        if ret_c.kind != "void":
            try:
                rv = self.env.resolve(ret_text)
            except Unresolved as exc:
                blockers.append(Blocker(exc.code, f"return type: {exc.detail}"))
                rv = None
            if isinstance(rv, PointerT):
                blockers.append(Blocker("pointer-return", f"returns `{ret_text}`"))
                rv = None
            ret_vt = rv
            if isinstance(rv, CType):
                ret_c = rv
        # parameters
        params: list[Param] = []
        length_params: set[str] = set()
        for p in parm_nodes:
            shape, why = self._shape(fn["name"], p, parm_nodes, info)
            raw = p.get("type", {}).get("qualType", "")
            ctype = self.env.scalar(raw) if shape is None or shape.kind == "scalar" else (
                parse_ctype(raw))
            if shape is None:
                blockers.append(why or Blocker("unsupported-type", f"param `{p['name']}`"))
            elif shape.kind == "buffer" and shape.length:
                length_params.add(shape.length)
            params.append(Param(p["name"], ctype, shape))

        blockers += info.blockers
        for gname in info.globals_used:
            if gname in self.global_blockers:
                blockers.append(self.global_blockers[gname])
        has_effect = (any(p.shape is not None and p.shape.mutable for p in params)
                      or info.globals_used or info.io_calls or info.calls)
        if ret_c.kind == "void" and not has_effect:
            blockers.append(Blocker("void-return", "returns nothing and changes nothing visible"))
        features = set(info.features)
        for use in info.uses.values():
            if use.null_check:
                features.add("null-check")
            if use.arithmetic:
                features.add("pointer-arith")
        return CFunction(
            name=fn["name"], ret=ret_c, params=tuple(params), file=fn.get("_file") or "",
            line=fn.get("_line", 0), internal=fn.get("storageClass") == "static", source=text,
            calls=tuple(dict.fromkeys(info.calls)), blockers=tuple(_dedupe(blockers)),
            features=tuple(sorted(features)), complexity=info.complexity,
            unsigned_arith=info.unsigned_arith,
            constants=tuple((n, self.consts[n][0].blood or "", self.consts[n][1])
                            for n in dict.fromkeys(info.constants))
            + tuple((n, "i32", self.env.enum_values[n])
                    for n in dict.fromkeys(info.enum_constants)),
            ret_vt=ret_vt,
            globals_used=tuple(dict.fromkeys(g for g in info.globals_used if g in self.globals)),
            tables=tuple(dict.fromkeys(info.tables)),
            needs_io=bool(info.io_calls), reads_stdin=info.reads_stdin,
            io_calls=tuple(dict.fromkeys(info.io_calls)),
            external_calls=tuple(dict.fromkeys(info.external)), ast=body,
        )

    # -- shapes ---------------------------------------------------------------------------
    def _shape(self, fname: str, p: dict[str, Any], all_params: list[dict[str, Any]],
               info: _BodyInfo) -> tuple[Shape | None, Blocker | None]:
        name = p["name"]
        raw = p.get("type", {}).get("qualType", "")
        try:
            t = self.env.resolve(raw)
        except Unresolved as exc:
            return None, Blocker(exc.code, f"param `{name}`: {exc.detail}")
        if isinstance(t, CType):
            return Shape("scalar", t), None
        if isinstance(t, StructT):
            return Shape("struct", t, "value"), None
        if isinstance(t, ArrayT):  # pragma: no cover - array params decay to pointers
            return None, Blocker("unsupported-type", f"param `{name}`")
        if t.pointee is None:
            code = "file-io" if "FILE" in t.text else "pointer-param"
            return None, Blocker(code, f"param `{name}`: `{t.text}` has no Blood shape")
        use = info.uses.get(name, _Use())
        mode = "in" if t.const else "inout"
        override = self.shapes.get(f"{fname}.{name}")
        if isinstance(t.pointee, StructT) and not override:
            if use.dynamic_index or use.arithmetic or use.literal_indices - {0}:
                length = self._length_param(name, p, all_params)
                if length is None:
                    declared = self.declared_extent(p)
                    if declared is not None:
                        return Shape("buffer", t.pointee, mode, fixed=declared), None
                    return None, Blocker("pointer-length-unknown",
                                         f"param `{name}` indexes structs with no length; "
                                         f"pass --shape {fname}.{name}=len:PARAM")
                return Shape("buffer", t.pointee, mode, length=length), None
            return Shape("struct", t.pointee, mode), None
        if isinstance(t.pointee, ArrayT):
            return None, Blocker("pointer-param", f"param `{name}`: pointer to array")
        elem: VT = t.pointee
        if override:
            return self._override(fname, name, override, elem, mode, all_params, t)
        single_use = not use.dynamic_index and not use.arithmetic and not use.passed
        if single_use and (use.literal_indices or use.deref):
            n = max(use.literal_indices | ({0} if use.deref else set())) + 1
            return Shape("buffer", elem, mode, fixed=n), None
        length = self._length_param(name, p, all_params)
        if length is not None:
            return Shape("buffer", elem, mode, length=length), None
        declared = self.declared_extent(p)  # `uint8_t out[8]`
        if declared is not None:
            return Shape("buffer", elem, mode, fixed=declared), None
        if t.is_char and t.const:
            return Shape("cstring", elem, "in"), None
        return None, Blocker(
            "pointer-length-unknown",
            f"param `{name}`: cannot tell how many elements `{t.text}` points to; pass "
            f"--shape {fname}.{name}=len:PARAM, fixed:N, cstring or single")

    def _override(self, fname: str, name: str, spec: str, elem: VT, mode: str,
                  all_params: list[dict[str, Any]], t: PointerT
                  ) -> tuple[Shape | None, Blocker | None]:
        kind, _, arg = spec.partition(":")
        if kind == "len" and arg in {q["name"] for q in all_params}:
            return Shape("buffer", elem, mode, length=arg), None
        if kind == "fixed" and arg.isdigit() and int(arg) > 0:
            return Shape("buffer", elem, mode, fixed=int(arg)), None
        if kind == "single":
            if isinstance(elem, StructT):
                return Shape("struct", elem, mode), None
            return Shape("buffer", elem, mode, fixed=1), None
        if kind == "cstring" and t.is_char:
            return Shape("cstring", elem, "in"), None
        return None, Blocker("bad-shape", f"--shape {fname}.{name}={spec} does not apply")

    def _length_param(self, name: str, p: dict[str, Any],
                      all_params: list[dict[str, Any]]) -> str | None:
        ints = []
        for q in all_params:
            if q is p:
                continue
            try:
                qt = self.env.resolve(q.get("type", {}).get("qualType", ""))
            except Unresolved:
                continue
            if isinstance(qt, CType) and qt.kind == "int":
                ints.append(q)
        pat = re.compile(rf"^(n_?{re.escape(name)}|{re.escape(name)}_?"
                         r"(len|length|size|sz|count|cnt|n|max|cap))$")
        idx = all_params.index(p)
        ordered = sorted(ints, key=lambda q: (all_params.index(q) < idx,
                                              abs(all_params.index(q) - idx)))
        for q in ordered:
            if pat.match(q["name"]):
                return q["name"]
        for q in ordered:
            if _LENGTH_NAMES.match(q["name"]):
                return q["name"]
        return None

    # -- bodies ---------------------------------------------------------------------------
    def _analyze_body(self, body: dict[str, Any], params: dict[str, str]) -> _BodyInfo:
        info = _BodyInfo()
        local_ids: set[str] = set(params)
        ok_streams: set[int] = set()

        def ref_name(n: dict[str, Any]) -> tuple[str | None, str | None]:
            n = _strip(n)
            if n.get("kind") == "DeclRefExpr":
                ref = n.get("referencedDecl", {})
                return ref.get("kind"), ref.get("name")
            return None, None

        def pointer_param(n: dict[str, Any]) -> str | None:
            kind, name = ref_name(n)
            if kind == "ParmVarDecl" and name in params.values():
                t = n.get("type", {}).get("qualType", "")
                inner = _strip(n)
                t = inner.get("type", {}).get("qualType", t)
                if "*" in t:
                    return name
            return None

        def use(name: str) -> _Use:
            return info.uses.setdefault(name, _Use())

        def walk(n: dict[str, Any], parent: dict[str, Any] | None) -> None:
            kind = n.get("kind", "")
            if kind == "VarDecl":
                local_ids.add(n["id"])
                # Register a struct-typed local's type, so the port's types.blood defines it.
                # A type with no Blood shape just stays unregistered; the rules then leave
                # the function to a model, and the compiler judges whatever comes back.
                with contextlib.suppress(Unresolved):
                    self.env.resolve(n.get("type", {}).get("qualType", ""))
                if n.get("storageClass") == "static":
                    info.blockers.append(Blocker(
                        "static-local", f"`static {n.get('name')}` keeps hidden state"))
                if "volatile" in n.get("type", {}).get("qualType", ""):
                    info.blockers.append(Blocker("volatile", f"local `{n.get('name')}`"))
            elif kind == "DeclRefExpr":
                ref = n.get("referencedDecl", {})
                if ref.get("kind") == "VarDecl" and ref.get("id") not in local_ids:
                    gname = ref.get("name", "?")
                    if gname in _STREAMS:
                        if id(n) not in ok_streams:
                            info.blockers.append(Blocker(
                                "file-io", f"`{gname}` used outside a supported stdio call"))
                    elif gname in self.consts:
                        info.constants.append(gname)
                    elif gname in self.tables:
                        info.tables.append(gname)
                    elif gname in self.globals or gname in self.global_blockers:
                        info.globals_used.append(gname)
                    else:
                        info.blockers.append(Blocker("global-state", f"`{gname}`"))
                elif ref.get("kind") == "EnumConstantDecl" and ref.get("name") in (
                        self.env.enum_values):
                    info.enum_constants.append(ref["name"])
            elif kind == "ArraySubscriptExpr":
                base, index = n["inner"][0], n["inner"][1]
                pname = pointer_param(base)
                if pname:
                    lit = _int_value(index)
                    if lit is not None and lit >= 0:
                        use(pname).literal_indices.add(lit)
                    else:
                        use(pname).dynamic_index = True
                    if parent is not None and parent.get("kind") == "UnaryOperator" and (
                            parent.get("opcode") == "&"):
                        use(pname).arithmetic = True  # `&p[k]` points on into the buffer
            elif kind == "MemberExpr" and n.get("isArrow"):
                pname = pointer_param(n["inner"][0])
                if pname:
                    use(pname).deref = True
            elif kind == "UnaryOperator":
                op = n.get("opcode", "")
                pname = pointer_param(n["inner"][0])
                if pname:
                    if op == "*":
                        use(pname).deref = True
                    elif op in ("++", "--"):
                        use(pname).arithmetic = True
                    elif op == "!":
                        use(pname).null_check = True
                elif op == "&":
                    info.features.add("address-of")
            elif kind in ("BinaryOperator", "CompoundAssignOperator"):
                op = n.get("opcode", "")
                lhs, rhs = n["inner"][0], n["inner"][1]
                for side in (lhs, rhs):
                    pname = pointer_param(side)
                    if not pname:
                        continue
                    if op in ("+", "-", "+=", "-="):
                        use(pname).arithmetic = True
                    elif op in ("==", "!=", "<", ">", "<=", ">=", "&&", "||"):
                        use(pname).null_check = True
                    elif op == "=":
                        use(pname).arithmetic = True  # aliasing: treat like arithmetic
                if op in ("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="):
                    k, nm = ref_name(lhs)
                    if k == "ParmVarDecl":
                        info.assigned_params.add(nm or "")
            elif kind == "CallExpr":
                callee = _callee_name(n)
                args = n.get("inner", [])[1:]
                for a in args:
                    pname = pointer_param(a)
                    if pname:
                        use(pname).passed = True
                if callee is None:
                    info.blockers.append(Blocker("indirect-call", "call through a pointer"))
                elif callee in self.defined:
                    info.calls.append(callee)
                elif callee in IO_FUNCTIONS:
                    stream_at, reads = IO_FUNCTIONS[callee]
                    if stream_at is not None:
                        stream = _strip(args[stream_at]) if stream_at < len(args) else {}
                        _, sname = ref_name(stream)
                        allowed = STDIN_NAMES if reads else STDOUT_NAMES | STDERR_NAMES
                        if sname in allowed:
                            ok_streams.add(id(stream))
                        else:
                            info.blockers.append(Blocker(
                                "file-io", f"`{callee}` on a stream other than stdin, stdout "
                                           "or stderr"))
                    info.io_calls.append(callee)
                    info.reads_stdin |= reads
                elif callee in KNOWN_LIBC:
                    info.features.add("libc")
                else:
                    info.blockers.append(Blocker("external-call", f"calls `{callee}`"))
                    info.external.append(callee)
            elif kind in ("GotoStmt", "LabelStmt", "IndirectGotoStmt"):
                info.blockers.append(Blocker("goto", "goto and labels have no Blood equivalent"))
            elif kind in ("GCCAsmStmt", "MSAsmStmt", "AsmStmt"):
                info.blockers.append(Blocker("inline-asm", "inline assembly"))
            elif kind in ("VAArgExpr", "StmtExpr"):
                info.blockers.append(Blocker("unsupported-construct", kind))
            if kind in ("BinaryOperator", "CompoundAssignOperator", "UnaryOperator"):
                op = n.get("opcode", "")
                t = self.env.scalar(n.get("type", {}).get("desugaredQualType")
                                    or n.get("type", {}).get("qualType", ""))
                if kind != "UnaryOperator" and op in ("&&", "||"):
                    info.complexity += 1
                if t.kind == "int" and not t.signed and op in _UNSIGNED_ARITH_OPS:
                    info.unsigned_arith = True
                if op in ("++", "--"):
                    info.features.add("mutation")
            if kind in _BRANCH_KINDS:
                info.complexity += 1
            if kind in _FEATURE_KINDS:
                info.features.add(_FEATURE_KINDS[kind])
            for child in n.get("inner", []):
                walk(child, n)

        walk(body, None)
        return info

    # -- other files ----------------------------------------------------------------------
    def _import_linked(self, funcs: list[CFunction]) -> list[CFunction]:
        """Resolve calls to the non-static functions of the linked files.

        A callee comes with every function of its own file that it reaches, and each keeps
        its own `file`, so the oracle checks it with that file compiled in. The import is
        refused when one of them is blocked, uses its file's globals, or would clash with a
        name, a struct or a table of this file.
        """
        if not self.linked:
            return funcs
        index: dict[str, ScanReport] = {}
        for rep in self.linked:
            for f in rep.functions:
                if not f.internal:
                    index.setdefault(f.name, rep)
        local = {f.name for f in funcs}
        here = {s.name: s for s in self.env.structs()}
        imported: dict[str, CFunction] = {}
        verdicts: dict[str, Blocker | None] = {}

        def reach(rep: ScanReport, name: str) -> list[str]:
            out: list[str] = []
            todo = [name]
            while todo:
                c = todo.pop()
                if c not in out:
                    out.append(c)
                    todo += [d for d in rep.graph.callees(c) if d not in out]
            return out

        def refusal(rep: ScanReport, name: str, f: CFunction) -> Blocker | None:
            where = Path(rep.path).name
            if not f.portable:
                return Blocker("calls-blocked", f"calls `{name}` in {where}, which is blocked: "
                               + ", ".join(sorted({b.code for b in f.blockers})))
            if f.needs_globals:
                return Blocker("cross-file", f"`{f.name}` in {where} uses that file's globals")
            prior = imported.get(f.name)
            if f.name in local or (prior is not None and prior.file != f.file):
                return Blocker("cross-file", f"`{f.name}` in {where} has the same name as a "
                               "function here")
            for t in f.tables:
                if t in self.tables and self.tables[t] != rep.tables[t]:
                    return Blocker("cross-file", f"table `{t}` in {where} differs from the "
                                   "one here")
            for st in rep.structs:
                words = {st.name, st.c_spelling.split()[-1]}
                if any(re.search(rf"\b{re.escape(w)}\b", f.source) for w in words) and (
                        here.get(st.name) != st):
                    return Blocker("cross-file", f"struct `{st.c_spelling}` in {where} is not "
                                   "the same here")
            return None

        def resolve(name: str) -> Blocker | None:
            if name not in verdicts:
                rep = index[name]
                closure = [rep.function(c) for c in reach(rep, name)]
                why = next((b for f in closure if (b := refusal(rep, name, f))), None)
                verdicts[name] = why
                if why is None:
                    for f in closure:
                        imported.setdefault(f.name, f)
                        for t in f.tables:
                            self.tables.setdefault(t, rep.tables[t])
            return verdicts[name]

        out: list[CFunction] = []
        for f in funcs:
            linked = [c for c in f.external_calls if c in index]
            if not linked:
                out.append(f)
                continue
            blockers = list(f.blockers)
            calls = list(f.calls)
            for c in linked:
                blockers.remove(Blocker("external-call", f"calls `{c}`"))
                why = resolve(c)
                if why is None:
                    calls.append(c)
                else:
                    blockers.append(why)
            out.append(dc.replace(f, blockers=tuple(_dedupe(blockers)),
                                  calls=tuple(dict.fromkeys(calls))))
        return out + list(imported.values())

    # -- propagation ----------------------------------------------------------------------
    def _propagate(self, funcs: list[CFunction]) -> list[CFunction]:
        """Callers inherit blockers, the need for Globals, and the need for CIo."""
        by_name = {f.name: f for f in funcs}
        changed = True
        while changed:
            changed = False
            for name, f in list(by_name.items()):
                extra = [Blocker("calls-blocked", f"calls `{c}`") for c in f.calls
                         if c in by_name and not by_name[c].portable and c != name]
                extra = [b for b in extra if b not in f.blockers]
                callees = [by_name[c] for c in f.calls if c in by_name]
                needs_g = bool(f.globals_used) or any(c.needs_globals for c in callees)
                needs_io = bool(f.io_calls) or any(c.needs_io for c in callees)
                reads = f.reads_stdin or any(c.reads_stdin for c in callees)
                if extra or needs_g != f.needs_globals or needs_io != f.needs_io or (
                        reads != f.reads_stdin):
                    by_name[name] = dc.replace(f, blockers=f.blockers + tuple(extra),
                                               needs_globals=needs_g, needs_io=needs_io,
                                               reads_stdin=reads)
                    changed = True
        return [by_name[f.name] for f in funcs]


def _annotate_enum_types(root: dict[str, Any], env: TypeEnv) -> None:
    """Give every enum-typed node its integer type as `desugaredQualType`, so expression
    translation sees `unsigned int` where C does."""
    cache: dict[str, str | None] = {}

    def walk(n: dict[str, Any]) -> None:
        t = n.get("type")
        if isinstance(t, dict):
            q = t.get("qualType", "")
            if q not in cache:
                under = env.enum_underlying(q)
                m = re.match(r"^(.*?)\s*(\[\d+\](?:\s*\[\d+\])*)$", q) if under is None else None
                if m:  # an array of an enum: `scw_profile_t [2]` -> `unsigned int [2]`
                    elem = env.enum_underlying(m.group(1))
                    under = f"{elem} {m.group(2)}" if elem else None
                cache[q] = under
            under = cache[q]
            if under is not None:
                t["desugaredQualType"] = under
        for c in n.get("inner", []):
            if isinstance(c, dict):
                walk(c)

    walk(root)


def node_ctype(node: dict[str, Any]) -> CType:
    """The scalar C type of an AST node (expressions, declarations)."""
    t = node.get("type", {})
    text = t.get("desugaredQualType") or t.get("qualType", "")
    ct = parse_ctype(_resolve_builtin(text))
    if ct.plain_char:
        from .types import char_is_signed

        ct = dc.replace(ct, signed=char_is_signed())
    return ct


_BUILTIN_TYPEDEFS = {
    "size_t": "unsigned long", "ssize_t": "long", "ptrdiff_t": "long", "intptr_t": "long",
    "uintptr_t": "unsigned long",
    **{f"int{b}_t": t for b, t in ((8, "signed char"), (16, "short"), (32, "int"),
                                    (64, "long long"))},
    **{f"uint{b}_t": t for b, t in ((8, "unsigned char"), (16, "unsigned short"),
                                     (32, "unsigned int"), (64, "unsigned long long"))},
}


def _resolve_builtin(text: str) -> str:
    bare = re.sub(r"\b(const|volatile)\b", " ", text).strip()
    return _BUILTIN_TYPEDEFS.get(bare, text)


def _has_body(fn: dict[str, Any]) -> bool:
    return any(c.get("kind") == "CompoundStmt" for c in fn.get("inner", []))


def _dedupe(blockers: list[Blocker]) -> list[Blocker]:
    seen: dict[tuple[str, str], Blocker] = {}
    for b in blockers:
        seen.setdefault((b.code, b.detail), b)
    return list(seen.values())


def _callee_name(call: dict[str, Any]) -> str | None:
    kids = call.get("inner", [])
    if not kids:
        return None
    node = _strip(kids[0])
    if node.get("kind") == "DeclRefExpr":
        ref = node.get("referencedDecl", {})
        if ref.get("kind") == "FunctionDecl":
            return ref.get("name")
    return None


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def is_identifier(text: str) -> bool:
    return bool(_IDENT.fullmatch(text))
