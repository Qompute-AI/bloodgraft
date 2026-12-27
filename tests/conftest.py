from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def find_blood() -> str | None:
    """Locate the Blood compiler: $BLOOD, the project-local toolchain, then PATH."""
    env = os.environ.get("BLOOD")
    if env and Path(env).is_file():
        return env
    local = ROOT / ".toolchain" / "blood"
    if local.is_file():
        return str(local)
    return shutil.which("blood")


BLOOD = find_blood()


def pytest_collection_modifyitems(config, items):
    if BLOOD:
        return
    skip = pytest.mark.skip(reason="Blood toolchain not found (set $BLOOD or run `make toolchain`)")
    for item in items:
        if "blood" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture(scope="session")
def blood_bin() -> str:
    assert BLOOD
    return BLOOD
