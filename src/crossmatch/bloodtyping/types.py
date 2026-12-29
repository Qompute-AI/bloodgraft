"""Resolve C type spellings from the clang AST into value types and pointer descriptions."""

from __future__ import annotations

import dataclasses as dc
import functools
import re
import subprocess
from typing import Any

from ..model import CType, parse_ctype
from ..vtypes import VT, ArrayT, Field, StructT, leaf_count, pascal
from .clang import _folded_value

_QUAL = re.compile(r"\b(const|volatile|restrict|__restrict)\b")
_ARRAY = re.compile(r"^(.*?)\s*\[(\d*)\]$")


@functools.cache
def char_is_signed() -> bool:
    """Whether plain `char` is signed for the default clang target (it is on Apple arm64)."""
    try:
        out = subprocess.run(["clang", "-dM", "-E", "-x", "c", "/dev/null"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):  # pragma: no cover
        return True
    return "__CHAR_UNSIGNED__" not in out


@dc.dataclass(frozen=True)
class PointerT:
    """A pointer parameter or field: what it points at, and whether that is const."""

    pointee: VT | None  # None for void, function, or pointer-to-pointer
    const: bool
    text: str
    is_char: bool = False


class Unresolved(Exception):
    """A type with no faithful Blood shape. The message says why."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class TypeEnv:
    """Typedefs and records of one translation unit."""

    def __init__(self, top: list[dict[str, Any]]) -> None:
        self.typedefs: dict[str, str] = {}
        self.typedef_record: dict[str, str] = {}  # typedef name -> record id
        self.records_by_id: dict[str, dict[str, Any]] = {}
        self.records_by_tag: dict[str, str] = {}
        self.record_typedef: dict[str, str] = {}  # record id -> typedef name
        self._structs: dict[str, StructT] = {}
        self._resolving: set[str] = set()  # structs whose fields are being resolved
        self._names: dict[str, str] = {}  # Blood name -> record id, to keep names unique
        # Every declaration of a struct (forward ones included) -> its tag, because clang
        # gives `typedef struct foo foo_t;` the forward declaration's id, not the definition's.
        self.decl_tag: dict[str, str] = {}
        # Enums: id -> underlying C integer type, `enum tag` -> id, constant -> value.
        self.enum_by_id: dict[str, str] = {}
        self.enum_by_tag: dict[str, str] = {}
        self.enum_values: dict[str, int] = {}
        for n in top:
            kind = n.get("kind")
            if kind == "EnumDecl":
                self._enum(n)
            if kind == "RecordDecl" and n.get("name"):
                self.decl_tag[n["id"]] = f"{n.get('tagUsed', 'struct')} {n['name']}"
            if kind == "RecordDecl" and n.get("completeDefinition"):
                self.records_by_id[n["id"]] = n
                if n.get("name"):
                    self.records_by_tag[f"{n.get('tagUsed', 'struct')} {n['name']}"] = n["id"]
            elif kind == "TypedefDecl":
                self.typedefs[n["name"]] = n.get("type", {}).get("qualType", "")
                for c in n.get("inner", []):
                    owned = c.get("ownedTagDecl", {}).get("id")
                    if owned:
                        self.typedef_record[n["name"]] = owned
                        self.record_typedef.setdefault(owned, n["name"])
        self.char_signed = char_is_signed()

    def _enum(self, n: dict[str, Any]) -> None:
        """Record an enum. Like GCC, clang gives a C enum `unsigned int` when no enumerator is
        negative and `int` otherwise, widening to 64 bits when a value needs it."""
        values: list[int] = []
        nxt = 0
        for c in n.get("inner", []):
            if c.get("kind") != "EnumConstantDecl":
                continue
            # clang folds an explicit value into a ConstantExpr, wrapped in an implicit cast
            # when the expression is not `int` (`1u << 2`), so look below the first level.
            folded = _folded_value(c)
            v = nxt if folded is None else folded
            self.enum_values[c["name"]] = v
            values.append(v)
            nxt = v + 1
        fixed = n.get("fixedUnderlyingType", {}).get("qualType")
        if fixed:
            underlying = fixed
        elif any(v < 0 for v in values):
            underlying = "int" if min(values) >= -(2**31) and max(values) < 2**31 else "long"
        else:
            underlying = "unsigned int" if max(values, default=0) < 2**32 else "unsigned long"
        self.enum_by_id[n["id"]] = underlying
        if n.get("name"):
            self.enum_by_tag[f"enum {n['name']}"] = n["id"]

    def enum_underlying(self, text: str) -> str | None:
        """The integer type behind an enum spelling (`enum x`, or a typedef of one)."""
        bare = " ".join(_QUAL.sub(" ", text).split())
        seen: set[str] = set()
        while bare not in seen:
            seen.add(bare)
            if bare in self.enum_by_tag:
                return self.enum_by_id[self.enum_by_tag[bare]]
            owned = self.typedef_record.get(bare)
            if owned in self.enum_by_id:
                return self.enum_by_id[owned]
            if bare in self.typedefs:
                bare = " ".join(_QUAL.sub(" ", self.typedefs[bare]).split())
                continue
            break
        return None

    # -- public ---------------------------------------------------------------------------
    def scalar(self, text: str) -> CType:
        under = self.enum_underlying(text)
        if under is not None:
            t = parse_ctype(under)
            return dc.replace(t, text=text.strip(), volatile=bool(re.search(r"\bvolatile\b",
                                                                            text)))
        t = parse_ctype(self._resolve_text(text))
        if t.plain_char:
            t = dc.replace(t, signed=self.char_signed)
        return t

    def resolve(self, text: str) -> VT | PointerT:
        """A value type or a pointer. Raises `Unresolved` with a blocker code otherwise."""
        raw = " ".join(text.split())
        bare = _QUAL.sub(" ", raw).strip()
        bare = " ".join(bare.split())
        const = bool(re.match(r"^\s*const\b", raw))
        if bare.endswith("*"):
            return self._pointer(raw, bare[:-1].strip(), const_hint=raw)
        if "(" in bare:
            raise Unresolved("function-pointer", f"`{raw}`")
        m = _ARRAY.match(bare)
        if m:
            if not m.group(2):
                raise Unresolved("flexible-array", f"`{raw}` has no fixed size")
            elem = self.resolve(m.group(1))
            if isinstance(elem, PointerT):
                raise Unresolved("pointer-field", f"array of pointers `{raw}`")
            arr = ArrayT(elem, int(m.group(2)))
            if leaf_count(arr) > 4096:
                raise Unresolved("array-too-large", f"`{raw}`")
            return arr
        if self.enum_underlying(bare) is not None:
            t = self.scalar(raw)
            if t.volatile:
                raise Unresolved("volatile", f"`{raw}`")
            return t
        rec = self._record_for(bare)
        if rec is not None and rec not in self.enum_by_id:
            return self._struct(rec)
        if bare in self.typedefs:
            target = self.typedefs[bare]
            return self.resolve("const " + target if const else target)
        t = self.scalar(raw)
        if t.kind in ("int", "float", "bool"):
            if t.blood is None:
                raise Unresolved("unsupported-type", f"`{raw}`")
            if t.volatile:
                raise Unresolved("volatile", f"`{raw}`")
            return t
        if t.kind == "record":
            raise Unresolved("unsupported-type", f"`{raw}` (incomplete or union)")
        raise Unresolved("unsupported-type", f"`{raw}`")

    def structs(self) -> list[StructT]:
        return list(self._structs.values())

    # -- internals ------------------------------------------------------------------------
    def _resolve_text(self, text: str) -> str:
        seen: set[str] = set()
        cur = text.strip()
        while True:
            bare = re.sub(r"\b(const|volatile)\b", " ", cur).strip()
            if bare in self.typedefs and bare not in seen and bare not in self.typedef_record:
                seen.add(bare)
                quals = " ".join(re.findall(r"\b(?:const|volatile)\b", cur))
                cur = f"{quals} {self.typedefs[bare]}".strip()
            else:
                return cur

    def _record_for(self, bare: str) -> str | None:
        if bare in self.records_by_tag:
            return self.records_by_tag[bare]
        if bare in self.typedef_record:
            return self.typedef_record[bare]
        if bare in self.typedefs:
            target = _QUAL.sub(" ", self.typedefs[bare]).strip()
            if target in self.records_by_tag:
                return self.records_by_tag[target]
        return None

    def _pointer(self, raw: str, pointee_text: str, const_hint: str) -> PointerT:
        pointee_text = pointee_text.strip()
        const = bool(re.match(r"^\s*const\b", const_hint)) or bool(
            re.search(r"\bconst\s*\*\s*$", const_hint))
        bare = " ".join(_QUAL.sub(" ", pointee_text).split())
        if bare.endswith("*") or "(" in bare or bare in ("void", "FILE", "struct __sFILE"):
            return PointerT(None, const, raw)
        try:
            pointee = self.resolve(pointee_text)
        except Unresolved:
            return PointerT(None, const, raw)
        if isinstance(pointee, PointerT):
            return PointerT(None, const, raw)
        is_char = isinstance(pointee, CType) and pointee.plain_char or bare in (
            "char", "signed char", "unsigned char")
        return PointerT(pointee, const, raw, is_char=is_char)

    def _canonical(self, rec_id: str) -> str:
        """The id of the complete definition for any declaration of a struct."""
        if rec_id in self.records_by_id:
            return rec_id
        tag = self.decl_tag.get(rec_id)
        if tag and tag in self.records_by_tag:
            return self.records_by_tag[tag]
        raise Unresolved("incomplete-struct",
                         f"`{tag or 'struct'}` is not defined in this file (an opaque type)")

    def _struct(self, rec_id: str) -> StructT:
        rec_id = self._canonical(rec_id)
        if rec_id in self._structs:
            return self._structs[rec_id]
        node = self.records_by_id[rec_id]
        if node.get("tagUsed") == "union":
            raise Unresolved("union", "unions have no Blood shape yet")
        tag = node.get("name")
        typedef = self.record_typedef.get(rec_id) or next(
            (t for t, r in self.typedef_record.items()
             if self.decl_tag.get(r) and self.decl_tag.get(r) == self.decl_tag.get(rec_id)), None)
        c_spelling = f"struct {tag}" if tag else (typedef or "")
        if not c_spelling:
            raise Unresolved("anonymous-struct", "anonymous struct without a typedef")
        if rec_id in self._resolving:  # reached again through one of its own fields
            raise Unresolved("pointer-field", f"`{c_spelling}` refers to itself")
        self._resolving.add(rec_id)
        try:
            fields = self._fields(node, c_spelling)
        finally:
            self._resolving.discard(rec_id)
        name = pascal(typedef or tag or "Struct")
        base, k = name, 2
        while name in self._names and self._names[name] != rec_id:
            name, k = f"{base}{k}", k + 1
        self._names[name] = rec_id
        st = StructT(name, c_spelling, tuple(fields))
        self._structs[rec_id] = st
        return st

    def _fields(self, node: dict[str, Any], c_spelling: str) -> list[Field]:
        fields = []
        for f in node.get("inner", []):
            if f.get("kind") != "FieldDecl":
                continue  # nested definitions are resolved through their field
            if f.get("isBitfield"):
                raise Unresolved("bit-field", f"`{c_spelling}.{f.get('name')}` is a bit-field")
            if not f.get("name"):
                raise Unresolved("anonymous-member", f"`{c_spelling}` has an anonymous member")
            ft = self.resolve(f.get("type", {}).get("qualType", ""))
            if isinstance(ft, PointerT):
                raise Unresolved("pointer-field", f"`{c_spelling}.{f['name']}` is a pointer")
            fields.append(Field(f["name"], ft))
        if not fields:
            raise Unresolved("empty-struct", f"`{c_spelling}` has no fields")
        return fields
