from __future__ import annotations

from crossmatch.bloodtransplant.codec import Case, FnSpec, state_changed
from crossmatch.bloodtransplant.oracle import Oracle
from crossmatch.bloodtyping import scan_file


def test_resetting_a_struct_changes_state_even_though_every_result_is_the_same(fixtures):
    """Regression: `reset_pair` always leaves zeros, so all observations were equal and the
    check called it unproven. A port that did nothing would differ on non-zero inputs."""
    rep = scan_file(fixtures / "c" / "libc.c")
    fn = rep.function("reset_pair")
    spec = FnSpec.of(fn)
    case = Case(({"a": 3, "b": -4},))
    obs = Oracle(fn, fixtures / "c" / "libc.c").run([case])[0].observation
    assert state_changed(spec, case, obs)
    zero = Case(({"a": 0, "b": 0},))
    obs0 = Oracle(fn, fixtures / "c" / "libc.c").run([zero])[0].observation
    assert not state_changed(spec, zero, obs0)


def test_a_function_that_changes_nothing_and_returns_a_constant_stays_unproven(fixtures):
    rep = scan_file(fixtures / "c" / "ub.c")
    fn = rep.function("always_seven")
    spec = FnSpec.of(fn)
    case = Case((5,))
    obs = Oracle(fn, fixtures / "c" / "ub.c").run([case])[0].observation
    assert not state_changed(spec, case, obs)


def test_the_oracle_returns_the_shipped_libc_values_for_comparisons(tmp_path):
    """Regression: ASan replaces strcmp with a version that returns -1 or 1, where the
    system library returns the byte difference. The oracle must use the system library."""
    src = tmp_path / "cmp.c"
    src.write_text(
        "#include <string.h>\n"
        "int c(const char *a, const char *b) { return strcmp(a, b); }\n"
        "int m(const unsigned char *a, const unsigned char *b, unsigned long n)"
        " { return memcmp(a, b, n); }\n"
    )
    rep = scan_file(src)
    res = Oracle(rep.function("c"), src).run([Case(([97, 98], [97, 120]))])
    assert res[0].value not in (-1, 1), res[0].value
    assert res[0].value == 98 - 120
    res = Oracle(rep.function("m"), src).run([Case(([1, 2], [1, 9], 2))])
    assert res[0].value == 2 - 9
