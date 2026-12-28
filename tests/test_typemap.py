from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from crossmatch.model import parse_ctype


@pytest.mark.parametrize(
    ("text", "blood"),
    [
        ("int", "i32"),
        ("unsigned int", "u32"),
        ("unsigned", "u32"),
        ("long", "i64"),
        ("long int", "i64"),
        ("unsigned long", "u64"),
        ("long unsigned int", "u64"),
        ("long long", "i64"),
        ("unsigned long long", "u64"),
        ("short", "i16"),
        ("unsigned short", "u16"),
        ("signed char", "i8"),
        ("unsigned char", "u8"),
        ("_Bool", "bool"),
        ("float", "f32"),
        ("double", "f64"),
        ("const int", "i32"),
    ],
)
def test_scalar_names(text, blood):
    assert parse_ctype(text).blood == blood


def test_typedef_uses_desugared_name():
    assert parse_ctype("uint32_t", "unsigned int").blood == "u32"
    assert parse_ctype("size_t", "unsigned long").blood == "u64"


@pytest.mark.parametrize("text", ["int *", "const char *", "void *", "int (*)(int)"])
def test_pointers_have_no_blood_type(text):
    t = parse_ctype(text)
    assert t.kind == "pointer"
    assert t.blood is None


def test_void_records_and_wide_types_are_not_scalar():
    assert parse_ctype("void").kind == "void"
    assert parse_ctype("struct point").kind == "record"
    assert parse_ctype("__int128").blood is None
    assert parse_ctype("long double").blood is None


def test_plain_char_is_flagged_not_guessed():
    t = parse_ctype("char")
    assert t.plain_char
    assert t.blood == "i8"


def test_volatile_is_flagged():
    assert parse_ctype("volatile int").volatile


@given(
    st.sampled_from(["int", "unsigned int", "long", "unsigned char", "short", "float", "double"]),
    st.booleans(),
)
def test_const_never_changes_the_blood_type(text, const):
    base = parse_ctype(text)
    other = parse_ctype(("const " + text) if const else text)
    assert base.blood == other.blood


def test_only_literal_const_integers_can_be_inlined(tmp_path):
    from crossmatch.bloodtyping import scan_file

    src = tmp_path / "c.c"
    src.write_text(
        "static const int A = -3;\nconst unsigned B = 7u;\nint g = 4;\n"
        "const int C = 2 * 3;\nint fa(int x) { return x + A; }\n"
        "unsigned fb(unsigned x) { return x + B; }\nint fg(int x) { return x + g; }\n"
        "int fc(int x) { return x + C; }\n"
    )
    rep = scan_file(src)
    assert rep.function("fa").constants == (("A", "i32", -3),)
    assert rep.function("fb").constants == (("B", "u32", 7),)
    assert rep.function("fg").needs_globals  # a mutable global is state, passed as Globals
    assert "global-state" in [b.code for b in rep.function("fc").blockers]


def test_a_typedef_of_a_forward_declared_struct_resolves_to_its_definition(tmp_path):
    """Regression: clang gives the typedef the forward declaration's id, not the definition's."""
    from crossmatch.bloodtyping import scan_file

    src = tmp_path / "fwd.c"
    src.write_text(
        "typedef struct foo foo_t;\nstruct foo { int x; int y; };\n"
        "typedef struct opaque opaque_t;\n"
        "int sum(const foo_t *f) { return f->x + f->y; }\n"
        "int use(opaque_t *o) { return o != 0; }\n"
    )
    rep = scan_file(src)
    fn = rep.function("sum")
    assert fn.portable
    assert fn.blood_signature == "fn sum(f: FooT) -> i32"
    assert not rep.function("use").portable
