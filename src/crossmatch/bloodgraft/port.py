"""The port package: a Blood package with one file per C function and a JSON manifest.

Layout (`crossmatch prime` writes it, every later stage updates it):

    port/
      package.blood        name, version, and the `cm_*` export allow-list
      fn_<name>.blood      the plain function plus its `@export("cm_<name>")` wrapper
      crossmatch.json      source hash, toolchain, per-function status and notes
      .gitignore

Exports share code through a plain function because Blood only lets same-package callers
reach an `@export` function (`blood guide ffi`). A function with no body yet is a stub that
traps (`assert false`), so an unfinished port can never be mistaken for a working one.
"""

from __future__ import annotations

import dataclasses as dc
import json
import re
from pathlib import Path
from typing import Any

from ..bloodtyping.scan import ScanReport
from ..model import CFunction

MANIFEST = "crossmatch.json"
SCHEMA = "crossmatch.port/1"
STATUSES = ("stub", "drafted", "verified", "differs", "blocked")
_BEGIN = "    // crossmatch:body-begin"
_END = "    // crossmatch:body-end"


def zero_literal(fn: CFunction) -> str:
    t = fn.ret.blood
    if t == "bool":
        return "false"
    if t and t.startswith("f"):
        return f"0.0{t}"
    return f"0{t}"


def _sig(fn: CFunction, name: str) -> str:
    params = ", ".join(p.blood_decl for p in fn.params)
    return f"fn {name}({params}) -> {fn.ret.blood}"


def render_function(fn: CFunction, body: str | None, status: str, note: str = "") -> str:
    """The text of `fn_<name>.blood`."""
    sig = fn.blood_signature
    if sig is None:
        raise ValueError(f"{fn.name} has no Blood signature")
    params = ", ".join(p.name for p in fn.params)
    if body is None:
        text = f"    assert false\n    {zero_literal(fn)}"
    else:
        text = "\n".join("    " + ln if ln.strip() else ln for ln in body.strip("\n").splitlines())
    wrap = "@overflow(wrap)\n" if fn.unsigned_arith else ""
    note_line = f"// note: {note}\n" if note else ""
    return (
        f"// crossmatch: {fn.name} status={status}\n"
        f"// source: {Path(fn.file).name}:{fn.line}\n"
        f"{note_line}"
        "namespace port\n\n"
        f"{wrap}pub {sig} {{\n{_BEGIN}\n{text}\n{_END}\n}}\n\n"
        f'@export("{fn.export_symbol}")\n'
        f"pub {_sig(fn, 'cm_' + fn.name)} {{ {fn.blood_name}({params}) }}\n"
    )


@dc.dataclass
class PortPackage:
    root: Path
    manifest: dict[str, Any]

    # -- construction --------------------------------------------------------------------
    @classmethod
    def prime(
        cls,
        report: ScanReport,
        root: Path | str,
        toolchain_version: str | None = None,
        name: str | None = None,
    ) -> PortPackage:
        """Create (or refresh) a port package. Existing bodies are never overwritten."""
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"\W+", "_", Path(report.path).stem).strip("_") or "port"
        pkg_name = name or f"{stem}_port"
        old = _read_manifest(root)
        manifest: dict[str, Any] = {
            "schema": SCHEMA,
            "package": pkg_name,
            "source": {"path": report.path, "sha256": report.sha256},
            "toolchain": toolchain_version,
            "functions": old.get("functions", {}) if old else {},
        }
        pkg = cls(root, manifest)
        (root / "package.blood").write_text(
            "Package {\n"
            f'    name: "{pkg_name}"\n'
            '    version: "0.1.0"\n'
            '    ffi: Ffi { symbols: ["cm_*"] }\n'
            "}\n"
        )
        (root / ".gitignore").write_text("*.dylib\n*.so\nbuild/\n")
        for fn in report.functions:
            entry = manifest["functions"].get(fn.name)
            if not fn.portable:
                manifest["functions"][fn.name] = {
                    "status": "blocked",
                    "blockers": [b.to_dict() for b in fn.blockers],
                    "line": fn.line,
                }
                stale = root / f"fn_{fn.name}.blood"
                if stale.exists():
                    stale.unlink()
                continue
            if entry and (root / f"fn_{fn.name}.blood").exists() and entry["status"] != "blocked":
                if entry.get("source_sha") == report.sha256:
                    continue  # unchanged source: keep body and status
                body = pkg.body(fn.name)
                pkg.write_function(fn, body, "drafted" if body else "stub",
                                   note="source changed; re-verify")
                continue
            pkg.write_function(fn, None, "stub")
        pkg.save()
        return pkg

    @classmethod
    def load(cls, root: Path | str) -> PortPackage:
        root = Path(root)
        data = _read_manifest(root)
        if not data:
            raise FileNotFoundError(f"{root / MANIFEST} not found; run `crossmatch prime` first")
        return cls(root, data)

    # -- access --------------------------------------------------------------------------
    @property
    def name(self) -> str:
        return self.manifest["package"]

    def file_for(self, name: str) -> Path:
        return self.root / f"fn_{name}.blood"

    def status(self, name: str) -> str:
        return self.manifest["functions"][name]["status"]

    def entry(self, name: str) -> dict[str, Any]:
        return self.manifest["functions"][name]

    def names(self, *statuses: str) -> list[str]:
        return [n for n, e in self.manifest["functions"].items()
                if not statuses or e["status"] in statuses]

    def body(self, name: str) -> str | None:
        """The body currently in the file, or None for a stub."""
        path = self.file_for(name)
        if not path.exists():
            return None
        m = re.search(rf"{re.escape(_BEGIN)}\n(.*?)\n{re.escape(_END)}", path.read_text(), re.S)
        if not m:
            return None
        text = "\n".join(ln[4:] if ln.startswith("    ") else ln for ln in m.group(1).splitlines())
        return None if text.startswith("assert false") else text

    # -- mutation ------------------------------------------------------------------------
    def write_function(
        self, fn: CFunction, body: str | None, status: str, note: str = ""
    ) -> None:
        if status not in STATUSES:
            raise ValueError(status)
        self.file_for(fn.name).write_text(render_function(fn, body, status, note))
        entry = self.manifest["functions"].setdefault(fn.name, {})
        entry.update({"status": status, "line": fn.line,
                      "signature": fn.blood_signature, "note": note,
                      "source_sha": self.manifest["source"]["sha256"]})

    def set_status(self, name: str, status: str, **extra: Any) -> None:
        if status not in STATUSES:
            raise ValueError(status)
        entry = self.manifest["functions"][name]
        entry["status"] = status
        entry.update(extra)

    def save(self) -> None:
        text = json.dumps(self.manifest, indent=2, sort_keys=True)
        (self.root / MANIFEST).write_text(text + "\n")


def _read_manifest(root: Path) -> dict[str, Any] | None:
    path = root / MANIFEST
    if not path.exists():
        return None
    return json.loads(path.read_text())
