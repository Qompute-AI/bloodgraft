from __future__ import annotations

import re

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, ScriptedDrafter, run_loop
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file

scenarios("../features/memory.feature")


def _bodies(fixtures) -> dict[str, str]:
    text = (fixtures / "ports" / "mem_bodies.txt").read_text()
    out = {}
    for block in re.split(r"^== ", text, flags=re.M)[1:]:
        head, _, body = block.partition("\n")
        out[head.strip()] = body.rstrip("\n")
    return out


@pytest.fixture
def ctx(tmp_path, fixtures):
    return {"tmp": tmp_path, "bodies": _bodies(fixtures)}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@given("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / "port", "0.0.25")


def _graft(ctx, blood_bin, name, key):
    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"],
                  CheckConfig(seed=5, timeout=2, n_random=120), report=ctx["report"])
    drafter = ScriptedDrafter([ctx["bodies"][key]])
    ctx["outcome"] = run_loop(ctx["report"].function(name), ctx["pkg"], drafter, judge,
                              max_attempts=1)


@when(parsers.parse('I graft the hand-written body of "{name}"'))
def _graft_good(ctx, blood_bin, name):
    _graft(ctx, blood_bin, name, name)


@when(parsers.parse('I graft the wrong body of "{name}"'))
def _graft_wrong(ctx, blood_bin, name):
    _graft(ctx, blood_bin, name, f"WRONG {name}")


@when("I graft every function by rule and verify against C")
def _graft_rules(ctx, blood_bin):
    from crossmatch.bloodgraft import RuleDrafter
    from crossmatch.bloodgraft.pipeline import graft_all

    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"],
                  CheckConfig(seed=5, timeout=2, n_random=120), report=ctx["report"])
    ctx["outcomes"] = graft_all(ctx["report"], ctx["pkg"], RuleDrafter(), judge, max_attempts=1)


@then(parsers.parse('every portable function is "{status}"'))
def _every(ctx, status):
    wrong = {}
    for fn in ctx["report"].portable():
        if ctx["pkg"].status(fn.name) != status:
            o = ctx["outcomes"].get(fn.name)
            wrong[fn.name] = [(a.stage, a.feedback[:400]) for a in o.attempts] if o else "skipped"
    assert not wrong, wrong


@then(parsers.parse('the loop ends "{status}"'))
def _ends(ctx, status):
    o = ctx["outcome"]
    assert o.status == status, [(a.stage, a.feedback[:600]) for a in o.attempts]


@then(parsers.parse('the rejection points at "{part}"'))
def _points(ctx, part):
    a = ctx["outcome"].attempts[-1]
    assert a.stage == "check", (a.stage, a.feedback)
    cex = a.verdict["counterexample"]
    assert cex["at"] == part, cex
