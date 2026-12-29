from __future__ import annotations

import pytest

from crossmatch.bloodtyping import scan_file


@pytest.fixture(scope="module")
def report(fixtures):
    return scan_file(fixtures / "c" / "extents.c")


def _shape(report, fn, param):
    return next(p for p in report.function(fn).params if p.name == param).shape


@pytest.mark.parametrize(
    ("fn", "param", "fixed"),
    [
        ("fill_tokens", "out", 8),  # a literal
        ("sum_tokens", "in", 8),  # a macro
        ("dot4", "a", 4),  # an enum constant
        ("dot4", "b", 4),  # sizeof(int)
        ("lane_sum", "ls", 4),  # structs
    ],
)
def test_the_declared_size_is_the_extent(report, fn, param, fixed):
    s = _shape(report, fn, param)
    assert (s.kind, s.fixed, s.length) == ("buffer", fixed, None)
    assert report.function(fn).portable


def test_a_length_parameter_wins_over_the_declared_size(report):
    s = _shape(report, "count_zero", "buf")
    assert (s.kind, s.length, s.fixed) == ("buffer", "n", None)


def test_a_pointer_without_any_size_is_still_blocked(report):
    fn = report.function("first_of")
    assert not fn.portable
    assert "pointer-length-unknown" in [b.code for b in fn.blockers]


def test_signatures_use_slices(report):
    assert report.function("fill_tokens").blood_signature == (
        "fn fill_tokens(mut out: [u8], v: u8)")
    assert report.function("lane_sum").blood_signature == "fn lane_sum(ls: [Lane]) -> i32"
