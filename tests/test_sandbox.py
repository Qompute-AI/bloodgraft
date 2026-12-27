from __future__ import annotations

import shutil
import subprocess

import pytest

from crossmatch.bloodtransplant.oracle import _SANDBOX_PROFILE


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="no sandbox-exec")
def test_sandbox_allows_the_work_directory_and_nothing_else(tmp_path):
    """Regression: two filters on one SBPL deny rule are OR'ed, which once denied every write."""
    work = (tmp_path / "work").resolve()
    work.mkdir()
    outside = (tmp_path / "outside.txt").resolve()
    prof = work / "p.sb"
    prof.write_text(_SANDBOX_PROFILE.format(work=str(work)))
    inside = subprocess.run(
        ["sandbox-exec", "-f", str(prof), "/bin/sh", "-c", f"echo hi > '{work}/ok.txt'"],
        capture_output=True,
    )
    denied = subprocess.run(
        ["sandbox-exec", "-f", str(prof), "/bin/sh", "-c", f"echo hi > '{outside}'"],
        capture_output=True,
    )
    assert inside.returncode == 0
    assert (work / "ok.txt").exists()
    assert denied.returncode != 0
    assert not outside.exists()
