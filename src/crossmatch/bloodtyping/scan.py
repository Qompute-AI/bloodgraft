"""Turn a clang AST into `CFunction` records with portability verdicts."""

from __future__ import annotations

import dataclasses as dc
import hashlib
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model import Blocker, CFunction, CType, Param, parse_ctype
from .clang import dump_ast
from .graph import BehaviorGraph

_UNSIGNED_ARITH_OPS = {"+", "-", "*", "<<", "+=", "-=", "*=", "<<="}
_BRANCH_KINDS = {
    "IfStmt", "ForStmt", "WhileStmt", "DoStmt", "CaseStmt", "ConditionalOperator",
}
_FEATURE_KINDS = {
    "ForStmt": "loop", "WhileStmt": "loop", "DoStmt": "loop", "SwitchStmt": "switch",
    "ConditionalOperator": "ternary", "IfStmt": "branch", "CallExpr": "call",
    "ArraySubscriptExpr": "array", "MemberExpr": "member",
}


@dc.dataclass(frozen=True)
class ScanReport:
    path: str
    sha256: str
    functions: tuple[CFunction, ...]
    graph: BehaviorGraph

    def function(self, name: str) -> CFunction:
        for f in self.functions:
            if f.name == name:
                return f
        raise KeyError(name)

    def portable(self) -> list[CFunction]:
        return [f for f in self.functions if f.portable]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "crossmatch.scan/1",
            "path": self.path,
            "sha256": self.sha256,
            "functions": [f.to_dict() for f in self.functions],
            "graph": self.graph.to_dict(),
            "summary": {
                "functions": len(self.functions),
                "portable": len(self.portable()),
                "blocked": len(self.functions) - len(self.portable()),
            },
        }


def scan_file(
    path: str | os.PathLike[str],
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
) -> ScanReport:
    src = Path(path).resolve()
    data = src.read_bytes()
    root = dump_ast(src, include_dirs, defines)
    funcs = _extract(root, src, data)
    funcs = _propagate(funcs)
    graph = BehaviorGraph.build({f.name: f.calls for f in funcs})
    return ScanReport(str(src), hashlib.sha256(data).hexdigest(), tuple(funcs), graph)


def _same_file(a: str | None, b: Path) -> bool:
    if not a:
        return False
    try:
        return Path(a).resolve() == b
    except OSError:  # pragma: no cover
        return False


_TYPEDEFS: dict[str, str] = {}
_QUAL = re.compile(r"\b(const|volatile)\b")


def _resolve(text: str) -> str:
    """Resolve a typedef chain (`uint32_t` -> `__uint32_t` -> `unsigned int`)."""
    seen: set[str] = set()
    cur = text.strip()
    while True:
        bare = _QUAL.sub(" ", cur).strip()
        if bare in _TYPEDEFS and bare not in seen:
            seen.add(bare)
            quals = " ".join(_QUAL.findall(cur))
            cur = f"{quals} {_TYPEDEFS[bare]}".strip()
        else:
            return cur


def _types(node: dict[str, Any]) -> CType:
    t = node.get("type", {})
    return parse_ctype(_resolve(t.get("desugaredQualType") or t.get("qualType", "")))


def _extract(root: dict[str, Any], src: Path, data: bytes) -> list[CFunction]:
    top = root.get("inner", [])
    _TYPEDEFS.clear()
    for n in top:
        if n.get("kind") == "TypedefDecl":
            _TYPEDEFS[n["name"]] = n.get("type", {}).get("qualType", "")
    defined = {
        n["name"]
        for n in top
        if n.get("kind") == "FunctionDecl" and _same_file(n.get("_file"), src) and _has_body(n)
    }
    consts = _global_const_scalars(top)
    out: list[CFunction] = []
    seen: set[str] = set()
    for n in top:
        if n.get("kind") != "FunctionDecl" or not _same_file(n.get("_file"), src):
            continue
        if n.get("isImplicit") or not _has_body(n) or n["name"] in seen:
            continue
        seen.add(n["name"])
        out.append(_function(n, data, defined, consts))
    return out


def _has_body(fn: dict[str, Any]) -> bool:
    return any(c.get("kind") == "CompoundStmt" for c in fn.get("inner", []))


def _int_value(n: dict[str, Any]) -> int | None:
    """The value of an integer constant initializer, or None if it is not a plain literal."""
    kind = n.get("kind")
    if kind in ("ImplicitCastExpr", "ParenExpr", "ConstantExpr") and n.get("inner"):
        return _int_value(n["inner"][0])
    if kind == "IntegerLiteral":
        return int(n["value"])
    if kind == "UnaryOperator" and n.get("opcode") in ("-", "+") and n.get("inner"):
        v = _int_value(n["inner"][0])
        return None if v is None else (-v if n["opcode"] == "-" else v)
    return None


def _global_const_scalars(top: list[dict[str, Any]]) -> dict[str, tuple[CType, int]]:
    """`const` integer globals with literal initializers: name -> (type, value).

    Only these can be inlined into a port. Any other global, const or not, is state.
    """
    out: dict[str, tuple[CType, int]] = {}
    for n in top:
        if n.get("kind") != "VarDecl":
            continue
        t = _types(n)
        qual = n.get("type", {}).get("qualType", "")
        if not qual.startswith("const ") or t.kind != "int" or not n.get("inner"):
            continue
        value = _int_value(n["inner"][0])
        if value is not None:
            out[n["name"]] = (t, value)
    return out


def node_ctype(node: dict[str, Any]) -> CType:
    """The C type of any AST node that has one (expressions, declarations)."""
    return _types(node)


def _return_type(fn: dict[str, Any]) -> CType:
    t = fn.get("type", {})
    text = t.get("desugaredQualType") or t.get("qualType", "")
    ret = text.split("(")[0].strip()
    return parse_ctype(_resolve(ret))


def _function(
    fn: dict[str, Any], data: bytes, defined: set[str], consts: dict[str, tuple[CType, int]]
) -> CFunction:
    params = tuple(
        Param(p["name"], _types(p)) for p in fn["inner"] if p.get("kind") == "ParmVarDecl"
    )
    ret = _return_type(fn)
    body = next(c for c in fn["inner"] if c.get("kind") == "CompoundStmt")
    begin = fn.get("_begin")
    end = body.get("_end")
    text = data[begin:end].decode("utf-8", "replace") if begin is not None and end else ""
    qual = fn.get("type", {}).get("qualType", "")

    blockers: list[Blocker] = []
    for p in params:
        blockers += _type_blockers(p.ctype, f"param `{p.name}`", "param")
    blockers += _type_blockers(ret, "return type", "return")
    if ret.kind == "void":
        blockers.append(Blocker("void-return", "no observable result to compare"))
    if "..." in qual:
        blockers.append(Blocker("variadic", "variadic functions are not supported"))

    info = _analyze_body(body, {p["id"] for p in fn["inner"] if p.get("kind") == "ParmVarDecl"},
                         defined, consts)
    blockers += info.blockers
    return CFunction(
        name=fn["name"],
        ret=ret,
        params=params,
        file=fn.get("_file") or "",
        line=fn.get("_line", 0),
        internal=fn.get("storageClass") == "static",
        source=text,
        calls=tuple(dict.fromkeys(info.calls)),
        blockers=tuple(_dedupe(blockers)),
        features=tuple(sorted(info.features)),
        complexity=info.complexity,
        unsigned_arith=info.unsigned_arith,
        constants=tuple(
            (name, consts[name][0].blood or "", consts[name][1])
            for name in dict.fromkeys(info.constants)
        ),
        ast=body,
    )


def _type_blockers(t: CType, where: str, role: str) -> list[Blocker]:
    out: list[Blocker] = []
    if t.kind == "pointer":
        out.append(Blocker(f"pointer-{role}", f"{where}: `{t.text}`"))
    elif t.kind == "record":
        out.append(Blocker(f"struct-{role}", f"{where}: `{t.text}`"))
    elif t.kind == "other":
        out.append(Blocker("unsupported-type", f"{where}: `{t.text}`"))
    if t.volatile:
        out.append(Blocker("volatile", where))
    if t.plain_char:
        out.append(
            Blocker("plain-char", f"{where}: `char` signedness is platform-defined; use int8_t")
        )
    return out


def _dedupe(blockers: list[Blocker]) -> list[Blocker]:
    seen: dict[tuple[str, str], Blocker] = {}
    for b in blockers:
        seen.setdefault((b.code, b.detail), b)
    return list(seen.values())


@dc.dataclass
class _BodyInfo:
    calls: list[str] = dc.field(default_factory=list)
    blockers: list[Blocker] = dc.field(default_factory=list)
    features: set[str] = dc.field(default_factory=set)
    complexity: int = 1
    unsigned_arith: bool = False
    constants: list[str] = dc.field(default_factory=list)


def _analyze_body(
    body: dict[str, Any], param_ids: set[str], defined: set[str],
    consts: dict[str, tuple[CType, int]],
) -> _BodyInfo:
    info = _BodyInfo()
    local_ids: set[str] = set(param_ids)

    def walk(n: dict[str, Any]) -> None:
        kind = n.get("kind", "")
        if kind == "VarDecl":
            local_ids.add(n["id"])
            if n.get("storageClass") == "static":
                info.blockers.append(
                    Blocker("static-local", f"`static {n.get('name')}` keeps state")
                )
            if "volatile" in n.get("type", {}).get("qualType", ""):
                info.blockers.append(Blocker("volatile", f"local `{n.get('name')}`"))
        elif kind == "DeclRefExpr":
            ref = n.get("referencedDecl", {})
            if ref.get("kind") == "VarDecl" and ref.get("id") not in local_ids:
                name = ref.get("name", "?")
                if name in consts:
                    info.constants.append(name)
                else:
                    info.blockers.append(Blocker("global-state", f"reads or writes `{name}`"))
        elif kind == "CallExpr":
            callee = _callee_name(n)
            if callee is None:
                info.blockers.append(Blocker("indirect-call", "call through a pointer"))
            elif callee in defined:
                info.calls.append(callee)
            else:
                info.blockers.append(Blocker("external-call", f"calls `{callee}`"))
        elif kind in ("GotoStmt", "LabelStmt", "IndirectGotoStmt"):
            info.blockers.append(Blocker("goto", "goto and labels have no Blood equivalent"))
        elif kind in ("GCCAsmStmt", "MSAsmStmt", "AsmStmt"):
            info.blockers.append(Blocker("inline-asm", "inline assembly"))
        elif kind in ("VAArgExpr", "StmtExpr"):
            info.blockers.append(Blocker("unsupported-construct", kind))
        elif kind in ("BinaryOperator", "CompoundAssignOperator", "UnaryOperator"):
            op = n.get("opcode", "")
            t = _types(n)
            if kind != "UnaryOperator" and op in ("&&", "||"):
                info.complexity += 1
            if t.kind == "int" and not t.signed and (op in _UNSIGNED_ARITH_OPS or op == "-"):
                info.unsigned_arith = True
            if op in ("++", "--") or (kind == "UnaryOperator" and op in ("&", "*")):
                info.features.add("mutation" if op in ("++", "--") else "pointer-op")
        if kind in _BRANCH_KINDS:
            info.complexity += 1
        if kind in _FEATURE_KINDS:
            info.features.add(_FEATURE_KINDS[kind])
        for child in n.get("inner", []):
            walk(child)

    walk(body)
    return info


def _callee_name(call: dict[str, Any]) -> str | None:
    kids = call.get("inner", [])
    if not kids:
        return None
    node = kids[0]
    while node.get("kind") in ("ImplicitCastExpr", "ParenExpr"):
        node = node["inner"][0]
    if node.get("kind") == "DeclRefExpr":
        ref = node.get("referencedDecl", {})
        if ref.get("kind") == "FunctionDecl":
            return ref.get("name")
    return None


def _propagate(funcs: list[CFunction]) -> list[CFunction]:
    """A function that calls a blocked function in the same unit is blocked too."""
    by_name = {f.name: f for f in funcs}
    changed = True
    while changed:
        changed = False
        for name, f in list(by_name.items()):
            extra = [
                Blocker("calls-blocked", f"calls `{c}`")
                for c in f.calls
                if c in by_name and not by_name[c].portable and c != name
            ]
            extra = [b for b in extra if b not in f.blockers]
            if extra:
                by_name[name] = dc.replace(f, blockers=f.blockers + tuple(extra))
                changed = True
    return [by_name[f.name] for f in funcs]


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def is_identifier(text: str) -> bool:
    return bool(_IDENT.fullmatch(text))
