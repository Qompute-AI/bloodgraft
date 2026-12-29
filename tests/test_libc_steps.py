from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, RuleDrafter
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/libc.feature")


@pytest.fixture
def ctx(tmp_path):
    return {"tmp": tmp_path}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@when("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@then(parsers.parse('function "{name}" is portable'))
def _portable(ctx, name):
    fn = ctx["report"].function(name)
    assert fn.portable, [f"{b.code}: {b.detail}" for b in fn.blockers]


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / "port", "0.0.25")


@when("I graft every function by rule and verify against C")
def _graft(ctx, blood_bin):
    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"],
                  CheckConfig(seed=4, timeout=2, n_random=120), report=ctx["report"])
    ctx["outcomes"] = graft_all(ctx["report"], ctx["pkg"], RuleDrafter(), judge, max_attempts=1)


@then(parsers.parse('every portable function is "{status}"'))
def _every(ctx, status):
    wrong = {}
    for fn in ctx["report"].portable():
        if ctx["pkg"].status(fn.name) != status:
            o = ctx["outcomes"].get(fn.name)
            wrong[fn.name] = [(a.stage, a.feedback[:500]) for a in o.attempts] if o else "skipped"
    assert not wrong, wrong
