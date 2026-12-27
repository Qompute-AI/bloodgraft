"""Rule-based drafting: translate simple C function bodies into Blood without a model.

The rules cover what is mechanical: expression-bodied and early-return functions over scalar
parameters. Everything else is left for a model (see `loop.py`). The rules are allowed to be
liberal because they are not trusted: the Blood compiler and the differential check judge every
draft, and a draft that fails either is demoted to a stub.

Every C implicit conversion appears in the clang AST as an explicit cast node, so the usual
arithmetic conversions need no special casing here.
"""

from __future__ import annotations

import dataclasses as dc
from typing import Any

from ..bloodtyping.scan import node_ctype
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


_ARITH = {"+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"}
_COMPARE = {"==", "!=", "<", "<=", ">", ">="}
_PURE_CASTS = {"LValueToRValue", "NoOp", "FunctionToPointerDecay"}


def draft_function(fn: CFunction) -> Draft:
    if not fn.portable:
        return Draft(None, "blocked: " + ", ".join(b.code for b in fn.blockers))
    if fn.ast is None:
        return Draft(None, "no AST available")
    try:
        body = _Translator(fn).function_body()
    except Unsupported as exc:
        return Draft(None, f"unsupported: {exc}")
    return Draft(body, rule="expression")


# An expression result: Blood text and its kind ("bool" or a Blood scalar type such as "i32").
_E = tuple[str, str]


class _Translator:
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
        if kind == "IntegerLiteral":
            t = self.scalar(node_ctype(n))
            return f"{n['value']}{t}", t
        if kind == "FloatingLiteral":
            t = self.scalar(node_ctype(n))
            v = str(n["value"])
            if not any(c in v for c in ".eE"):
                v += ".0"
            return f"{v}{t}", t
        if kind == "DeclRefExpr":
            ref = n.get("referencedDecl", {})
            if ref.get("kind") == "ParmVarDecl" and ref["name"] in self.params:
                return blood_ident(ref["name"]), self.scalar(node_ctype(n))
            if ref.get("kind") == "VarDecl" and ref.get("name") in self.constants:
                t, v = self.constants[ref["name"]]
                return f"{v}{t}", t
            raise Unsupported(f"reference to {ref.get('kind')} `{ref.get('name')}`")
        if kind == "BinaryOperator":
            return self.binary(n)
        if kind == "UnaryOperator":
            return self.unary(n)
        if kind == "ConditionalOperator":
            return self.ternary(n)
        if kind == "CallExpr":
            return self.call(n)
        raise Unsupported(f"expression {kind}")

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
        if n.get("kind") == "IntegerLiteral":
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
        args = []
        for a in n["inner"][1:]:
            at, ak = self.expr(a)
            args.append(self.as_value(at, ak, node_ctype(a)))
        t = self.scalar(node_ctype(n))
        return f"{blood_ident(ref['name'])}({', '.join(args)})", t
