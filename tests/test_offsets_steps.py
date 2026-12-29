from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, RuleDrafter, draft_function
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/offsets.feature")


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
    assert fn.portable, [f"{b.code}: {b.detail}" for b in fn.blockers]
    return draft_function(fn, {f.name: f for f in rep.functions}, rep.structs)


@then(parsers.parse('function "{name}" is drafted by rule'))
def _drafted(ctx, name):
    d = _draft(ctx, name)
    assert d.body is not None, d.reason


@then(parsers.parse('function "{name}" is not drafted because of "{why}"'))
def _refused(ctx, name, why):
    d = _draft(ctx, name)
    assert d.body is None and why in d.reason, d


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / "port", "0.0.25")


@when("I graft every function by rule and verify against C")
def _graft(ctx, blood_bin):
    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"],
                  CheckConfig(seed=4, timeout=2, n_random=120), report=ctx["report"])
    ctx["outcomes"] = graft_all(ctx["report"], ctx["pkg"], RuleDrafter(), judge, max_attempts=1)


@then(parsers.parse('every function drafted by rule is "{status}"'))
def _every(ctx, status):
    wrong = {}
    for fn in ctx["report"].portable():
        if fn.name == "cast_bytes":
            continue
        if ctx["pkg"].status(fn.name) != status:
            o = ctx["outcomes"].get(fn.name)
            wrong[fn.name] = [(a.stage, a.feedback[:600]) for a in o.attempts] if o else "skipped"
    assert not wrong, wrong
