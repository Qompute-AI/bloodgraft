from __future__ import annotations

from crossmatch.bloodtransplant.codec import Case
from crossmatch.bloodtransplant.oracle import Oracle
from crossmatch.bloodtyping import scan_file


def test_reading_past_an_empty_buffer_is_not_defined(tmp_path):
    """Regression: ASan allocates one byte for malloc(0), so reading element 0 of an empty
    buffer looked defined, and a correct Blood port that trapped there was rejected."""
    src = tmp_path / "peek.c"
    src.write_text(
        "#include <stddef.h>\n#include <stdint.h>\n"
        "int peek(const uint8_t *p, size_t n) { return n < 8 && (p[0] & 0x80) ? -1 : (int)n; }\n"
        "size_t slen(const char *s) { size_t k = 0; while (s[k]) k++; return s[k + 1]; }\n"
    )
    rep = scan_file(src)
    res = Oracle(rep.function("peek"), src).run([Case(([], 0)), Case(([0x80], 1)),
                                                 Case(([1, 2], 2))])
    assert [r.status for r in res] == ["crash", "ok", "ok"]
    assert "poison" in res[0].detail
    assert [r.value for r in res[1:]] == [-1, 2]
    over = Oracle(rep.function("slen"), src).run([Case(([97, 98],))])
    assert over[0].status == "crash"


def test_a_const_enum_local_has_the_enum_integer_type(fixtures, tmp_path):
    from crossmatch.bloodgraft import draft_function

    src = tmp_path / "e.c"
    src.write_text(
        "typedef enum { A = 0, B = 1 } st_t;\n"
        "int pick(int x) { const st_t s = x > 0 ? B : A; return (int)s; }\n"
    )
    d = draft_function(scan_file(src).function("pick"))
    assert d.ok, d.reason
    assert "let s: u32" in d.body
