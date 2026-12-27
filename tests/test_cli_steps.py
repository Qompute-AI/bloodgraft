from __future__ import annotations

import contextlib
import io
import json
import shlex

import pytest
from pytest_bdd import parsers, scenarios, then, when

from crossmatch.cli import main
from tests.conftest import ROOT

scenarios("../features/cli.feature")


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.chdir(ROOT)
    return {}


@when(parsers.parse('I run "{command}"'))
def _run(ctx, command):
    argv = shlex.split(command)[1:]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
    ctx.update(code=code, out=out.getvalue(), err=err.getvalue())


@then(parsers.parse("the exit code is {n:d}"))
def _code(ctx, n):
    assert ctx["code"] == n, ctx["err"]


@then(parsers.parse('the output contains "{text}"'))
def _contains(ctx, text):
    assert text in ctx["out"], ctx["out"]


@then(parsers.parse('the error output contains "{text}"'))
def _err_contains(ctx, text):
    assert text in ctx["err"], ctx["err"]


@then(parsers.parse('the output is JSON with "{key}" equal to "{value}"'))
def _json(ctx, key, value):
    assert json.loads(ctx["out"])[key] == value
