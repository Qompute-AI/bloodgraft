"""Regression: a struct that points to itself sent the type resolver into endless recursion,
which failed the scan of the whole file."""
from __future__ import annotations

from crossmatch.bloodtyping import scan_file


def test_self_referential_structs_are_blocked_not_endless(fixtures):
    rep = scan_file(fixtures / "c" / "self_ref.c")
    assert rep.function("plain").portable
    for name in ("head_value", "local_node", "local_tree"):
        assert name in [f.name for f in rep.functions]
    codes = {b.code for b in rep.function("head_value").blockers}
    assert codes & {"pointer-field", "pointer-param"}, codes
