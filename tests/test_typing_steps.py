from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.bloodtyping import scan_file

scenarios("../features/typing.feature")


@pytest.fixture
def ctx():
    return {}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@when("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@then(parsers.parse('function "{name}" is portable'))
def _portable(ctx, name):
    fn = ctx["report"].function(name)
    assert fn.portable, f"{name} blocked: {[b.code for b in fn.blockers]}"


@then(parsers.parse('its Blood signature is "{sig}"'))
def _sig(ctx, sig):
    name = sig.split("(")[0].split()[-1]
    assert ctx["report"].function(name).blood_signature == sig


@then(parsers.parse('function "{name}" is blocked because "{code}"'))
def _blocked(ctx, name, code):
    fn = ctx["report"].function(name)
    assert not fn.portable
    assert code in [b.code for b in fn.blockers], [b.code for b in fn.blockers]


@then(parsers.parse('"{a}" is ported before "{b}"'))
def _order(ctx, a, b):
    order = [n for layer in ctx["report"].graph.layers() for n in layer]
    assert order.index(a) < order.index(b)


@then(parsers.parse('"{caller}" calls "{a}" and "{b}"'))
def _calls(ctx, caller, a, b):
    assert {a, b} <= set(ctx["report"].graph.callees(caller))


@then(parsers.parse('"{name}" is recursive'))
def _recursive(ctx, name):
    assert name in ctx["report"].graph.recursive()


@then(parsers.parse('function "{name}" is internal'))
def _internal(ctx, name):
    assert ctx["report"].function(name).internal


@then(parsers.parse('function "{name}" is not internal'))
def _not_internal(ctx, name):
    assert not ctx["report"].function(name).internal


@then(parsers.parse('no function named "{a}" or "{b}" is reported'))
def _no_header_fns(ctx, a, b):
    names = {f.name for f in ctx["report"].functions}
    assert a not in names
    assert b not in names
