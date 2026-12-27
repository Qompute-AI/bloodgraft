from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.bloodtyping import scan_file
from crossmatch.vtypes import blood_type

scenarios("../features/shapes.feature")


@pytest.fixture
def ctx():
    return {}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@when("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@when(parsers.parse('I scan it with the shape "{spec}"'))
def _scan_shape(ctx, spec):
    key, value = spec.split("=", 1)
    ctx["report"] = scan_file(ctx["path"], shapes={key: value})


@then(parsers.parse('function "{name}" is portable'))
def _portable(ctx, name):
    fn = ctx["report"].function(name)
    assert fn.portable, [f"{b.code}: {b.detail}" for b in fn.blockers]


@then(parsers.parse('its Blood signature is "{sig}"'))
def _sig(ctx, sig):
    name = sig.split("(")[0].split()[-1]
    assert ctx["report"].function(name).blood_signature == sig


@then(parsers.parse('function "{name}" is blocked because "{code}"'))
def _blocked(ctx, name, code):
    fn = ctx["report"].function(name)
    assert not fn.portable
    assert code in [b.code for b in fn.blockers], [b.code for b in fn.blockers]


def _param(ctx, fn, name):
    return next(p for p in ctx["report"].function(fn).params if p.name == name)


@then(parsers.parse('parameter "{p}" of "{fn}" is a buffer of length "{length}"'))
def _buf_len(ctx, p, fn, length):
    s = _param(ctx, fn, p).shape
    assert (s.kind, s.length) == ("buffer", length)


@then(parsers.parse('parameter "{p}" of "{fn}" is a buffer of fixed length {n:d}'))
def _buf_fixed(ctx, p, fn, n):
    s = _param(ctx, fn, p).shape
    assert (s.kind, s.fixed) == ("buffer", n)


@then(parsers.parse('parameter "{p}" of "{fn}" is a NUL-terminated string'))
def _cstring(ctx, p, fn):
    assert _param(ctx, fn, p).shape.kind == "cstring"


def _struct(ctx, name):
    rep = ctx["report"]
    if name == "Globals":
        return rep.globals_t
    return next(s for s in rep.structs if s.name == name)


@then(parsers.parse('the Blood struct "{name}" has fields "{fields}"'))
def _fields(ctx, name, fields):
    st = _struct(ctx, name)
    assert ", ".join(f"{f.blood_name}: {blood_type(f.type)}" for f in st.fields) == fields


@then(parsers.parse('"{name}" is a Blood constant of type "{t}"'))
def _table(ctx, name, t):
    assert blood_type(ctx["report"].tables[name][0]) == t


@then(parsers.parse('function "{fn}" reads the constant "{name}"'))
def _reads_table(ctx, fn, name):
    assert name in ctx["report"].function(fn).tables
