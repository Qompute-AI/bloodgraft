from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, RuleDrafter, draft_function
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/effects.feature")


@pytest.fixture
def ctx(tmp_path):
    return {"tmp": tmp_path}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@when("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


def _draft(ctx, name):
    rep = ctx["report"]
    fn = rep.function(name)
    return draft_function(fn, {c: rep.function(c) for c in fn.calls}, rep.structs)


@then(parsers.parse('the rules draft "{name}"'))
def _drafts(ctx, name):
    d = _draft(ctx, name)
    assert d.ok, d.reason


@then(parsers.parse('the rules leave "{name}" because "{why}"'))
def _leaves(ctx, name, why):
    d = _draft(ctx, name)
    assert not d.ok
    assert why in d.reason, d.reason


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / "port", "0.0.25")


@when("I graft every function by rule and verify against C")
def _graft(ctx, blood_bin):
    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"],
                  CheckConfig(seed=6, timeout=2, n_random=150), report=ctx["report"])
    ctx["outcomes"] = graft_all(ctx["report"], ctx["pkg"], RuleDrafter(), judge, max_attempts=1)


@then(parsers.parse('"{a}", "{b}", "{c}" and "{d}" are verified'))
def _verified(ctx, a, b, c, d):
    wrong = {}
    for name in (a, b, c, d):
        if ctx["pkg"].status(name) != "verified":
            o = ctx["outcomes"].get(name)
            wrong[name] = [(t.stage, t.feedback[:500]) for t in o.attempts] if o else "skipped"
    assert not wrong, wrong
