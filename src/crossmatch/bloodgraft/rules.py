"""Rule-based drafting: translate C function bodies into Blood without a model.

The rules are allowed to be liberal because they are not trusted: the Blood compiler, the
layout check and the differential check judge every draft, and a draft that fails any of
them is demoted to a stub. What the rules cannot express raises `Unsupported` and is left
for a model.

Two translators:

* the **expression** translator handles bodies made of `if`/`return` only, and produces
  a single Blood expression (the original scalar rules);
* the **statement** translator handles locals, assignments, compound assignments, `++`/`--`,
  `if`, `while`, `do`, `for`, `break`, `continue`, early `return`, slices, struct fields,
  the Globals state, constant tables, calls to other ports, and stdio
  (`printf`-family with literal formats, `puts`, `putchar`, `getchar`, ...).

clang turns every implicit conversion into an explicit cast node, so C's integer promotions
and usual arithmetic conversions come straight out of the AST.
"""

from __future__ import annotations

import dataclasses as dc
import re
from collections.abc import Mapping
from typing import Any

from ..bloodtyping.scan import STDERR_NAMES, STDIN_NAMES, STDOUT_NAMES, c_string_bytes, node_ctype
from ..model import CFunction, CType, blood_ident


class Unsupported(Exception):
    """The construct has no rule; the function stays a stub for the model."""


@dc.dataclass(frozen=True)
class Draft:
    body: str | None
    reason: str = ""
    rule: str = ""

    @property
    def ok(self) -> bool:
        return self.body is not None


from ..bloodtyping.scan import KNOWN_LIBC as _LIBC_NAMES  # noqa: E402

_ARITH = {"+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"}
_COMPARE = {"==", "!=", "<", "<=", ">", ">="}
_PURE_CASTS = {"LValueToRValue", "NoOp", "FunctionToPointerDecay", "ArrayToPointerDecay"}
_COMPOUND = {"+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%", "&=": "&", "|=": "|",
             "^=": "^", "<<=": "<<", ">>=": ">>"}


def draft_function(fn: CFunction, callees: Mapping[str, CFunction] | None = None,
                   structs: tuple[Any, ...] = ()) -> Draft:
    """Translate `fn` by rule. `structs` are the file's structs (`ScanReport.structs`),
    for locals whose type appears in no signature."""
    if not fn.portable:
        return Draft(None, "blocked: " + ", ".join(b.code for b in fn.blockers))
    if fn.ast is None:
        return Draft(None, "no AST available")
    if fn.scalar_only:
        try:
            return Draft(_Translator(fn).function_body(), rule="expression")
        except Unsupported:
            pass  # the statement rules may still translate it
    try:
        return Draft(_Statements(fn, dict(callees or {}), tuple(structs)).function_body(),
                     rule="statements")
    except Unsupported as exc:
        return Draft(None, f"unsupported: {exc}")


# An expression result: Blood text and its kind ("bool" or a Blood scalar type such as "i32").
_E = tuple[str, str]


def _strip(n: dict[str, Any]) -> dict[str, Any]:
    while n.get("kind") in ("ImplicitCastExpr", "ParenExpr") and n.get("inner") and n.get(
            "castKind", "NoOp") in _PURE_CASTS | {None}:
        n = n["inner"][0]
    return n


class _Translator:
    """Expression bodies over scalar parameters (if/return only)."""

    def __init__(self, fn: CFunction) -> None:
        self.fn = fn
        self.params = {p.name for p in fn.params}
        self.constants = {name: (t, v) for name, t, v in fn.constants}

    # -- statements ----------------------------------------------------------------------
    def function_body(self) -> str:
        stmts = self.fn.ast["inner"] if self.fn.ast else []
        return self.stmts(stmts)

    def stmts(self, stmts: list[dict[str, Any]]) -> str:
        if not stmts:
            raise Unsupported("empty body")
        head, rest = stmts[0], stmts[1:]
        kind = head.get("kind")
        if kind == "ReturnStmt":
            if rest:
                raise Unsupported("statements after return")
            return self.returned(head)
        if kind == "IfStmt":
            return self.if_stmt(head, rest)
        if kind == "CompoundStmt" and not rest:
            return self.stmts(head.get("inner", []))
        raise Unsupported(f"statement {kind}")

    def returned(self, ret: dict[str, Any]) -> str:
        if not ret.get("inner"):
            raise Unsupported("return without a value")
        text, kind = self.expr(ret["inner"][0])
        return self.as_value(text, kind, node_ctype(ret["inner"][0]), self.fn.ret)

    def if_stmt(self, node: dict[str, Any], rest: list[dict[str, Any]]) -> str:
        parts = node.get("inner", [])
        if len(parts) < 2:
            raise Unsupported("malformed if")
        cond = self.as_bool(*self.expr(parts[0]), node_ctype(parts[0]))
        then = self.branch(parts[1])
        if len(parts) == 3:
            if rest:
                raise Unsupported("statements after if/else")
            other = self.branch(parts[2])
        else:
            if not rest:
                raise Unsupported("if without else must be followed by a return")
            other = self.stmts(rest)
        return f"if {cond} {{ {then} }} else {{ {other} }}"

    def branch(self, node: dict[str, Any]) -> str:
        if node.get("kind") == "CompoundStmt":
            return self.stmts(node.get("inner", []))
        return self.stmts([node])

    # -- expressions ---------------------------------------------------------------------
    def expr(self, n: dict[str, Any]) -> _E:
        kind = n.get("kind")
        if kind == "ParenExpr":
            return self.expr(n["inner"][0])
        if kind in ("ImplicitCastExpr", "CStyleCastExpr"):
            return self.cast(n)
        if kind in ("IntegerLiteral", "CharacterLiteral"):
            t = self.scalar(node_ctype(n))
            return f"{n['value']}{t}", t
        if kind == "FloatingLiteral":
            t = self.scalar(node_ctype(n))
            v = str(n["value"])
            if not any(c in v for c in ".eEn"):
                v += ".0"
            return f"{v}{t}", t
        if kind == "DeclRefExpr":
            return self.decl_ref(n)
        if kind == "BinaryOperator":
            return self.binary(n)
        if kind == "UnaryOperator":
            return self.unary(n)
        if kind == "ConditionalOperator":
            return self.ternary(n)
        if kind == "CallExpr":
            return self.call(n)
        raise Unsupported(f"expression {kind}")

    def decl_ref(self, n: dict[str, Any]) -> _E:
        ref = n.get("referencedDecl", {})
        if ref.get("kind") == "ParmVarDecl" and ref["name"] in self.params:
            return blood_ident(ref["name"]), self.scalar(node_ctype(n))
        if ref.get("kind") in ("VarDecl", "EnumConstantDecl") and (
                ref.get("name") in self.constants):
            t, v = self.constants[ref["name"]]
            return f"{v}{t}", t
        raise Unsupported(f"reference to {ref.get('kind')} `{ref.get('name')}`")

    def scalar(self, t: CType) -> str:
        if t.blood is None:
            raise Unsupported(f"type `{t.text}`")
        return t.blood

    def as_value(self, text: str, kind: str, c: CType, want: CType | None = None) -> str:
        """Use an expression where a value of C type `c` (or `want`) is needed."""
        if kind == "bool" and c.kind != "bool":
            t = self.scalar(c)
            text = f"if {text} {{ 1{t} }} else {{ 0{t} }}"
            kind = t
        if want is not None and want.blood != kind:
            raise Unsupported(f"type mismatch: have {kind}, need {want.blood}")
        return text

    def as_bool(self, text: str, kind: str, c: CType) -> str:
        if kind == "bool":
            return text
        t = self.scalar(c)
        zero = f"0.0{t}" if t.startswith("f") else f"0{t}"
        return f"({text} != {zero})"

    def cast(self, n: dict[str, Any]) -> _E:
        ck = n.get("castKind")
        inner = n["inner"][0]
        itext, ikind = self.expr(inner)
        ictype = node_ctype(inner)
        target = node_ctype(n)
        if ck in _PURE_CASTS:
            return itext, ikind
        if ck in ("IntegralToBoolean", "FloatingToBoolean"):
            return self.as_bool(itext, ikind, ictype), "bool"
        if ck in ("IntegralCast", "IntegralToFloating", "FloatingToIntegral", "FloatingCast"):
            t = self.scalar(target)
            if target.kind == "bool":
                return self.as_bool(itext, ikind, ictype), "bool"
            lit = self._literal(inner)
            if ck == "IntegralCast" and lit is not None and self._fits(lit, target):
                return f"{lit}{t}", t
            if ikind == "bool":  # a C `_Bool` to an integer: Blood has no bool.to_i32()
                one, zero = (f"1.0{t}", f"0.0{t}") if t.startswith("f") else (f"1{t}", f"0{t}")
                return f"(if {itext} {{ {one} }} else {{ {zero} }})", t
            value = self.as_value(itext, ikind, ictype)
            src = ikind if ikind != "bool" else self.scalar(ictype)
            if src == t:
                return value, t
            return f"({value}).to_{t}()", t
        raise Unsupported(f"cast {ck}")

    @staticmethod
    def _literal(n: dict[str, Any]) -> int | None:
        while n.get("kind") == "ParenExpr":
            n = n["inner"][0]
        if n.get("kind") in ("IntegerLiteral", "CharacterLiteral"):
            return int(n["value"])
        return None

    @staticmethod
    def _fits(v: int, t: CType) -> bool:
        if t.kind != "int":
            return False
        lo, hi = (-(2 ** (t.bits - 1)), 2 ** (t.bits - 1) - 1) if t.signed else (0, 2**t.bits - 1)
        return lo <= v <= hi

    def binary(self, n: dict[str, Any]) -> _E:
        op = n["opcode"]
        lhs, rhs = n["inner"]
        if op in ("=", ",") or op in _COMPOUND:
            raise Unsupported(f"`{op}` inside an expression")
        lt, lk = self.expr(lhs)
        rt, rk = self.expr(rhs)
        lc, rc = node_ctype(lhs), node_ctype(rhs)
        if op in ("&&", "||"):
            return f"({self.as_bool(lt, lk, lc)} {op} {self.as_bool(rt, rk, rc)})", "bool"
        if op in _ARITH or op in _COMPARE:
            a, b = self.as_value(lt, lk, lc), self.as_value(rt, rk, rc)
            ta = lk if lk != "bool" else self.scalar(lc)
            tb = rk if rk != "bool" else self.scalar(rc)
            if ta != tb:
                raise Unsupported(f"operands of `{op}` differ: {ta} vs {tb}")
            if op in _COMPARE:
                return f"({a} {op} {b})", "bool"
            if op in ("%", "&", "|", "^", "<<", ">>") and ta.startswith("f"):
                raise Unsupported(f"`{op}` on floats")
            return f"({a} {op} {b})", ta
        raise Unsupported(f"operator `{op}`")

    def unary(self, n: dict[str, Any]) -> _E:
        op = n["opcode"]
        if op in ("++", "--"):
            raise Unsupported(f"`{op}` inside an expression")
        inner = n["inner"][0]
        text, kind = self.expr(inner)
        c = node_ctype(inner)
        if op == "!":
            return f"(!{self.as_bool(text, kind, c)})", "bool"
        value = self.as_value(text, kind, c)
        t = kind if kind != "bool" else self.scalar(c)
        if op == "-":
            return f"(-{value})", t
        if op == "+":
            return value, t
        if op == "~" and t.startswith(("i", "u")):
            return f"(~{value})", t
        raise Unsupported(f"unary `{op}`")

    def ternary(self, n: dict[str, Any]) -> _E:
        cond, a, b = n["inner"]
        t = self.scalar(node_ctype(n))
        ct, ck = self.expr(cond)
        at, ak = self.expr(a)
        bt, bk = self.expr(b)
        av = self.as_value(at, ak, node_ctype(a))
        bv = self.as_value(bt, bk, node_ctype(b))
        for want, got in ((t, ak if ak != "bool" else self.scalar(node_ctype(a))),
                          (t, bk if bk != "bool" else self.scalar(node_ctype(b)))):
            if want != got:
                raise Unsupported(f"branches of `?:` differ: {got} vs {want}")
        return f"(if {self.as_bool(ct, ck, node_ctype(cond))} {{ {av} }} else {{ {bv} }})", t

    def call(self, n: dict[str, Any]) -> _E:
        callee = n["inner"][0]
        while callee.get("kind") in ("ImplicitCastExpr", "ParenExpr"):
            callee = callee["inner"][0]
        ref = callee.get("referencedDecl", {})
        if callee.get("kind") != "DeclRefExpr" or ref.get("kind") != "FunctionDecl":
            raise Unsupported("indirect call")
        if ref.get("name") in _LIBC_NAMES:
            raise Unsupported(f"libc call `{ref['name']}` (the statement rules translate it)")
        args = []
        for a in n["inner"][1:]:
            at, ak = self.expr(a)
            args.append(self.as_value(at, ak, node_ctype(a)))
        t = self.scalar(node_ctype(n))
        return f"{blood_ident(ref['name'])}({', '.join(args)})", t


# -- the statement translator ------------------------------------------------------------------


class _Statements(_Translator):
    """Statements, memory, globals and I/O (ADR 0005)."""

    def __init__(self, fn: CFunction, callees: dict[str, CFunction],
                 file_structs: tuple[Any, ...] = ()) -> None:
        super().__init__(fn)
        self.callees = callees
        self.file_structs = file_structs
        self.shapes = {p.name: p.shape for p in fn.params}
        self.globals = {f.name for f in fn.globals_t.fields} if fn.globals_t else set()
        self.tables = set(fn.tables)
        self.locals: dict[str, str] = {}  # C local or copied parameter -> Blood name
        self.local_arrays: dict[str, Any] = {}  # C local arrays (ArrayT), for memset/memcpy
        self.local_structs: dict[str, Any] = {}
        self._hoisted: set[int] = set()  # ++/-- nodes moved before or after their statement
        # Statements a boxed argument needs before and after its statement (see `_box`).
        self._side_pre: list[str] = []
        self._side_post: list[str] = []
        self._boxed: set[str] = set()
        self.loop_depth = 0
        self.in_for_with_inc = 0
        self.taken: set[str] = {blood_ident(p.name) for p in fn.params} | {"g"}

    # -- names -----------------------------------------------------------------------------
    def _fresh(self, base: str) -> str:
        name = blood_ident(base)
        if name not in self.taken:
            self.taken.add(name)
            return name
        k = 2
        while f"{name}_{k}" in self.taken:
            k += 1
        self.taken.add(f"{name}_{k}")
        return f"{name}_{k}"

    # -- body ------------------------------------------------------------------------------
    def function_body(self) -> str:
        assigned = self._assigned_params(self.fn.ast)
        lines: list[str] = []
        for p in self.fn.params:
            s = p.shape
            by_value = s is None or s.kind == "scalar" or (s.kind == "struct" and
                                                           s.mode == "value")
            if p.name in assigned and by_value:
                local = self._fresh(p.name + "_v")
                self.locals[p.name] = local
                lines.append(f"let {local} = {blood_ident(p.name)}")
        stmts = self.fn.ast.get("inner", [])
        lines += self.block(stmts, tail=not self.fn.is_void)
        return "\n".join(lines)

    def _assigned_params(self, node: dict[str, Any]) -> set[str]:
        out: set[str] = set()

        def target(n: dict[str, Any]) -> None:
            n = _strip(n)
            if n.get("kind") == "DeclRefExpr":
                ref = n.get("referencedDecl", {})
                if ref.get("kind") == "ParmVarDecl":
                    out.add(ref["name"])
            elif n.get("kind") == "MemberExpr" and not n.get("isArrow"):
                target(n["inner"][0])
            elif n.get("kind") == "ArraySubscriptExpr":
                pass

        def walk(n: dict[str, Any]) -> None:
            k = n.get("kind")
            op = n.get("opcode")
            assigns = k in ("BinaryOperator", "CompoundAssignOperator") and (
                op == "=" or op in _COMPOUND)
            steps = k == "UnaryOperator" and op in ("++", "--")
            if assigns or steps:
                target(n["inner"][0])
            for c in n.get("inner", []):
                if isinstance(c, dict):
                    walk(c)

        walk(node)
        return out

    def block(self, stmts: list[dict[str, Any]], tail: bool = False) -> list[str]:
        lines: list[str] = []
        live = [s for s in stmts if s and s.get("kind") != "NullStmt"]
        for i, s in enumerate(live):
            last = i == len(live) - 1
            if last and tail and s.get("kind") == "ReturnStmt":
                lines.append(self.return_value(s))
            else:
                lines += self.stmt(s)
        if tail and (not live or live[-1].get("kind") != "ReturnStmt"):
            from .port import zero_literal

            lines += ["assert false", zero_literal(self.fn)]
        return lines

    def body_of(self, node: dict[str, Any]) -> list[str]:
        if node.get("kind") == "CompoundStmt":
            return self.block(node.get("inner", []))
        return self.stmt(node)

    @staticmethod
    def _indent(lines: list[str]) -> list[str]:
        return ["    " + ln for ln in lines]

    def stmt(self, n: dict[str, Any]) -> list[str]:
        kind = n.get("kind")
        if kind == "CompoundStmt":
            return ["{", *self._indent(self.block(n.get("inner", []))), "}"]
        if kind == "DeclStmt":
            pre, post = self._hoist(n)
            decls = self._with_side_effects(
                lambda: [ln for d in n.get("inner", []) for ln in self.decl(d)], True)
            return pre + decls + post
        if kind == "ReturnStmt":
            if not n.get("inner"):
                return ["return"]
            return [f"return {self.return_value(n)}"]
        if kind == "IfStmt":
            return self.if_statement(n)
        if kind == "WhileStmt":
            cond, body = self._cond_body(n)
            return self.loop(f"while {cond} {{", body)
        if kind == "DoStmt":
            body_node, cond_node = n["inner"][0], n["inner"][1]
            if self._has(body_node, "ContinueStmt"):
                raise Unsupported("`continue` inside do-while")
            cond = self.condition(cond_node)
            self.loop_depth += 1
            try:
                body = self.body_of(body_node)
            finally:
                self.loop_depth -= 1
            return ["while true {", *self._indent(body),
                    f"    if !{cond} {{ break }}", "}"]
        if kind == "ForStmt":
            return self.for_statement(n)
        if kind == "BreakStmt":
            return ["break"]
        if kind == "ContinueStmt":
            if self.in_for_with_inc:
                raise Unsupported("`continue` in a for loop with an increment")
            return ["continue"]
        if kind == "NullStmt":
            return []
        if kind in ("SwitchStmt", "GotoStmt", "LabelStmt"):
            raise Unsupported(f"statement {kind}")
        pre, post = self._hoist(n)
        return pre + self._with_side_effects(lambda: self.expr_statement(n), True) + post

    def _has(self, n: dict[str, Any], kind: str) -> bool:
        if n.get("kind") == kind:
            return True
        if n.get("kind") in ("WhileStmt", "ForStmt", "DoStmt") and kind == "ContinueStmt":
            return False  # a nested loop's continue belongs to it
        return any(isinstance(c, dict) and self._has(c, kind) for c in n.get("inner", []))

    def _cond_body(self, n: dict[str, Any]) -> tuple[str, list[str]]:
        parts = n["inner"]
        cond = self.condition(parts[-2])
        self.loop_depth += 1
        try:
            body = self.body_of(parts[-1])
        finally:
            self.loop_depth -= 1
        return cond, body

    def loop(self, head: str, body: list[str]) -> list[str]:
        return [head, *self._indent(body), "}"]

    def for_statement(self, n: dict[str, Any]) -> list[str]:
        # clang: init, condition variable, condition, increment, body (missing parts are {})
        init, _cv, cond_n, inc, body_n = (n["inner"] + [{}] * 5)[:5]
        lines: list[str] = []
        if init:
            lines += self.stmt(init)
        cond = self.condition(cond_n) if cond_n else "true"
        if inc and self._has(body_n, "ContinueStmt"):
            raise Unsupported("`continue` in a for loop with an increment")
        self.loop_depth += 1
        if inc:
            self.in_for_with_inc += 1
        try:
            body = self.body_of(body_n)
        finally:
            self.loop_depth -= 1
            if inc:
                self.in_for_with_inc -= 1
        if inc:
            body += self.expr_statement(inc)
        lines += [f"while {cond} {{", *self._indent(body), "}"]
        return ["{", *self._indent(lines), "}"] if init else lines

    def if_statement(self, n: dict[str, Any]) -> list[str]:
        parts = n["inner"]
        cond = self.condition(parts[0])
        then = self.body_of(parts[1])
        out = [f"if {cond} {{", *self._indent(then)]
        if len(parts) == 3:
            other = self.body_of(parts[2])
            out += ["} else {", *self._indent(other)]
        out.append("}")
        return out

    def _no_side_effects(self, f: Any) -> Any:
        """Translate an expression that has nowhere to put statements (a condition, a
        return value). A boxed argument there is refused, never dropped."""
        before = (len(self._side_pre), len(self._side_post))
        out = f()
        if (len(self._side_pre), len(self._side_post)) != before:
            raise Unsupported("a call that needs a temporary, inside a condition or return")
        return out

    def condition(self, n: dict[str, Any]) -> str:
        text, kind = self._no_side_effects(lambda: self.expr(n))
        return self.as_bool(text, kind, node_ctype(n))

    def return_value(self, n: dict[str, Any]) -> str:
        from ..vtypes import StructT

        e = n["inner"][0]
        if isinstance(self.fn.ret_vt, StructT):
            return self._no_side_effects(lambda: self.struct_value(e))
        text, kind = self._no_side_effects(lambda: self.expr(e))
        return self.as_value(text, kind, node_ctype(e), self.fn.ret_vt)

    # -- declarations -----------------------------------------------------------------------
    def decl(self, d: dict[str, Any]) -> list[str]:
        from ..vtypes import ArrayT, StructT, blood_type
        from ..vtypes import CType as _C
        from .port import zero_value

        if d.get("kind") != "VarDecl":
            raise Unsupported(f"declaration {d.get('kind')}")
        qual = d.get("type", {}).get("qualType", "")
        if "*" in qual:
            raise Unsupported(f"local pointer `{d.get('name')}`")
        vt = self._local_type(qual, d.get("type"))
        name = self._fresh(d["name"])
        self.locals[d["name"]] = name
        if isinstance(vt, ArrayT):
            self.local_arrays[d["name"]] = vt
        elif isinstance(vt, StructT):
            self.local_structs[d["name"]] = vt
        init = d["inner"][0] if d.get("inner") else None
        bt = blood_type(vt)
        if init is None:
            return [f"let {name}: {bt} = {zero_value(vt)}"]
        if isinstance(vt, StructT):
            return [f"let {name}: {bt} = {self.struct_value(init)}"]
        if isinstance(vt, ArrayT):
            return [f"let {name}: {bt} = {self.array_value(vt, init)}"]
        assert isinstance(vt, _C)
        text, kind = self.expr(init)
        return [f"let {name}: {bt} = {self.as_value(text, kind, node_ctype(init), vt)}"]

    def _local_type(self, qual: str, tdict: dict[str, Any] | None = None) -> Any:
        from ..vtypes import ArrayT, StructT

        bare = " ".join(re.sub(r"\b(const|volatile)\b", " ", qual).split())
        desugared = (tdict or {}).get("desugaredQualType")
        m = re.match(r"^(.*?)\s*\[(\d+)\]$", bare)
        if m:
            # The scanner writes an enum element's integer type into `desugaredQualType`.
            dm = re.match(r"^(.*?)\s*\[(\d+)\]$", desugared or "")
            elem_t = {"qualType": m.group(1), **({"desugaredQualType": dm.group(1)} if dm else {})}
            elem = self._local_type(m.group(1), elem_t)
            return ArrayT(elem, int(m.group(2)))
        for st in self._known_structs():
            names = (st.c_spelling, st.c_spelling.replace("struct ", ""))
            if bare in names or (desugared and " ".join(desugared.split()) in names):
                return st
        t = node_ctype({"type": tdict or {"qualType": qual}})
        if t.blood is None:
            raise Unsupported(f"local of type `{qual}`")
        return t if not isinstance(t, StructT) else t

    def _known_structs(self) -> list[Any]:
        from ..vtypes import ArrayT, StructT

        found: dict[str, StructT] = {}

        def visit(t: Any) -> None:
            if isinstance(t, StructT) and t.name not in found:
                found[t.name] = t
                for f in t.fields:
                    visit(f.type)
            elif isinstance(t, ArrayT):
                visit(t.elem)

        for p in self.fn.params:
            if p.shape is not None:
                visit(p.shape.vt)
        visit(self.fn.ret_vt)
        if self.fn.globals_t:
            visit(self.fn.globals_t)
        for st in self.file_structs:  # structs only locals use
            visit(st)
        return list(found.values())

    def struct_value(self, e: dict[str, Any]) -> str:
        """A struct-typed expression: a variable, a field, a call or an init list."""
        e = _strip(e)
        kind = e.get("kind")
        if kind == "InitListExpr":
            st = self._struct_of(e)
            items = e.get("inner", [])
            fields = []
            from ..vtypes import ArrayT, StructT
            from .port import zero_value

            for i, f in enumerate(st.fields):
                if i >= len(items):
                    fields.append(f"{f.blood_name}: {zero_value(f.type)}")
                elif isinstance(f.type, StructT):
                    fields.append(f"{f.blood_name}: {self.struct_value(items[i])}")
                elif isinstance(f.type, ArrayT):
                    fields.append(f"{f.blood_name}: {self.array_value(f.type, items[i])}")
                else:
                    text, k = self.expr(items[i])
                    fields.append(f"{f.blood_name}: "
                                  f"{self.as_value(text, k, node_ctype(items[i]), f.type)}")
            return f"{st.name} {{ {', '.join(fields)} }}"
        if kind == "CallExpr":
            return self.call(e)[0]
        return self.place(e)

    def array_value(self, vt: Any, e: dict[str, Any]) -> str:
        from .port import zero_value

        e = _strip(e)
        if e.get("kind") != "InitListExpr":
            raise Unsupported("array initializer that is not a list")
        items = e.get("inner", [])
        vals = []
        for i in range(vt.n):
            if i < len(items):
                text, k = self.expr(items[i])
                vals.append(self.as_value(text, k, node_ctype(items[i]), vt.elem))
            else:
                vals.append(zero_value(vt.elem))
        return "[" + ", ".join(vals) + "]"

    def _struct_of(self, e: dict[str, Any]) -> Any:
        qual = e.get("type", {}).get("qualType", "")
        st = self._local_type(qual)
        from ..vtypes import StructT

        if not isinstance(st, StructT):
            raise Unsupported(f"struct literal of type `{qual}`")
        return st

    # -- places (lvalues and memory reads) ---------------------------------------------------
    def place(self, e: dict[str, Any]) -> str:
        """Blood text of a C lvalue: a local, a parameter, a global, an element or a field."""
        e = _strip(e)
        kind = e.get("kind")
        if kind == "DeclRefExpr":
            ref = e.get("referencedDecl", {})
            name = ref.get("name", "")
            if name in self.locals:
                return self.locals[name]
            if ref.get("kind") == "ParmVarDecl":
                return blood_ident(name)
            if name in self.globals:
                return f"g.{blood_ident(name)}"
            if name in self.tables:
                return name
            raise Unsupported(f"reference to `{name}`")
        if kind == "ArraySubscriptExpr":
            base, index = e["inner"]
            lit = self._literal(_strip(index))
            if lit is not None and lit >= 0:
                return f"{self.place(base)}[{lit}u64]"
            text, k = self.expr(index)
            idx = self.as_value(text, k, node_ctype(index))
            ik = k if k != "bool" else self.scalar(node_ctype(index))
            if ik != "u64":
                idx = f"({idx}).to_u64()"
            return f"{self.place(base)}[{idx}]"
        if kind == "MemberExpr":
            base = e["inner"][0]
            return f"{self.place(base)}.{blood_ident(e['name'])}"
        if kind == "UnaryOperator" and e.get("opcode") == "*":
            inner = _strip(e["inner"][0])
            pname = self._param_name(inner)
            s = self.shapes.get(pname) if pname else None
            if s is not None and s.kind == "struct":
                return blood_ident(pname)
            if s is not None and s.kind in ("buffer", "cstring"):
                return f"{blood_ident(pname)}[0u64]"
            raise Unsupported("dereference of something that is not a parameter")
        raise Unsupported(f"place {kind}")

    @staticmethod
    def _param_name(n: dict[str, Any]) -> str | None:
        if n.get("kind") == "DeclRefExpr":
            ref = n.get("referencedDecl", {})
            if ref.get("kind") == "ParmVarDecl":
                return ref.get("name")
        return None

    def decl_ref(self, n: dict[str, Any]) -> _E:
        ref = n.get("referencedDecl", {})
        name = ref.get("name", "")
        if ref.get("kind") in ("VarDecl", "EnumConstantDecl") and name in self.constants:
            t, v = self.constants[name]
            return f"{v}{t}", t
        t = node_ctype(n)
        if t.blood is None:
            raise Unsupported(f"`{name}` is not a scalar here")
        return self.place(n), t.blood

    # -- NULL: pointer parameters are never NULL in a port ----------------------------------
    # The oracle never passes NULL and the transplant proxy sends NULL calls to the C
    # original, so inside the port a pointer parameter is always non-NULL.
    def _pointer_param(self, n: dict[str, Any]) -> str | None:
        inner = _strip(n)
        while inner.get("kind") in ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr") and (
                inner.get("inner")):
            inner = inner["inner"][0]
        name = self._param_name(inner)
        s = self.shapes.get(name) if name else None
        return name if s is not None and s.is_pointer else None

    @staticmethod
    def _is_null(n: dict[str, Any]) -> bool:
        while n.get("kind") in ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr") and (
                n.get("inner")):
            if n.get("castKind") == "NullToPointer":
                return True
            n = n["inner"][0]
        return n.get("kind") == "IntegerLiteral" and int(n.get("value", 1)) == 0 or (
            n.get("kind") == "GNUNullExpr")

    def binary(self, n: dict[str, Any]) -> _E:
        op = n.get("opcode")
        lhs, rhs = n["inner"]
        if op in ("==", "!="):
            for a, b in ((lhs, rhs), (rhs, lhs)):
                if self._pointer_param(a) and self._is_null(b):
                    return ("false" if op == "==" else "true"), "bool"
        if op in ("<<", ">>"):
            lt, lk = self.expr(lhs)
            rt, rk = self.expr(rhs)
            a = self.as_value(lt, lk, node_ctype(lhs))
            b = self.as_value(rt, rk, node_ctype(rhs))
            ta = lk if lk != "bool" else self.scalar(node_ctype(lhs))
            tb = rk if rk != "bool" else self.scalar(node_ctype(rhs))
            if ta.startswith("f"):
                raise Unsupported(f"`{op}` on floats")
            if tb != ta:  # C's shift count may have any integer type; Blood's matches
                b = f"({b}).to_{ta}()"
            return f"({a} {op} {b})", ta
        return super().binary(n)

    def unary(self, n: dict[str, Any]) -> _E:
        if id(n) in self._hoisted:  # its ++/-- runs before or after the statement
            target = n["inner"][0]
            return self.place(target), self.scalar(node_ctype(target))
        if n.get("opcode") == "!" and self._pointer_param(n["inner"][0]):
            return "false", "bool"
        return super().unary(n)

    def _box(self, target: dict[str, Any], shape: Any) -> str:
        """`f(&x)` where `f` takes one element: pass a one-element array holding `x`, and,
        when `f` writes it, copy the element back after the statement."""
        place = self.place(target)
        if place in self._boxed:
            raise Unsupported(f"`&{place}` passed twice in one statement (aliasing)")
        self._boxed.add(place)
        t = self.scalar(node_ctype(target))
        box = self._fresh("cm_box")
        self._side_pre.append(f"let {box}: [{t}; 1] = [{place}]")
        if shape.mutable:
            self._side_post.append(f"{place} = {box}[0u64]")
            return f"mut {box}"
        return box

    def _with_side_effects(self, lines_of: Any, allowed: bool) -> list[str]:
        """Run a translation that may add statements before or after (boxed arguments)."""
        saved = (self._side_pre, self._side_post, self._boxed)
        self._side_pre, self._side_post, self._boxed = [], [], set()
        try:
            lines = lines_of()
            if (self._side_pre or self._side_post) and not allowed:
                raise Unsupported("a call that needs a temporary, inside a condition or return")
            return self._side_pre + lines + self._side_post
        finally:
            self._side_pre, self._side_post, self._boxed = saved

    def _hoist(self, n: dict[str, Any]) -> tuple[list[str], list[str]]:
        """`out[o++] = v` is `out[o] = v` then `o = o + 1`, when `o` appears only once in
        the statement: C sequences the increment before the next statement, and with one
        reference no other part of the statement can see the difference."""
        found: list[dict[str, Any]] = []

        def walk(x: dict[str, Any]) -> None:
            if x is not n and x.get("kind") == "UnaryOperator" and x.get("opcode") in (
                    "++", "--"):
                found.append(x)
            for c in x.get("inner", []):
                if isinstance(c, dict):
                    walk(c)

        walk(n)
        if not found:
            return [], []
        refs: dict[str, int] = {}

        def count(x: dict[str, Any]) -> None:
            if x.get("kind") == "DeclRefExpr":
                rid = x.get("referencedDecl", {}).get("id", "")
                refs[rid] = refs.get(rid, 0) + 1
            for c in x.get("inner", []):
                if isinstance(c, dict):
                    count(c)

        count(n)
        pre: list[str] = []
        post: list[str] = []
        for node in found:
            target = _strip(node["inner"][0])
            if target.get("kind") != "DeclRefExpr":
                raise Unsupported(f"`{node['opcode']}` on something that is not a variable")
            rid = target.get("referencedDecl", {}).get("id", "")
            if refs.get(rid, 0) != 1:
                raise Unsupported(f"`{node['opcode']}` on a variable the statement uses again")
            line = self.increment(node["inner"][0], "+" if node["opcode"] == "++" else "-")
            (post if node.get("isPostfix") else pre).append(line)
            self._hoisted.add(id(node))
        return pre, post

    def expr(self, n: dict[str, Any]) -> _E:
        kind = n.get("kind")
        if kind == "ImplicitCastExpr" and n.get("castKind") == "PointerToBoolean" and (
                self._pointer_param(n["inner"][0])):
            return "true", "bool"
        if kind in ("ArraySubscriptExpr", "MemberExpr"):
            t = node_ctype(n)
            if t.blood is None:
                raise Unsupported(f"{kind} of non-scalar type")
            return self.place(n), t.blood
        if kind == "UnaryOperator" and n.get("opcode") == "*":
            t = node_ctype(n)
            if t.blood is None:
                raise Unsupported("dereference of a non-scalar")
            return self.place(n), t.blood
        if kind == "CallExpr":
            return self.call(n)
        if kind == "UnaryExprOrTypeTraitExpr":
            return f"{_sizeof_node(self, n)}u64", "u64"
        return super().expr(n)

    # -- expression statements ----------------------------------------------------------------
    def expr_statement(self, n: dict[str, Any]) -> list[str]:
        kind = n.get("kind")
        op = n.get("opcode")
        if kind == "BinaryOperator" and op == "=":
            lhs, rhs = n["inner"]
            from ..vtypes import StructT

            target_t = node_ctype(lhs)
            if target_t.blood is None:
                st = self._struct_of(lhs) if "struct" in lhs.get("type", {}).get(
                    "qualType", "") or isinstance(self._local_type(
                        lhs.get("type", {}).get("qualType", "")), StructT) else None
                if st is None:
                    raise Unsupported("assignment of a non-scalar")
                return [f"{self.place(lhs)} = {self.struct_value(rhs)}"]
            text, k = self.expr(rhs)
            return [f"{self.place(lhs)} = {self.as_value(text, k, node_ctype(rhs), target_t)}"]
        if kind == "BinaryOperator" and op == ",":
            return [ln for c in n["inner"] for ln in self.expr_statement(c)]
        if kind == "CompoundAssignOperator":
            return [self.compound(n)]
        if kind == "UnaryOperator" and op in ("++", "--"):
            return [self.increment(n["inner"][0], "+" if op == "++" else "-")]
        if kind == "CallExpr":
            text, _k = self.call(n, statement=True)
            return [text] if _k == "()" else [f"let _ = {text}"]
        if kind in ("ImplicitCastExpr", "CStyleCastExpr") and node_ctype(n).kind == "void":
            return self.expr_statement(n["inner"][0])
        text, _k = self.expr(n)
        return [f"let _ = {text}"]

    def compound(self, n: dict[str, Any]) -> str:
        lhs, rhs = n["inner"]
        op = _COMPOUND[n["opcode"]]
        target = node_ctype(lhs)
        tb = self.scalar(target)
        comp_lhs = node_ctype({"type": n.get("computeLHSType") or {"qualType": target.text}})
        comp_res = node_ctype({"type": n.get("computeResultType") or {"qualType": target.text}})
        cl = self.scalar(comp_lhs)
        cr = self.scalar(comp_res)
        place = self.place(lhs)
        cur = place if cl == tb else f"({place}).to_{cl}()"
        text, k = self.expr(rhs)
        rv = self.as_value(text, k, node_ctype(rhs))
        rk = k if k != "bool" else self.scalar(node_ctype(rhs))
        if rk != cr and op not in ("<<", ">>"):
            rv = f"({rv}).to_{cr}()"
        if op in ("<<", ">>") and rk != cl:
            rv = f"({rv}).to_{cl}()"
        result = f"({cur} {op} {rv})"
        if cr != tb:
            result = f"({result}).to_{tb}()"
        return f"{place} = {result}"

    def increment(self, target_n: dict[str, Any], op: str) -> str:
        t = node_ctype(target_n)
        tb = self.scalar(t)
        if t.kind == "float":
            one = f"1.0{tb}"
        elif t.kind == "bool":
            raise Unsupported("++ on bool")
        else:
            one = f"1{tb}"
        if "*" in target_n.get("type", {}).get("qualType", ""):
            raise Unsupported("pointer increment")
        place = self.place(target_n)
        if t.kind == "int" and t.bits < 32:
            return f"{place} = (({place}).to_i32() {op} 1i32).to_{tb}()"
        return f"{place} = {place} {op} {one}"

    # -- calls -------------------------------------------------------------------------------
    def call(self, n: dict[str, Any], statement: bool = False) -> _E:
        callee = _strip(n["inner"][0])
        if callee.get("castKind") == "BuiltinFnToFnPtr":  # __builtin_isfinite and friends
            callee = callee["inner"][0]
        ref = callee.get("referencedDecl", {})
        if callee.get("kind") != "DeclRefExpr" or ref.get("kind") != "FunctionDecl":
            raise Unsupported("indirect call")
        name = ref["name"]
        args = n["inner"][1:]
        if name in _IO_RULES:
            return _IO_RULES[name](self, args, statement)
        if name in _LIBC_RULES:
            return _LIBC_RULES[name](self, args, statement)
        if name in _MATH_RULES:
            return self.math_call(name, args)
        target = self.callees.get(name)
        if target is None:
            if name == self.fn.name:
                target = self.fn
            else:
                raise Unsupported(f"call to `{name}`, which is not ported")
        out = ["mut g"] if target.needs_globals else []
        for p, a in zip(target.params, args, strict=True):
            out.append(self.argument(p, a))
        t = target.ret_vt
        kind = "()" if t is None else getattr(t, "blood", None) or "()"
        return f"{blood_ident(name)}({', '.join(out)})", kind

    def argument(self, p: Any, a: dict[str, Any]) -> str:
        s = p.shape
        if s is None or s.kind == "scalar":
            text, k = self.expr(a)
            return self.as_value(text, k, node_ctype(a))
        inner = _strip(a)
        if s.kind in ("buffer", "cstring") and s.fixed != 1:
            # one element is boxed below: two `&parts[k]` of one call would otherwise be
            # two live mutable views of `parts`, which Blood refuses
            view = self.buffer_view(inner, s)
            if view is not None:
                return f"mut {view}" if s.mutable else view
        if inner.get("kind") == "UnaryOperator" and inner.get("opcode") == "&":
            target = inner["inner"][0]
            if s.kind == "buffer" and s.fixed == 1 and node_ctype(target).blood is not None:
                return self._box(target, s)
            place = self.place(target)
            return f"mut {place}" if s.mutable else place
        if s.kind == "struct" and s.mode == "value":
            return self.struct_value(a)
        pname = self._param_name(inner)
        if pname is None and inner.get("kind") == "DeclRefExpr":
            # a local array or a global array, passed where C decays it to a pointer
            place = self.place(inner)
            return f"mut {place}" if s.mutable else place
        if pname is None:
            raise Unsupported("pointer argument that is not a parameter")
        own = self.shapes.get(pname)
        if own is None or own.kind != s.kind and not (
                own.kind in ("buffer", "cstring") and s.kind in ("buffer", "cstring")):
            raise Unsupported(f"argument `{pname}` has a different shape than the callee needs")
        return f"mut {blood_ident(pname)}" if s.mutable else blood_ident(pname)

    def buffer_view(self, n: dict[str, Any], s: Any) -> str | None:
        """A slice for `p + off`, `&p[k]` or an array field, passed where the callee takes a
        buffer; None for the other argument forms."""
        from ..vtypes import blood_type

        n = _implicit(n)
        mem = _offset_view(self, n)
        if mem is None:
            if n.get("kind") != "MemberExpr":
                return None
            mem = _mem_arg(self, n)
        if mem.whole:
            return None
        if blood_type(mem.elem) != blood_type(s.vt):
            raise Unsupported("a pointer into a buffer of another element type")
        return mem.view()


# -- libc memory, strings and math ---------------------------------------------------------------


@dc.dataclass(frozen=True)
class _Mem:
    """What a pointer argument of memset/memcpy/strlen/... refers to."""

    place: str  # Blood text: a slice, an array, or a struct
    elem: Any  # vtypes value type of one element (the struct itself when `whole`)
    count: int | None  # element count when known
    whole: bool = False  # one struct object, not a run of elements
    offset: str | None = None  # Blood `u64`: the first element, for `p + off` and `&p[k]`

    def at(self, i: str) -> str:
        """Element `i` of the view. Blood cannot assign through a subslice, so this indexes
        the base buffer."""
        return f"{self.place}[{self.offset} + {i}]" if self.offset else f"{self.place}[{i}]"

    def view(self) -> str:
        """The view as a slice, for reading and for passing on."""
        return f"{self.place}[({self.offset})..]" if self.offset else self.place


def _bare(n: dict[str, Any]) -> dict[str, Any]:
    """Strip every cast and parenthesis (a `void *` conversion is a BitCast)."""
    while n.get("kind") in ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr") and n.get("inner"):
        n = n["inner"][0]
    return n


def _mem_arg(tr: _Statements, a: dict[str, Any]) -> _Mem:
    from ..vtypes import ArrayT, StructT

    n = _bare(a)
    shifted = _offset_view(tr, n)
    if shifted is not None:
        return shifted
    kind = n.get("kind")
    if kind == "UnaryOperator" and n.get("opcode") == "&":
        inner = _bare(n["inner"][0])
        t = inner.get("type", {})
        try:
            vt = tr._local_type(t.get("qualType", ""), t)
        except Unsupported:
            vt = None
        if isinstance(vt, StructT):
            return _Mem(tr.place(inner), vt, 1, True)
        raise Unsupported("address of an object that is not a struct")
    if kind == "DeclRefExpr":
        ref = n.get("referencedDecl", {})
        name = ref.get("name", "")
        if ref.get("kind") == "ParmVarDecl":
            s = tr.shapes.get(name)
            if s is not None and s.kind in ("buffer", "cstring"):
                return _Mem(blood_ident(name), s.vt, s.fixed)
            if s is not None and s.kind == "struct" and s.mode != "value":
                return _Mem(blood_ident(name), s.vt, 1, True)
        if name in tr.local_arrays:
            arr = tr.local_arrays[name]
            return _Mem(tr.locals[name], arr.elem, arr.n)
        if name in tr.local_structs:
            return _Mem(tr.locals[name], tr.local_structs[name], 1, True)
        if name in tr.globals or name in tr.tables:
            t = n.get("type", {})
            vt = tr._local_type(t.get("qualType", ""), t)
            if isinstance(vt, ArrayT):
                return _Mem(tr.place(n), vt.elem, vt.n)
    if kind == "MemberExpr":
        t = n.get("type", {})
        vt = tr._local_type(t.get("qualType", ""), t)
        if isinstance(vt, ArrayT):
            return _Mem(tr.place(n), vt.elem, vt.n)
    raise Unsupported("pointer argument that is not a buffer, array or struct")


def _implicit(n: dict[str, Any]) -> dict[str, Any]:
    """Strip implicit casts and parentheses, but not a cast the source wrote."""
    while n.get("kind") in ("ImplicitCastExpr", "ParenExpr") and n.get("inner"):
        n = n["inner"][0]
    return n


def _is_pointerish(n: dict[str, Any]) -> bool:
    t = n.get("type", {})
    q = t.get("desugaredQualType") or t.get("qualType", "")
    return "*" in q or "[" in q


def _offset_view(tr: _Statements, n: dict[str, Any]) -> _Mem | None:
    """`base + off`, `off + base` and `&base[k]` over a buffer, an array or an array field.
    None when `n` is none of these."""
    if n.get("kind") == "BinaryOperator" and n.get("opcode") == "+":
        lhs, rhs = n["inner"]
        if _is_pointerish(lhs) == _is_pointerish(rhs):
            return None
        ptr, off = (lhs, rhs) if _is_pointerish(lhs) else (rhs, lhs)
    elif n.get("kind") == "UnaryOperator" and n.get("opcode") == "&":
        target = _implicit(n["inner"][0])
        if target.get("kind") != "ArraySubscriptExpr":
            return None
        ptr, off = target["inner"]
        if not _is_pointerish(ptr):  # `k[p]`
            ptr, off = off, ptr
    else:
        return None
    base_node = _implicit(ptr)
    if base_node.get("kind") == "CStyleCastExpr":
        raise Unsupported("pointer arithmetic on a cast pointer")
    base = _mem_arg(tr, base_node)
    if base.whole:
        raise Unsupported("pointer arithmetic on a struct")
    step = _u64(tr, off)
    start = f"({base.offset}) + ({step})" if base.offset else step
    return _Mem(base.place, base.elem, None, False, start)


def _elem_size(mem: _Mem) -> int:
    from ..vtypes import c_sizeof

    return c_sizeof(mem.elem)


def _sizeof_node(tr: _Statements, n: dict[str, Any]) -> int:
    from ..vtypes import c_sizeof

    if n.get("name") != "sizeof":
        raise Unsupported(f"`{n.get('name')}` expression")
    if n.get("argType"):
        t = n["argType"]
    elif n.get("inner"):
        t = n["inner"][0].get("type", {})
    else:
        raise Unsupported("sizeof without an operand")
    return c_sizeof(tr._local_type(t.get("qualType", ""), t))


def _bytes_const(tr: _Statements, node: dict[str, Any]) -> int | None:
    n = _bare(node)
    kind = n.get("kind")
    if kind in ("IntegerLiteral", "CharacterLiteral"):
        return int(n["value"])
    if kind == "UnaryExprOrTypeTraitExpr":
        return _sizeof_node(tr, n)
    if kind == "BinaryOperator" and n.get("opcode") == "*":
        a, b = (_bytes_const(tr, c) for c in n["inner"])
        return None if a is None or b is None else a * b
    return None


def _u64(tr: _Statements, node: dict[str, Any]) -> str:
    text, kind = tr.expr(node)
    value = tr.as_value(text, kind, node_ctype(node))
    k = kind if kind != "bool" else tr.scalar(node_ctype(node))
    return value if k == "u64" else f"({value}).to_u64()"


def _elem_count(tr: _Statements, size: dict[str, Any], mem: _Mem) -> str:
    """A Blood `u64` expression: how many elements `size` bytes cover."""
    es = _elem_size(mem)
    const = _bytes_const(tr, size)
    if const is not None:
        if const % es:
            raise Unsupported("byte count is not a whole number of elements")
        return f"{const // es}u64"
    n = _bare(size)
    if n.get("kind") == "BinaryOperator" and n.get("opcode") == "*":
        for i in (0, 1):
            if _bytes_const(tr, n["inner"][i]) == es:
                return _u64(tr, n["inner"][1 - i])
    if es == 1:
        return _u64(tr, size)
    raise Unsupported("byte count that is not (elements * sizeof element)")


def _loop_either_way(tr: _Statements, count: str, body: str, dst: str, src: str) -> str:
    k = tr._fresh("k")
    forward = (f"let {k}: u64 = 0u64\n        while {k} < {count} {{\n            "
               f"{body.replace('@', k)}\n            {k} = {k} + 1u64\n        }}")
    backward = (f"let {k}: u64 = {count}\n        while {k} > 0u64 {{\n            "
                f"{k} = {k} - 1u64\n            {body.replace('@', k)}\n        }}")
    return (f"{{\n    if {dst} <= {src} {{\n        {forward}\n    }} else {{\n        "
            f"{backward}\n    }}\n}}")


def _loop(tr: _Statements, count: str, body: str) -> str:
    k = tr._fresh("k")
    return (f"{{\n    let {k}: u64 = 0u64\n    while {k} < {count} {{\n        "
            f"{body.replace('@', k)}\n        {k} = {k} + 1u64\n    }}\n}}")


def _is_zero(n: dict[str, Any]) -> bool:
    n = _bare(n)
    return n.get("kind") == "IntegerLiteral" and int(n["value"]) == 0


def _statement_only(statement: bool, name: str) -> None:
    if not statement:
        raise Unsupported(f"the result of {name} is used")


def _libc_memset(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    from ..vtypes import CType as VC
    from .port import zero_value

    _statement_only(statement, "memset")
    mem = _mem_arg(tr, args[0])
    count = _elem_count(tr, args[2], mem)
    if mem.whole:
        if not _is_zero(args[1]):
            raise Unsupported("memset of a struct with a non-zero byte")
        if mem.count == 1 and _bytes_const(tr, args[2]) != _elem_size(mem):
            raise Unsupported("memset covers only part of a struct")
        return f"{mem.place} = {zero_value(mem.elem)}", "()"
    if isinstance(mem.elem, VC) and _elem_size(mem) == 1 and not _is_zero(args[1]):
        text, k = tr.expr(args[1])
        v = tr.as_value(text, k, node_ctype(args[1]))
        kk = k if k != "bool" else tr.scalar(node_ctype(args[1]))
        value = v if kk == mem.elem.blood else f"({v}).to_{mem.elem.blood}()"
    elif _is_zero(args[1]):
        value = zero_value(mem.elem)
    else:
        raise Unsupported("memset with a non-zero byte over multi-byte elements")
    return _loop(tr, count, f"{mem.at('@')} = {value}"), "()"


def _libc_memcpy(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    from ..vtypes import blood_type

    _statement_only(statement, "memcpy")
    dst, src = _mem_arg(tr, args[0]), _mem_arg(tr, args[1])
    if blood_type(dst.elem) != blood_type(src.elem) or dst.whole != src.whole:
        raise Unsupported("memcpy between different types")
    count = _elem_count(tr, args[2], dst)
    if dst.whole:
        if _bytes_const(tr, args[2]) != _elem_size(dst):
            raise Unsupported("memcpy covers only part of a struct")
        return f"{dst.place} = {src.place}", "()"
    body = f"{dst.at('@')} = {src.at('@')}"
    if dst.place == src.place and (dst.offset or src.offset):
        # one buffer: memmove copies as if through a temporary, so copy away from the
        # overlap (memcpy's overlap is undefined, and the oracle skips it)
        return _loop_either_way(tr, count, body, dst.offset or "0u64",
                                src.offset or "0u64"), "()"
    return _loop(tr, count, body), "()"


def _byte_variant(mem: _Mem, name: str) -> str:
    from ..vtypes import CType as VC

    if not isinstance(mem.elem, VC) or mem.elem.kind != "int" or mem.elem.bits != 8:
        raise Unsupported(f"{name} over elements that are not bytes")
    return name if mem.elem.signed else f"{name}_u8"


def _libc_memcmp(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    a, b = _mem_arg(tr, args[0]), _mem_arg(tr, args[1])
    fn = _byte_variant(a, "libc_memcmp")
    if _byte_variant(b, "libc_memcmp") != fn:
        raise Unsupported("memcmp between signed and unsigned bytes")
    return f"{fn}({a.view()}, {b.view()}, {_elem_count(tr, args[2], a)})", "i32"


def _libc_strlen(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    s = _mem_arg(tr, args[0])
    return f"{_byte_variant(s, 'libc_strlen')}({s.view()})", "u64"


def _libc_strcmp(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    a, b = _mem_arg(tr, args[0]), _mem_arg(tr, args[1])
    fn = _byte_variant(a, "libc_strcmp")
    if _byte_variant(b, "libc_strcmp") != fn:
        raise Unsupported("strcmp between signed and unsigned bytes")
    return f"{fn}({a.view()}, {b.view()})", "i32"


def _libc_strncmp(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    a, b = _mem_arg(tr, args[0]), _mem_arg(tr, args[1])
    fn = _byte_variant(a, "libc_strncmp")
    if _byte_variant(b, "libc_strncmp") != fn:
        raise Unsupported("strncmp between signed and unsigned bytes")
    return f"{fn}({a.view()}, {b.view()}, {_u64(tr, args[2])})", "i32"


_LIBC_RULES = {
    "memset": _libc_memset, "memcpy": _libc_memcpy, "memmove": _libc_memcpy,
    "memcmp": _libc_memcmp, "strlen": _libc_strlen, "strcmp": _libc_strcmp,
    "strncmp": _libc_strncmp,
}

# C name -> (Blood function, operand and result width). These are exact IEEE operations.
_MATH_RULES: dict[str, tuple[str, str]] = {
    **{c: (f"std.f64.{b}", "f64") for c, b in
       (("fabs", "abs"), ("sqrt", "sqrt"), ("floor", "floor"), ("ceil", "ceil"),
        ("trunc", "trunc"))},
    **{c: (f"std.f32.{b}", "f32") for c, b in
       (("fabsf", "abs"), ("sqrtf", "sqrt"), ("floorf", "floor"), ("ceilf", "ceil"),
        ("truncf", "trunc"))},
    "__inline_isfinitef": ("std.f32.is_finite", "bool32"),
    "__inline_isfinited": ("std.f64.is_finite", "bool64"),
    "__inline_isnanf": ("std.f32.is_nan", "bool32"),
    "__inline_isnand": ("std.f64.is_nan", "bool64"),
    "__inline_isinff": ("std.f32.is_infinite", "bool32"),
    "__inline_isinfd": ("std.f64.is_infinite", "bool64"),
    # `isfinite(float)` expands to the long double variant plus a widening cast. A widened
    # float or double classifies the same, so the width comes from the original operand.
    "__inline_isfinitel": ("is_finite", "boolL"),
    "__inline_isnanl": ("is_nan", "boolL"),
    "__inline_isinfl": ("is_infinite", "boolL"),
    # glibc's math.h expands the macros to clang's type-generic builtins, whose operand
    # keeps its own width. `isinf` becomes `__builtin_isinf_sign`, which returns -1, 0 or 1.
    "__builtin_isfinite": ("is_finite", "boolG"),
    "__builtin_isnan": ("is_nan", "boolG"),
    "__builtin_isinf": ("is_infinite", "boolG"),
    "__builtin_isinf_sign": ("is_infinite", "signG"),
}


def _math_call(self: _Statements, name: str, args: list[dict[str, Any]]) -> _E:
    fn, kind = _MATH_RULES[name]
    if kind in ("boolG", "signG"):
        text, k = self.expr(args[0])
        if k not in ("f32", "f64"):
            raise Unsupported(f"{name} of a {k}")
        if kind == "boolG":
            return f"(if std.{k}.{fn}({text}) {{ 1i32 }} else {{ 0i32 }})", "i32"

        def effects(n: dict[str, Any]) -> bool:  # the operand is evaluated twice below
            if n.get("kind") in ("CallExpr", "CompoundAssignOperator") or (
                    n.get("kind") == "BinaryOperator" and n.get("opcode") == "=") or (
                    n.get("kind") == "UnaryOperator" and n.get("opcode") in ("++", "--")):
                return True
            return any(effects(c) for c in n.get("inner", []))
        if effects(args[0]):
            raise Unsupported(f"{name} of an expression with side effects")
        return (f"(if std.{k}.{fn}({text}) {{ if ({text}) < 0.0{k} "
                f"{{ -1i32 }} else {{ 1i32 }} }} else {{ 0i32 }})"), "i32"
    if kind == "boolL":
        operand = args[0]
        while (operand.get("kind") in ("ImplicitCastExpr", "CStyleCastExpr", "ParenExpr")
               and operand.get("castKind", "FloatingCast") == "FloatingCast"
               and operand["inner"][0].get("type", {}).get("qualType") in ("float", "double")):
            operand = operand["inner"][0]
        if operand is args[0]:
            raise Unsupported("a genuine long double operand")
        text, k = self.expr(operand)
        if k not in ("f32", "f64"):
            raise Unsupported(f"{name} of a {k}")
        return f"(if std.{k}.{fn}({text}) {{ 1i32 }} else {{ 0i32 }})", "i32"
    text, k = self.expr(args[0])
    value = self.as_value(text, k, node_ctype(args[0]))
    want = "f32" if kind.endswith("32") else "f64"
    if (k if k != "bool" else "") != want:
        value = f"({value}).to_{want}()"
    if kind.startswith("bool"):  # C's isfinite and friends return int
        return f"(if {fn}({value}) {{ 1i32 }} else {{ 0i32 }})", "i32"
    return f"{fn}({value})", kind


_Statements.math_call = _math_call  # type: ignore[attr-defined]


# -- stdio -------------------------------------------------------------------------------------

_FORMAT = re.compile(r"%([-0 +#]*)(\d*)(?:\.(\d+))?(hh|h|ll|l|z|j|t)?([diuxXoc s%])")


def _stream_fd(tr: _Statements, n: dict[str, Any]) -> str:
    n = _strip(n)
    name = n.get("referencedDecl", {}).get("name", "")
    if name in STDOUT_NAMES:
        return "1i32"
    if name in STDERR_NAMES:
        return "2i32"
    raise Unsupported(f"stream `{name}`")


def _string_literal(n: dict[str, Any]) -> bytes | None:
    n = _strip(n)
    while n.get("kind") in ("ImplicitCastExpr", "ParenExpr") and n.get("inner"):
        n = n["inner"][0]
    if n.get("kind") == "StringLiteral":
        return c_string_bytes(n["value"])
    return None


def _blood_str(raw: bytes) -> str:
    out = []
    for b in raw:
        c = chr(b)
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "$":
            out.append("$$")
        elif c == "\n":
            out.append("\\n")
        elif c == "\t":
            out.append("\\t")
        elif c == "\r":
            out.append("\\r")
        elif 32 <= b < 127:
            out.append(c)
        else:
            raise Unsupported("non-printable byte in a string literal")
    return '"' + "".join(out) + '"'


def _int_arg(tr: _Statements, a: dict[str, Any], signed: bool, bits: int) -> str:
    text, k = tr.expr(a)
    v = tr.as_value(text, k, node_ctype(a))
    vk = k if k != "bool" else tr.scalar(node_ctype(a))
    narrow = f"{'i' if signed else 'u'}{bits}"
    if vk != narrow:
        v = f"({v}).to_{narrow}()"
    wide = "i64" if signed else "u64"
    return v if narrow == wide else f"({v}).to_{wide}()"


def _cstr_arg(tr: _Statements, a: dict[str, Any]) -> tuple[str, str]:
    inner = _strip(a)
    pname = tr._param_name(inner)
    s = tr.shapes.get(pname) if pname else None
    if s is None or s.kind not in ("cstring", "buffer"):
        raise Unsupported("%s argument that is not a string parameter")
    signed = getattr(s.vt, "signed", False)
    return blood_ident(pname), "io_put_s" if signed else "io_put_us"


def _printf(tr: _Statements, fd: str, fmt_n: dict[str, Any], args: list[dict[str, Any]],
            statement: bool) -> _E:
    if not statement:
        raise Unsupported("the result of printf is used")
    fmt = _string_literal(fmt_n)
    if fmt is None:
        raise Unsupported("printf format is not a literal")
    text = fmt.decode("latin-1")
    lines: list[str] = []
    pos = 0
    ai = 0
    for m in _FORMAT.finditer(text):
        if m.start() > pos:
            lines.append(f"io_put_str({fd}, {_blood_str(text[pos:m.start()].encode('latin-1'))})")
        pos = m.end()
        flags, width, prec, length, conv = m.groups()
        if conv == "%":
            lines.append(f'io_put_str({fd}, "%")')
            continue
        if prec is not None or set(flags) - {"-", "0"}:
            raise Unsupported(f"printf conversion `{m.group(0)}`")
        w = f"{int(width or 0)}u64"
        left = "true" if "-" in flags else "false"
        zero = "true" if "0" in flags and "-" not in flags else "false"
        if ai >= len(args):
            raise Unsupported("printf has fewer arguments than conversions")
        a = args[ai]
        ai += 1
        bits = {"hh": 8, "h": 16, None: 32}.get(length, 64)
        if conv in "di":
            lines.append(f"io_put_i64({fd}, {_int_arg(tr, a, True, bits)}, {w}, {zero}, {left})")
        elif conv == "u":
            lines.append(f"io_put_u64({fd}, {_int_arg(tr, a, False, bits)}, {w}, {zero}, {left})")
        elif conv in "xX":
            up = "true" if conv == "X" else "false"
            lines.append(f"io_put_hex({fd}, {_int_arg(tr, a, False, bits)}, {w}, {zero}, "
                         f"{left}, {up})")
        elif conv == "o":
            lines.append(f"io_put_oct({fd}, {_int_arg(tr, a, False, bits)}, {w}, {zero}, {left})")
        elif conv == "c":
            text_c, k = tr.expr(a)
            v = tr.as_value(text_c, k, node_ctype(a))
            if (k if k != "bool" else "") != "i32":
                v = f"({v}).to_i32()"
            lines.append(f"io_put_c({fd}, {v}, {w}, {left})")
        elif conv == "s":
            lit = _string_literal(a)
            if lit is not None:
                if width:
                    raise Unsupported("width on a literal %s")
                lines.append(f"io_put_str({fd}, {_blood_str(lit)})")
            else:
                name, fn = _cstr_arg(tr, a)
                lines.append(f"{fn}({fd}, {name}, {w}, {left})")
        else:  # pragma: no cover
            raise Unsupported(f"printf conversion `{m.group(0)}`")
    if pos < len(text):
        lines.append(f"io_put_str({fd}, {_blood_str(text[pos:].encode('latin-1'))})")
    if ai != len(args):
        raise Unsupported("printf has more arguments than conversions")
    return "\n".join(lines) or "let _ = 0i32", "()"


def _io_printf(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return _printf(tr, "1i32", args[0], args[1:], statement)


def _io_fprintf(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return _printf(tr, _stream_fd(tr, args[0]), args[1], args[2:], statement)


def _puts_like(tr: _Statements, fd: str, a: dict[str, Any], newline: bool,
               statement: bool) -> _E:
    if not statement:
        raise Unsupported("the result of puts/fputs is used")
    lit = _string_literal(a)
    if lit is not None:
        text = _blood_str(lit + (b"\n" if newline else b""))
        return f"io_put_str({fd}, {text})", "()"
    name, fn = _cstr_arg(tr, a)
    tail = f"\nio_put_str({fd}, \"\\n\")" if newline else ""
    return f"{fn}({fd}, {name}, 0u64, false){tail}", "()"


def _io_puts(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return _puts_like(tr, "1i32", args[0], True, statement)


def _io_fputs(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return _puts_like(tr, _stream_fd(tr, args[1]), args[0], False, statement)


def _char_value(tr: _Statements, a: dict[str, Any]) -> str:
    text, k = tr.expr(a)
    v = tr.as_value(text, k, node_ctype(a))
    return v if k == "i32" else f"({v}).to_i32()"


def _io_putchar(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return f"io_put_char(1i32, {_char_value(tr, args[0])})", "i32"


def _io_fputc(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return f"io_put_char({_stream_fd(tr, args[1])}, {_char_value(tr, args[0])})", "i32"


def _io_getchar(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    return "io_get_char()", "i32"


def _io_fgetc(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    name = _strip(args[0]).get("referencedDecl", {}).get("name", "")
    if name not in STDIN_NAMES:
        raise Unsupported(f"read from `{name}`")
    return "io_get_char()", "i32"


def _io_fflush(tr: _Statements, args: list[dict[str, Any]], statement: bool) -> _E:
    if not statement:
        raise Unsupported("the result of fflush is used")
    return "let _ = 0i32", "()"


_IO_RULES = {
    "printf": _io_printf, "fprintf": _io_fprintf, "puts": _io_puts, "fputs": _io_fputs,
    "putchar": _io_putchar, "fputc": _io_fputc, "putc": _io_fputc, "getchar": _io_getchar,
    "getc": _io_fgetc, "fgetc": _io_fgetc, "fflush": _io_fflush,
}
