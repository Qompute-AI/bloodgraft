from __future__ import annotations

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import Toolchain
from crossmatch.bloodgraft import (
    PRIMER,
    DraftRequest,
    Judge,
    PortPackage,
    ScriptedDrafter,
    run_loop,
)
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtyping import scan_file
from crossmatch.corpus import write_corpus

scenarios("../features/corpus.feature")


@pytest.fixture
def ctx(tmp_path):
    return {"tmp": tmp_path, "outcomes": []}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@given("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / "port", "0.0.25")


@given(parsers.parse('"{name}" has the verified body "{body}"'))
def _verified(ctx, name, body):
    ctx["pkg"].write_function(ctx["report"].function(name), body, "verified")
    ctx["pkg"].set_status(name, "verified", verdict={"usable": 400, "seed": 1})
    ctx["pkg"].save()


@given(parsers.parse('"{name}" has the unverified body "{body}"'))
def _unverified(ctx, name, body):
    ctx["pkg"].write_function(ctx["report"].function(name), body, "drafted")
    ctx["pkg"].save()


@when(parsers.parse('I run the loop for "{name}" with these answers'))
def _loop(ctx, blood_bin, name, datatable):
    judge = Judge(Toolchain.find(blood_bin), ctx["pkg"], ctx["path"], CheckConfig(seed=3))
    drafter = ScriptedDrafter([row[0] for row in datatable[1:]])
    ctx["outcomes"].append(run_loop(ctx["report"].function(name), ctx["pkg"], drafter, judge))


@when("I write the corpus")
def _write(ctx):
    ctx["out"] = ctx["tmp"] / "corpus"
    write_corpus(ctx["report"], ctx["pkg"], ctx["out"])


@when("I write the corpus with the loop outcomes")
def _write_outcomes(ctx):
    ctx["out"] = ctx["tmp"] / "corpus"
    write_corpus(ctx["report"], ctx["pkg"], ctx["out"], outcomes=ctx["outcomes"])


@when(parsers.parse('I export the prompt for "{name}"'))
def _prompt(ctx, name):
    ctx["prompt"] = DraftRequest(ctx["report"].function(name), {}).messages()


def _records(ctx, file):
    return [json.loads(ln) for ln in (ctx["out"] / file).read_text().splitlines() if ln]


@then(parsers.parse('"{file}" has {n:d} record'))
def _count(ctx, file, n):
    assert len(_records(ctx, file)) == n


@then(parsers.parse('the chat record for "{name}" has a system, a user and an assistant message'))
def _roles(ctx, name):
    rec = next(r for r in _records(ctx, "chat.jsonl") if r["meta"]["function"] == name)
    assert [m["role"] for m in rec["messages"]] == ["system", "user", "assistant"]
    ctx["rec"] = rec


@then("the system message is the Blood primer")
def _primer(ctx):
    assert ctx["rec"]["messages"][0]["content"] == PRIMER


@then("the assistant message contains the verified body")
def _assistant(ctx):
    assert "if a > b { a } else { b }" in ctx["rec"]["messages"][2]["content"]


@then('"graph.jsonl" has one record per scanned function')
def _graph_count(ctx):
    assert len(_records(ctx, "graph.jsonl")) == len(ctx["report"].functions)


@then(parsers.parse('the graph record for "{name}" lists callees "{a}" and "{b}"'))
def _graph_callees(ctx, name, a, b):
    rec = next(r for r in _records(ctx, "graph.jsonl") if r["function"] == name)
    assert {a, b} <= set(rec["callees"])


@then(parsers.parse('the graph record for "{name}" has the blocker "{code}"'))
def _graph_blocker(ctx, name, code):
    rec = next(r for r in _records(ctx, "graph.jsonl") if r["function"] == name)
    assert code in [b["code"] for b in rec["blockers"]]


@then("the prompt has a system and a user message")
def _prompt_roles(ctx):
    assert [m["role"] for m in ctx["prompt"]] == ["system", "user"]


@then(parsers.parse('the user message contains the C source of "{name}"'))
def _prompt_source(ctx, name):
    assert ctx["report"].function(name).source in ctx["prompt"][1]["content"]


@then(parsers.parse('the user message contains "{text}"'))
def _prompt_contains(ctx, text):
    assert text in ctx["prompt"][1]["content"]


@then("the repair record shows the counterexample before the fix")
def _repair(ctx):
    rec = _records(ctx, "repairs.jsonl")[0]
    msgs = rec["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user", "assistant"]
    assert "if a > b { b } else { a }" in msgs[2]["content"]
    assert "Smallest failing input" in msgs[3]["content"]
    assert "if a > b { a } else { b }" in msgs[4]["content"]
    assert rec["meta"]["stages"] == ["check", "check"]
