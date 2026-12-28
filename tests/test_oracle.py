from __future__ import annotations

import math
import struct

import pytest
from hypothesis import given
from hypothesis import strategies as st

from crossmatch.bloodtransplant.inputs import edge_values, generate_inputs
from crossmatch.bloodtransplant.oracle import Oracle
from crossmatch.bloodtransplant.values import decode, encode, same
from crossmatch.bloodtyping import scan_file
from crossmatch.model import parse_ctype

I32 = parse_ctype("int")
U8 = parse_ctype("unsigned char")
F32 = parse_ctype("float")
F64 = parse_ctype("double")
BOOL = parse_ctype("_Bool")


def test_integer_edges_cover_boundaries():
    e = set(edge_values(I32))
    assert {0, 1, -1, 2**31 - 1, -(2**31), 2**31 - 2, -(2**31) + 1} <= e


def test_unsigned_edges_have_no_negatives():
    e = set(edge_values(U8))
    assert min(e) == 0
    assert max(e) == 255
    assert {0, 1, 127, 128, 254, 255} <= e


def test_float_edges_include_the_hard_cases():
    e = edge_values(F64)
    assert any(math.isnan(x) for x in e)
    assert any(math.isinf(x) and x > 0 for x in e)
    assert any(x == 0 and math.copysign(1, x) < 0 for x in e)


def test_float32_inputs_are_representable_in_float32():
    for x in edge_values(F32):
        if math.isfinite(x):
            assert struct.unpack("f", struct.pack("f", x))[0] == x


def test_generation_is_deterministic_and_seed_sensitive():
    a = generate_inputs([I32, I32], seed=3, n_random=50)
    b = generate_inputs([I32, I32], seed=3, n_random=50)
    c = generate_inputs([I32, I32], seed=4, n_random=50)
    assert a == b
    assert a != c


def test_generation_has_edge_cases_first_and_ties():
    cases = generate_inputs([I32, I32], seed=1, n_random=300)
    assert (0, 0) in cases[:50]
    assert any(a == b for a, b in cases[100:])
    assert len(cases) == len(set(cases))


def test_zero_parameter_functions_get_one_case():
    assert generate_inputs([], seed=0, n_random=100) == [()]


@given(st.integers(-(2**63), 2**63 - 1))
def test_int_encoding_roundtrips(n):
    t = parse_ctype("long")
    assert decode(t, encode(t, n)) == n


@given(st.floats(allow_nan=False, allow_infinity=True, width=64))
def test_double_encoding_roundtrips_bit_exactly(x):
    out = decode(F64, encode(F64, x))
    assert struct.pack("d", out) == struct.pack("d", x)


def test_nan_equals_nan_but_signed_zero_differs():
    assert same(F64, float("nan"), -float("nan"))
    assert not same(F64, 0.0, -0.0)
    assert same(BOOL, True, True)


@pytest.fixture(scope="module")
def ub_report(fixtures):
    return scan_file(fixtures / "c" / "ub.c")


@pytest.fixture(scope="module")
def arith_report(fixtures):
    return scan_file(fixtures / "c" / "arith.c")


def test_oracle_marks_signed_overflow_as_ub(fixtures, ub_report):
    fn = ub_report.function("neg32")
    res = Oracle(fn, fixtures / "c" / "ub.c").run([(5,), (-(2**31),), (0,)])
    assert [r.status for r in res] == ["ok", "ub", "ok"]
    assert res[0].value == -5


def test_oracle_marks_shift_and_division_ub(fixtures, arith_report):
    shl = Oracle(arith_report.function("shl32"), fixtures / "c" / "arith.c")
    assert [r.status for r in shl.run([(1, 3), (1, 32), (1, 99)])] == ["ok", "ub", "ub"]
    div = Oracle(arith_report.function("div32"), fixtures / "c" / "arith.c")
    assert [r.status for r in div.run([(7, 2), (1, 0), (-(2**31), -1)])] == ["ok", "ub", "ub"]


def test_oracle_marks_float_to_int_overflow_as_ub(fixtures, ub_report):
    fn = ub_report.function("to_int")
    res = Oracle(fn, fixtures / "c" / "ub.c").run([(1.5,), (1e300,), (float("nan"),)])
    assert [r.status for r in res] == ["ok", "ub", "ub"]
    assert res[0].value == 1


def test_oracle_reports_array_bounds_as_ub(fixtures, ub_report):
    fn = ub_report.function("oob_local")
    res = Oracle(fn, fixtures / "c" / "ub.c").run([(1,), (9,), (2,)])
    assert [r.status for r in res] == ["ok", "ub", "ok"]
    assert [r.value for r in res if r.status == "ok"] == [2, 3]


def test_oracle_survives_an_asan_abort_and_keeps_going(fixtures, ub_report):
    fn = ub_report.function("oob_heap")
    res = Oracle(fn, fixtures / "c" / "ub.c").run([(1,), (9,), (2,)])
    assert [r.status for r in res] == ["ok", "crash", "ok"]
    assert "AddressSanitizer" in res[1].detail
    assert [r.value for r in res if r.status == "ok"] == [2, 3]


def test_a_second_ub_at_the_same_line_is_still_reported(fixtures, arith_report):
    """UBSan in recover mode reports each source location once; the oracle must not."""
    fn = arith_report.function("shl32")
    res = Oracle(fn, fixtures / "c" / "arith.c").run([(1, 40), (1, 41), (1, 42), (1, 3)])
    assert [r.status for r in res] == ["ub", "ub", "ub", "ok"]


def test_oracle_times_out_a_hang_and_keeps_going(fixtures, ub_report):
    fn = ub_report.function("spin")
    res = Oracle(fn, fixtures / "c" / "ub.c", timeout=2).run([(0,), (1,), (0,)])
    assert [r.status for r in res] == ["ok", "hang", "ok"]


def test_values_stay_aligned_with_inputs_when_children_abort(fixtures, arith_report):
    """Regression: a child that exits through exit() once rewound the shared stdin offset,
    so the parent re-read cases and attributed answers to the wrong inputs."""
    cases = [(a, b) for a in (-7, 0, 9, 100, 65538) for b in (-3, 0, 1, 2, 7)] * 8
    fn = arith_report.function("div32")
    res = Oracle(fn, fixtures / "c" / "arith.c").run(cases)
    assert len(res) == len(cases)
    for (a, b), r in zip(cases, res, strict=True):
        if b == 0:
            assert r.status == "ub"
        else:
            assert r.status == "ok"
            assert r.value == int(a / b)


def test_oracle_handles_a_source_that_defines_main(fixtures):
    rep = scan_file(fixtures / "c" / "with_main.c")
    fn = rep.function("triple")
    res = Oracle(fn, fixtures / "c" / "with_main.c").run([(4,)])
    assert res[0].value == 12


def test_oracle_can_call_static_functions(fixtures, arith_report):
    fn = arith_report.function("helper_sq")
    res = Oracle(fn, fixtures / "c" / "arith.c").run([(5,)])
    assert res[0].value == 25


def test_float_tolerance_is_counted_in_ulps_not_decimals():
    one = 1.0
    bits = struct.unpack("<Q", struct.pack("<d", one))[0]
    nxt = struct.unpack("<d", struct.pack("<Q", bits + 1))[0]
    assert not same(F64, one, nxt)
    assert same(F64, one, nxt, ulps=1)
    assert not same(F64, one, 1.0 + 1e-9, ulps=1)
    assert not same(F64, 0.0, 1e-300, ulps=1)
    assert same(F64, -0.0, 0.0, ulps=1)


def test_oracle_links_files_that_use_symbols_from_other_files(fixtures):
    """Regression: a file that calls functions defined elsewhere could not be linked, so no
    function in it could be checked, even ones that never call out."""
    rep = scan_file(fixtures / "c" / "links_elsewhere.c")
    assert not rep.function("uses_other_file").portable
    fn = rep.function("self_contained")
    res = Oracle(fn, fixtures / "c" / "links_elsewhere.c").run([(5, 2), (2, 9)])
    assert [r.value for r in res] == [3, 7]
