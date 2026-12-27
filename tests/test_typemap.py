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
