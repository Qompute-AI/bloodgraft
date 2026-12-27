from __future__ import annotations

import subprocess

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.bloodtransplant import CheckConfig, DylibCandidate, check_function
from crossmatch.bloodtyping import scan_file

scenarios("../features/transplant.feature")


@pytest.fixture
def ctx():
    return {}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name
    ctx["report"] = scan_file(ctx["path"])


@given(parsers.parse('the port library "{name}"'))
def _port(ctx, fixtures, tmp_path, name):
    out = tmp_path / (name.replace(".c", "") + ".dylib")
    subprocess.run(
        ["clang", "-shared", "-fPIC", "-O1", "-ffp-contract=off", "-o", str(out), str(fixtures / "ports" / name)],
        check=True,
    )
    ctx["lib"] = out


@when(parsers.parse('I check "{name}"'))
def _check(ctx, name):
    fn = ctx["report"].function(name)
    cand = DylibCandidate(ctx["lib"], fn)
    ctx["verdict"] = check_function(fn, ctx["path"], cand, CheckConfig(seed=7, timeout=20))


@then(parsers.parse('the verdict is "{status}"'))
def _verdict(ctx, status):
    v = ctx["verdict"]
    assert v.status == status, v.to_dict()


@then(parsers.parse("at least {n:d} inputs were usable"))
def _usable(ctx, n):
    assert ctx["verdict"].usable >= n


@then(parsers.parse('the counterexample is "{text}"'))
def _cex(ctx, text):
    assert ctx["verdict"].counterexample.render() == text


@then("some inputs were skipped as undefined behavior")
def _ub(ctx):
    assert ctx["verdict"].ub_skipped > 0


@then(parsers.parse('the reason mentions "{text}"'))
def _reason(ctx, text):
    v = ctx["verdict"]
    blob = v.reason + " " + (v.counterexample.render() if v.counterexample else "")
    assert text in blob, v.to_dict()
