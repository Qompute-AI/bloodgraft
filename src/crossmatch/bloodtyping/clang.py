"""Run clang and read its JSON AST with source locations resolved.

clang's JSON dump compresses locations: `file` and `line` are only written when they change
from the previous location printed. To know which file a node belongs to (so functions from
`<stdint.h>` are not reported), we replay the dump in document order and keep that state.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any


class ClangError(RuntimeError):
    pass


def clang_path() -> str:
    path = shutil.which("clang")
    if not path:
        raise ClangError("clang not found on PATH")
    return path


def dump_ast(
    source: Path,
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
    extra_args: Sequence[str] = (),
) -> dict[str, Any]:
    # _FORTIFY_SOURCE=0: with it on, Darwin's headers turn memcpy and friends into
    # `__builtin___memcpy_chk(..., __builtin_object_size(...))`, which says nothing more
    # about what the function does.
    cmd = [clang_path(), "-Xclang", "-ast-dump=json", "-fsyntax-only", "-x", "c", "-w",
           "-U_FORTIFY_SOURCE", "-D_FORTIFY_SOURCE=0"]
    cmd += [f"-I{d}" for d in include_dirs]
    cmd += [f"-D{d}" for d in defines]
    cmd += list(extra_args)
    cmd.append(str(source))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0 and not proc.stdout:
        raise ClangError(proc.stderr.strip() or f"clang exited {proc.returncode}")
    try:
        root = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - clang emitted garbage
        raise ClangError(f"clang produced invalid JSON: {exc}") from exc
    annotate_locations(root)
    return root


def _folded_value(node: dict[str, Any]) -> int | None:
    """The value of the first `ConstantExpr` under `node`. clang wraps it in an implicit
    cast when the expression's type is not `int` (as with `sizeof`)."""
    for child in node.get("inner", []):
        if child.get("kind") == "ConstantExpr" and "value" in child:
            try:
                return int(child["value"])
            except ValueError:
                return None
        found = _folded_value(child)
        if found is not None:
            return found
    return None


def eval_int_exprs(
    source: Path,
    exprs: Sequence[str],
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
) -> dict[str, int | None]:
    """Evaluate integer constant expressions in the context of `source` (its macros, enums
    and `sizeof`), without running anything: each becomes an enumerator in a probe file that
    includes the source, and clang's AST holds the folded value."""
    import tempfile

    unique = list(dict.fromkeys(exprs))
    if not unique:
        return {}
    lines = [f'#include "{source}"']
    lines += [f"enum {{ CM_X{i} = ({e}) }};" for i, e in enumerate(unique)]
    with tempfile.TemporaryDirectory(prefix="crossmatch-eval-") as tmp:
        probe = Path(tmp) / "probe.c"
        probe.write_text("\n".join(lines) + "\n")
        try:
            root = dump_ast(probe, include_dirs, defines)
        except ClangError:
            return dict.fromkeys(unique)
    found: dict[str, int] = {}
    for n in root.get("inner", []):
        if n.get("kind") != "EnumDecl":
            continue
        for c in n.get("inner", []):
            name = c.get("name", "")
            if c.get("kind") == "EnumConstantDecl" and name.startswith("CM_X"):
                value = _folded_value(c)
                if value is not None:
                    found[name] = value
    return {e: found.get(f"CM_X{i}") for i, e in enumerate(unique)}


class _Cursor:
    def __init__(self) -> None:
        self.file: str | None = None
        self.line = 0

    def see(self, loc: dict[str, Any] | None) -> tuple[str | None, int, int | None, int]:
        if not loc:
            return (self.file, self.line, None, 0)
        if "spellingLoc" in loc or "expansionLoc" in loc:
            if "spellingLoc" in loc:
                self.see(loc["spellingLoc"])
            return self.see(loc.get("expansionLoc"))
        if "file" in loc:
            self.file = loc["file"]
        if "line" in loc:
            self.line = loc["line"]
        return (self.file, self.line, loc.get("offset"), loc.get("tokLen", 0))


def annotate_locations(root: dict[str, Any]) -> None:
    """Add `_file`, `_line`, `_begin`, `_end` (byte offsets) to every node that has a location."""
    cur = _Cursor()

    def walk(node: dict[str, Any]) -> None:
        for key, value in list(node.items()):
            if key == "loc" and isinstance(value, dict):
                f, ln, _, _ = cur.see(value)
                node["_file"], node["_line"] = f, ln
            elif key == "range" and isinstance(value, dict):
                bf, bl, bo, _ = cur.see(value.get("begin"))
                _, _, eo, et = cur.see(value.get("end"))
                node.setdefault("_file", bf)
                node.setdefault("_line", bl)
                if bo is not None and eo is not None:
                    node["_begin"], node["_end"] = bo, eo + et
            elif key == "inner":
                for child in value:
                    walk(child)

    walk(root)
