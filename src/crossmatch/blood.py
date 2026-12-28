"""A thin, typed wrapper around the `blood` compiler CLI.

Crossmatch targets the C ABI that `blood build --emit cdylib --emit-header` produces, so
this is the only module that knows the compiler's command line. When a future Blood release
changes it, this is the one file to update.
"""

from __future__ import annotations

import dataclasses as dc
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SUPPORTED_VERSION = "0.0.25"
SHARED_SUFFIX = ".dylib" if sys.platform == "darwin" else ".so"
_RACE = "superseded by a newer owner"


class BloodError(RuntimeError):
    pass


@dc.dataclass(frozen=True)
class CheckResult:
    ok: bool
    diagnostics: tuple[str, ...]

    def summary(self, limit: int = 1200) -> str:
        text = "\n".join(self.diagnostics)
        return text if len(text) <= limit else text[:limit] + "\n..."


@dc.dataclass(frozen=True)
class BuildResult:
    ok: bool
    library: Path | None
    header: Path | None
    output: str = ""


@dc.dataclass(frozen=True)
class Toolchain:
    path: str
    version: str

    @classmethod
    def find(cls, explicit: str | os.PathLike[str] | None = None) -> Toolchain | None:
        """Find `blood`: the explicit path, $BLOOD, ./.toolchain/blood, then PATH."""
        candidates = [explicit, os.environ.get("BLOOD"), Path.cwd() / ".toolchain" / "blood"]
        candidates.append(shutil.which("blood"))
        for c in candidates:
            if c and Path(c).is_file() and os.access(c, os.X_OK):
                version = _version(str(c))
                if version:
                    return cls(str(Path(c).resolve()), version)
        return None

    @property
    def supported(self) -> bool:
        return self.version == SUPPORTED_VERSION

    def _run(self, args: list[str], cwd: Path, timeout: float = 600) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.path, *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
            check=False,
        )

    def check(self, package: Path) -> CheckResult:
        package = Path(package).resolve()
        return self._check_retrying(package)

    def _check_retrying(self, package: Path) -> CheckResult:
        """Type-check and ownership-check a package (`blood --json check`).

        Blood 0.0.25 sometimes reports `source was superseded by a newer owner` when a check
        overlaps another blood process on the same cache. That is not a verdict on the code,
        so the check is retried.
        """
        for _ in range(3):
            result = self._check_once(Path(package))
            if result.ok or not any(_RACE in d for d in result.diagnostics):
                return result
        return result

    def _check_once(self, package: Path) -> CheckResult:
        proc = self._run(["--json", "check"], package)
        for line in reversed(proc.stdout.strip().splitlines()):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and "ok" in data:
                return CheckResult(bool(data["ok"]), tuple(data.get("diagnostics", ())))
        return CheckResult(False, (proc.stdout + proc.stderr).strip().splitlines()[-20:])

    def build_cdylib(self, package: Path, out_dir: Path, name: str) -> BuildResult:
        """Build the package as a shared library and emit its C11 header.

        `blood` runs with the package as its working directory, so every path given to it
        is made absolute first.
        """
        package = Path(package).resolve()
        out_dir = Path(out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        lib = out_dir / f"lib{name}{SHARED_SUFFIX}"
        header = out_dir / f"{name}.h"
        if lib.exists():
            lib.unlink()
        proc = self._run(
            ["build", ".", "--emit", "cdylib", "--emit-header", str(header), "-o", str(lib)],
            Path(package),
        )
        text = (proc.stdout + proc.stderr).strip()
        if (proc.returncode != 0 or not lib.exists()) and _RACE in text:
            proc = self._run(
                ["build", ".", "--emit", "cdylib", "--emit-header", str(header), "-o", str(lib)],
                Path(package),
            )
            text = (proc.stdout + proc.stderr).strip()
        if proc.returncode != 0 or not lib.exists():
            return BuildResult(False, None, None, text)
        return BuildResult(True, lib, header, text)


def _version(path: str) -> str | None:
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"blood\s+(\d+\.\d+\.\d+)", proc.stdout + proc.stderr)
    return m.group(1) if m else None
