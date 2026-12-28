from __future__ import annotations

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import (
    Judge,
    PortPackage,
    RuleDrafter,
    ScriptedDrafter,
    draft_function,
    run_loop,
)
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/graft.feature")


@pytest.fixture
def ctx():
    return {}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@given("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@when(parsers.parse('I draft "{name}" by rule'))
def _draft(ctx, name):
    ctx["draft"] = draft_function(ctx["report"].function(name))


@then("the draft succeeds")
def _draft_ok(ctx):
    assert ctx["draft"].ok, ctx["draft"].reason


@then(parsers.parse('the draft contains "{text}"'))
def _draft_contains(ctx, text):
    assert text in ctx["draft"].body


@then(parsers.parse('the draft fails because "{text}"'))
def _draft_fails(ctx, text):
    assert not ctx["draft"].ok
    assert text in ctx["draft"].reason


@when("I prime a port package")
def _prime(ctx, tmp_path):
    ctx["root"] = tmp_path / "port"
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["root"], "0.0.25")


@when("I prime the same package again")
def _prime_again(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["root"], "0.0.25")


@when(parsers.parse('I write the body "{body}" for "{name}" as "{status}"'))
def _write_body(ctx, body, name, status):
    ctx["pkg"].write_function(ctx["report"].function(name), body, status)
    ctx["pkg"].save()


@then(parsers.parse('the package has a file for "{name}"'))
def _has_file(ctx, name):
    assert ctx["pkg"].file_for(name).exists()


@then(parsers.parse('the package has no file for "{name}"'))
def _no_file(ctx, name):
    assert not ctx["pkg"].file_for(name).exists()


@then(parsers.parse('the status of "{name}" is "{status}"'))
def _status(ctx, name, status):
    assert ctx["pkg"].status(name) == status


@then(parsers.parse('the file for "{name}" contains "{text}"'))
def _file_contains(ctx, name, text):
    assert text in ctx["pkg"].file_for(name).read_text()


@then(parsers.parse('the file for "{name}" does not contain "{text}"'))
def _file_lacks(ctx, name, text):
    assert text not in ctx["pkg"].file_for(name).read_text()


@then(parsers.parse('the body of "{name}" is "{body}"'))
def _body(ctx, name, body):
    assert ctx["pkg"].body(name) == body


@then("the manifest records the source hash")
def _manifest(ctx):
    assert ctx["pkg"].manifest["source"]["sha256"] == ctx["report"].sha256


# -- scenarios that need the Blood toolchain ---------------------------------------------------


def _judge(ctx, blood_bin):
    tc = Toolchain.find(blood_bin)
    assert tc is not None
    cfg = CheckConfig(seed=3, timeout=2, domains={"fib": {"n": (0, 25)}})
    return Judge(tc, ctx["pkg"], ctx["path"], cfg)


@when("I graft every function by rule and verify against C")
def _graft_all(ctx, blood_bin):
    ctx["outcomes"] = graft_all(
        ctx["report"], ctx["pkg"], RuleDrafter(), _judge(ctx, blood_bin), max_attempts=1
    )


@when(parsers.parse('I run the loop for "{name}" with these answers'))
def _loop(ctx, blood_bin, name, datatable):
    answers = [row[0] for row in datatable[1:]]
    drafter = ScriptedDrafter(answers)
    ctx["drafter"] = drafter
    fn = ctx["report"].function(name)
    ctx["outcome"] = run_loop(fn, ctx["pkg"], drafter, _judge(ctx, blood_bin), max_attempts=4)


@then(parsers.parse('the loop ends "{status}" after {n:d} attempts'))
def _loop_end(ctx, status, n):
    o = ctx["outcome"]
    assert o.status == status, [(a.stage, a.feedback) for a in o.attempts]
    assert len(o.attempts) == n


@then(parsers.parse('the second request mentions "{text}"'))
def _second_request(ctx, text):
    req = ctx["drafter"].requests[1]
    assert text in req.user_message()
