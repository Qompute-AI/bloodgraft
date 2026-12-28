"""Resolve C type spellings from the clang AST into value types and pointer descriptions."""

from __future__ import annotations

import dataclasses as dc
import functools
import re
import subprocess
from typing import Any

from ..model import CType, parse_ctype
from ..vtypes import VT, ArrayT, Field, StructT, leaf_count, pascal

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
        self._names: dict[str, str] = {}  # Blood name -> record id, to keep names unique
        for n in top:
            kind = n.get("kind")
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

    # -- public ---------------------------------------------------------------------------
    def scalar(self, text: str) -> CType:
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
        rec = self._record_for(bare)
        if rec is not None:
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

    def _struct(self, rec_id: str) -> StructT:
        if rec_id in self._structs:
            return self._structs[rec_id]
        node = self.records_by_id[rec_id]
        if node.get("tagUsed") == "union":
            raise Unresolved("union", "unions have no Blood shape yet")
        tag = node.get("name")
        typedef = self.record_typedef.get(rec_id)
        c_spelling = f"struct {tag}" if tag else (typedef or "")
        if not c_spelling:
            raise Unresolved("anonymous-struct", "anonymous struct without a typedef")
        fields = []
        for f in node.get("inner", []):
            if f.get("kind") != "FieldDecl":
                if f.get("kind") == "RecordDecl":
                    continue  # nested definitions are resolved through their field
                continue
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
        name = pascal(typedef or tag or "Struct")
        base, k = name, 2
        while name in self._names and self._names[name] != rec_id:
            name, k = f"{base}{k}", k + 1
        self._names[name] = rec_id
        st = StructT(name, c_spelling, tuple(fields))
        self._structs[rec_id] = st
        return st
