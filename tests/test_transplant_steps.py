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
        ["clang", "-shared", "-fPIC", "-O1", "-ffp-contract=off", "-o", str(out),
         str(fixtures / "ports" / name)],
        check=True,
    )
    ctx["lib"] = out


@when(parsers.parse('I check "{name}"'))
def _check(ctx, name):
    fn = ctx["report"].function(name)
    cand = DylibCandidate(ctx["lib"], fn)
    ctx["verdict"] = check_function(fn, ctx["path"], cand, CheckConfig(seed=7, timeout=20))


@when(parsers.parse('I check "{name}" with a case timeout of {n:d} second'))
def _check_timeout(ctx, name, n):
    fn = ctx["report"].function(name)
    cand = DylibCandidate(ctx["lib"], fn, timeout=n)
    ctx["verdict"] = check_function(fn, ctx["path"], cand, CheckConfig(seed=7, timeout=n))


@when(parsers.parse('I check "{name}" restricted to "{param}" in {lo:d} to {hi:d}'))
def _check_domain(ctx, name, param, lo, hi):
    fn = ctx["report"].function(name)
    cfg = CheckConfig(seed=7, timeout=5, domains={name: {param: (lo, hi)}})
    ctx["domain"] = (fn, param, lo, hi, cfg)
    ctx["verdict"] = check_function(fn, ctx["path"], DylibCandidate(ctx["lib"], fn), cfg)


@then(parsers.parse('every generated input has "{param}" between {lo:d} and {hi:d}'))
def _in_domain(ctx, param, lo, hi):
    from crossmatch.bloodtransplant import generate_inputs

    fn, p, dlo, dhi, cfg = ctx["domain"]
    idx = [q.name for q in fn.params].index(param)
    cases = generate_inputs([q.ctype for q in fn.params], seed=cfg.seed, n_random=cfg.n_random,
                            ranges=[(dlo, dhi) if q.name == p else None for q in fn.params])
    assert cases
    assert all(lo <= c[idx] <= hi for c in cases)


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
