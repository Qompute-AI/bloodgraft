from __future__ import annotations

import os

import pytest

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import PortPackage
from crossmatch.bloodtyping import scan_file


@pytest.mark.blood
def test_build_with_relative_paths_finds_its_library(fixtures, tmp_path, blood_bin, monkeypatch):
    """Regression: blood runs inside the package, so a relative -o once landed in the wrong
    place and every build was reported as failed although it had succeeded."""
    monkeypatch.chdir(tmp_path)
    rep = scan_file(fixtures / "c" / "with_main.c")
    pkg = PortPackage.prime(rep, "rel/port", "0.0.25")
    tc = Toolchain.find(blood_bin)
    built = tc.build_cdylib(pkg.root, pkg.root / "build", pkg.name)
    assert built.ok, built.output
    assert built.library is not None and built.library.is_absolute()
    assert built.library.exists()
    assert os.path.commonpath([built.library, tmp_path / "rel" / "port"]) == str(
        (tmp_path / "rel" / "port").resolve())
