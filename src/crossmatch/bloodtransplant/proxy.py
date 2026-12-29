"""The transplant: route callers of a C function to its verified Blood port.

For a source file `foo.c` with verified ports, Crossmatch writes:

    foo.crossmatch.c      the original source. Each verified function is renamed
                          `crossmatch_c_<name>`, its proxy's prototype is put just before
                          it, and the proxies are appended at the end, after every type
    foo.crossmatch.h      the Blood exports' declarations, for reference (they use the
                          source's own types, so they follow its type definitions)
    plan.json             what was routed, from which verdict, and the behavior graph

A proxy keeps the original name and signature, so callers inside and outside the file
reach Blood unchanged. It calls the original C instead when Blood would trap on something
that C accepts (ADR 0005):

* any pointer argument is NULL;
* a signed length argument is negative;
* a mutable buffer or struct overlaps another pointer argument, since Blood requires
  `mut` slices to be disjoint.

When the function needs Globals, the proxy copies the real globals into the C mirror of
the Blood `Globals` struct, calls Blood, and copies them back. `CROSSMATCH_TRANSPLANT=off`
in the environment, read once, runs the original C everywhere.
"""

from __future__ import annotations

import dataclasses as dc
import json
import re
from pathlib import Path
from typing import Any

from ..bloodgraft.port import PortPackage
from ..bloodtyping.scan import ScanReport
from ..model import CFunction
from .layout import globals_mirror_c


@dc.dataclass(frozen=True)
class TransplantPlan:
    source: str
    routed: tuple[str, ...]
    kept: dict[str, str]  # function -> why it stays in C
    files: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return dc.asdict(self)


def _decl(fn: CFunction, name: str, static: bool = False) -> str:
    """A declaration with the original C types, compatible with the definition it replaces
    (`long` and `int64_t` are different types on macOS even though both are 64 bits)."""
    params = ", ".join(f"{p.ctype.text} {p.name}" for p in fn.params) or "void"
    return f"{'static ' if static else ''}{fn.ret.text} {name}({params})"


def _export_decl(fn: CFunction) -> str:
    """The Blood export as C sees it (`--emit-header`), spelled with the source's types."""
    parts: list[str] = []
    if fn.needs_globals:
        parts.append("struct crossmatch_globals *g")
    for p in fn.params:
        s = p.shape
        if s is None or s.kind in ("scalar", "struct"):
            parts.append(f"{p.ctype.text} {p.name}")
        else:
            parts.append(f"{p.ctype.text} {p.name}_ptr")
            parts.append(f"size_t {p.name}_len")
    ret = "void" if fn.ret_vt is None else fn.ret.text
    return f"{ret} {fn.export_symbol}({', '.join(parts) or 'void'})"


def _elem_size(p: Any) -> str:
    return f"sizeof *{p.name}"


def _extent(fn: CFunction, p: Any) -> str | None:
    """Bytes the pointer argument `p` covers, as a C expression."""
    s = p.shape
    if s is None or not s.is_pointer:
        return None
    if s.kind == "struct":
        return f"sizeof *{p.name}"
    if s.kind == "cstring":
        return f"(strlen((const char *){p.name}) + 1)"
    count = f"(size_t)({s.length})" if s.length else str(s.fixed or 1)
    return f"({count} * {_elem_size(p)})"


def _blood_args(fn: CFunction) -> str:
    args: list[str] = []
    if fn.needs_globals:
        args.append("&crossmatch_g")
    for p in fn.params:
        s = p.shape
        if s is None or s.kind in ("scalar", "struct"):
            args.append(p.name)
        elif s.kind == "cstring":
            args += [p.name, f"strlen((const char *){p.name}) + 1"]
        else:
            count = f"(size_t)({s.length})" if s.length else str(s.fixed or 1)
            args += [p.name, count]
    return ", ".join(args)


def _guards(fn: CFunction) -> list[str]:
    conds: list[str] = []
    pointers = [p for p in fn.params if p.shape is not None and p.shape.is_pointer]
    for p in pointers:
        conds.append(f"{p.name} != NULL")
    lengths = {p.shape.length for p in pointers if p.shape.kind == "buffer" and p.shape.length}
    by_name = {p.name: p for p in fn.params}
    for ln in sorted(lengths):
        t = by_name[ln].ctype
        if t.kind == "int" and t.signed:
            conds.append(f"{ln} >= 0")
    for i, p in enumerate(pointers):
        if not p.shape.mutable:
            continue
        for j, q in enumerate(pointers):
            if i == j:
                continue
            conds.append(f"!crossmatch_overlap({p.name}, {_extent(fn, p)}, {q.name}, "
                         f"{_extent(fn, q)})")
    return conds


def _rename_definition(text: str, fn: CFunction, new: str) -> tuple[str, int]:
    """Rename the definition of `fn`; return the text and the offset of the definition."""
    src = fn.source
    idx = text.find(src)
    if idx == -1:
        raise ValueError(f"cannot locate the definition of {fn.name}")
    renamed = re.sub(rf"\b{re.escape(fn.name)}\s*\(", f"{new}(", src, count=1)
    return text[:idx] + renamed + text[idx + len(src):], idx


def plan_transplant(
    report: ScanReport,
    package: PortPackage,
    out_dir: Path | str,
    only: set[str] | None = None,
) -> TransplantPlan:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    src_path = Path(report.path)
    stem = src_path.stem
    text = src_path.read_text()

    routed: list[str] = []
    kept: dict[str, str] = {}
    for fn in report.functions:
        status = package.manifest["functions"].get(fn.name, {}).get("status", "missing")
        if fn.file and Path(fn.file).resolve() != src_path.resolve():
            kept[fn.name] = f"defined in {Path(fn.file).name}"
        elif only is not None and fn.name not in only:
            kept[fn.name] = "not selected"
        elif status != "verified":
            kept[fn.name] = f"status {status}"
        else:
            routed.append(fn.name)

    # Rename definitions back to front, so earlier offsets stay valid, and put each
    # proxy's prototype right before its renamed original.
    body = text
    spans = sorted(((body.find(report.function(n).source), n) for n in routed), reverse=True)
    for _, name in spans:
        fn = report.function(name)
        body, at = _rename_definition(body, fn, f"crossmatch_c_{name}")
        proto = f"/* crossmatch: proxy prototype */\n{_decl(fn, name, fn.internal)};\n"
        body = body[:at] + proto + body[at:]

    exports = [f"extern {_export_decl(report.function(n))};" for n in routed]
    proxies = [
        "",
        "/* ---- crossmatch transplant proxies ---------------------------------------- */",
        "#include <stddef.h>",
        "#include <stdint.h>",
        "#include <stdlib.h>",
        "#include <string.h>",
    ]
    needs_g = any(report.function(n).needs_globals for n in routed)
    if needs_g and report.globals_t is not None:
        proxies.append(globals_mirror_c(report.globals_t))
    proxies += exports
    proxies += [
        "static int crossmatch_enabled(void) {",
        "    static int state = -1;",
        "    if (state < 0) {",
        '        const char *v = getenv("CROSSMATCH_TRANSPLANT");',
        '        state = !(v && (strcmp(v, "off") == 0 || strcmp(v, "0") == 0));',
        "    }",
        "    return state;",
        "}",
        "static int crossmatch_overlap(const void *a, size_t an, const void *b, size_t bn) {",
        "    const char *x = a, *y = b;",
        "    return an && bn && x < y + bn && y < x + an;",
        "}",
    ]
    for name in routed:
        fn = report.function(name)
        c_args = ", ".join(p.name for p in fn.params)
        guards = " && ".join(["crossmatch_enabled()", *_guards(fn)])
        call = f"{fn.export_symbol}({_blood_args(fn)})"
        lines = [f"{_decl(fn, name, fn.internal)} {{", f"    if ({guards}) {{"]
        if fn.needs_globals and report.globals_t is not None:
            lines.append("        struct crossmatch_globals crossmatch_g;")
            for f in report.globals_t.fields:
                lines.append(f"        memcpy(&crossmatch_g.{f.name}, &{f.name}, "
                             f"sizeof crossmatch_g.{f.name});")
        copy_out = []
        if fn.needs_globals and report.globals_t is not None:
            for f in report.globals_t.fields:
                if f.name in fn.const_globals:
                    continue
                copy_out.append(f"        memcpy(&{f.name}, &crossmatch_g.{f.name}, "
                                f"sizeof crossmatch_g.{f.name});")
        if fn.ret_vt is None:
            lines += [f"        {call};", *copy_out, "        return;"]
        else:
            lines += [f"        {fn.ret.text} crossmatch_r = {call};", *copy_out,
                      "        return crossmatch_r;"]
        lines += ["    }", f"    {'' if fn.ret_vt is None else 'return '}"
                  f"crossmatch_c_{name}({c_args});", "}"]
        proxies += lines

    files = {
        "header": str(out / f"{stem}.crossmatch.h"),
        "source": str(out / f"{stem}.crossmatch.c"),
        "plan": str(out / "plan.json"),
    }
    Path(files["header"]).write_text(
        "/* Generated by crossmatch transplant. Do not edit.\n"
        " * The Blood exports, spelled with the source's own types: include this after the\n"
        f" * type definitions of {src_path.name}. */\n"
        + "\n".join(exports) + "\n")
    Path(files["source"]).write_text(
        f"/* Generated by crossmatch transplant from {src_path.name}. Do not edit. */\n"
        + body + "\n".join(proxies) + "\n"
    )
    plan = TransplantPlan(str(src_path), tuple(routed), kept, files)
    Path(files["plan"]).write_text(json.dumps(
        {**plan.to_dict(), "graph": report.graph.to_dict(),
         "verdicts": {n: package.entry(n).get("verdict") for n in routed}},
        indent=2, sort_keys=True) + "\n")
    return plan
