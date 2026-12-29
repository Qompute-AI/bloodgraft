from __future__ import annotations

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, RuleDrafter
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/cross_file.feature")


@pytest.fixture
def ctx(tmp_path):
    return {"tmp": tmp_path}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name
    ctx["links"] = ()


@when("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@when(parsers.parse('I scan it linked with "{other}"'))
def _scan_linked(ctx, fixtures, other):
    ctx["links"] = (fixtures / "c" / other,)
    ctx["report"] = scan_file(ctx["path"], link=ctx["links"])


@then(parsers.parse('function "{name}" is portable'))
def _portable(ctx, name):
    fn = ctx["report"].function(name)
    assert fn.portable, [f"{b.code}: {b.detail}" for b in fn.blockers]


@then(parsers.parse('function "{name}" is blocked with "{code}"'))
def _blocked(ctx, name, code):
    fn = ctx["report"].function(name)
    assert code in [b.code for b in fn.blockers], [f"{b.code}: {b.detail}" for b in fn.blockers]


@then(parsers.parse('function "{name}" is imported from "{file}"'))
def _imported(ctx, name, file):
    fn = ctx["report"].function(name)
    assert Path(fn.file).name == file
    assert Path(fn.file).resolve() != Path(ctx["report"].path).resolve()
    assert fn.portable, [f"{b.code}: {b.detail}" for b in fn.blockers]


@then(parsers.parse('function "{name}" is not imported'))
def _not_imported(ctx, name):
    assert name not in [f.name for f in ctx["report"].functions]


@when("I prime a port package")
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
