from __future__ import annotations

from crossmatch.bloodgraft import draft_function
from crossmatch.bloodtyping import scan_file


def test_enumerator_values_written_as_expressions_are_exact(tmp_path):
    """Regression: `1u << 2` is folded inside an implicit cast, and the scanner read it as
    the previous value plus one (3 instead of 4). The oracle caught the port disagreeing."""
    src = tmp_path / "flags.c"
    src.write_text(
        "enum flag { F_A = 1u << 0, F_B = 1u << 1, F_C = 1u << 2, F_D = (int)sizeof(long),\n"
        "            F_E, F_NEG = -3 };\n"
        "unsigned pick(int x) {\n"
        "    unsigned f = 0;\n"
        "    if (x & 1) f |= F_A;\n"
        "    if (x & 2) f |= F_B;\n"
        "    if (x & 4) f |= F_C;\n"
        "    return f + F_D + F_E + (unsigned)F_NEG;\n"
        "}\n"
    )
    fn = scan_file(src).function("pick")
    assert dict((n, v) for n, _t, v in fn.constants) == {
        "F_A": 1, "F_B": 2, "F_C": 4, "F_D": 8, "F_E": 9, "F_NEG": -3}
    body = draft_function(fn).body
    assert "4i32" in body
