from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from crossmatch.blood import SHARED_SUFFIX, Toolchain
from crossmatch.bloodgraft import Judge, PortPackage, RuleDrafter
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.bloodtransplant import CheckConfig
from crossmatch.bloodtransplant.proxy import plan_transplant
from crossmatch.bloodtyping import scan_file

scenarios("../features/proxy.feature")


@pytest.fixture
def ctx(tmp_path):
    return {"tmp": tmp_path}


@given(parsers.parse('the C fixture "{name}"'))
def _fixture(ctx, fixtures, name):
    ctx["path"] = fixtures / "c" / name


@given("I scan it")
def _scan(ctx):
    ctx["report"] = scan_file(ctx["path"])


@given("I prime a port package")
def _prime(ctx):
    ctx["pkg"] = PortPackage.prime(ctx["report"], ctx["tmp"] / f"port_{ctx['path'].stem}", "0.0.25")


@given(parsers.parse('"{a}" and "{b}" are marked verified'))
def _mark2(ctx, a, b):
    for n in (a, b):
        ctx["pkg"].set_status(n, "verified")
    ctx["pkg"].save()


@given(parsers.parse('"{a}" is marked verified'))
def _mark1(ctx, a):
    ctx["pkg"].set_status(a, "verified")
    ctx["pkg"].save()


@given(parsers.parse('the port library "{name}" stands in for Blood'))
def _stand_in(ctx, fixtures, name):
    lib = ctx["tmp"] / f"libstandin{SHARED_SUFFIX}"
    subprocess.run(["clang", "-shared", "-fPIC", "-o", str(lib), str(fixtures / "ports" / name)],
                   check=True)
    ctx["lib"] = lib


@when("I graft every function by rule and verify against C")
def _graft(ctx, blood_bin):
    tc = Toolchain.find(blood_bin)
    judge = Judge(tc, ctx["pkg"], ctx["path"],
                  CheckConfig(seed=3, timeout=2, domains={"fib": {"n": (0, 25)}}))
    graft_all(ctx["report"], ctx["pkg"], RuleDrafter(), judge, max_attempts=1)
    ctx["lib"] = ctx["pkg"].root / "build" / f"lib{ctx['pkg'].name}{SHARED_SUFFIX}"


@when("I plan the transplant")
def _plan(ctx):
    ctx["plan"] = plan_transplant(ctx["report"], ctx["pkg"], ctx["tmp"] / "transplant")


def _build(ctx, fixtures, main):
    exe = ctx["tmp"] / "app"
    lib = Path(ctx["lib"])
    cmd = ["clang", "-w", "-o", str(exe), str(fixtures / "c" / main), ctx["plan"].files["source"],
           f"-I{fixtures / 'c'}", f"-L{lib.parent}", f"-l{lib.stem[3:]}",
           f"-Wl,-rpath,{lib.parent}"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    ctx["exe"] = exe


@when(parsers.parse('I build "{main}" against the transplanted source'))
def _build_standin(ctx, fixtures, main):
    _build(ctx, fixtures, main)


@when(parsers.parse('I build "{main}" against the transplanted source and the Blood library'))
def _build_blood(ctx, fixtures, main):
    _build(ctx, fixtures, main)


def _run(ctx, switch):
    env = {**os.environ, "CROSSMATCH_TRANSPLANT": switch}
    return subprocess.run([str(ctx["exe"])], capture_output=True, text=True, env=env,
                          check=True).stdout.strip()


@then(parsers.parse('with the transplant on the program prints "{text}"'))
def _on(ctx, text):
    assert _run(ctx, "on") == text


@then(parsers.parse('with the transplant off the program prints "{text}"'))
def _off(ctx, text):
    assert _run(ctx, "off") == text


@then("the program prints the same with the transplant on and off")
def _same_both(ctx):
    env_on = {**os.environ, "CROSSMATCH_TRANSPLANT": "on"}
    env_off = {**os.environ, "CROSSMATCH_TRANSPLANT": "off"}
    on = subprocess.run([str(ctx["exe"])], capture_output=True, text=True, env=env_on)
    off = subprocess.run([str(ctx["exe"])], capture_output=True, text=True, env=env_off)
    assert on.returncode == 0, on.stderr
    assert off.returncode == 0, off.stderr
    assert on.stdout == off.stdout, (on.stdout, off.stdout)
    assert on.stderr == off.stderr
    assert "count 3" in on.stdout and "self 22 44 66" in on.stdout


@then("every portable function is routed")
def _all_routed(ctx):
    assert set(ctx["plan"].routed) == {f.name for f in ctx["report"].portable()}, ctx["plan"].kept


@then(parsers.parse('"{a}" and "{b}" are routed'))
def _routed2(ctx, a, b):
    assert {a, b} <= set(ctx["plan"].routed)


@then(parsers.parse('"{a}", "{b}", "{c}" and "{d}" are routed'))
def _routed4(ctx, a, b, c, d):
    assert {a, b, c, d} <= set(ctx["plan"].routed)


@then(parsers.parse('"{name}" stays in C because "{why}"'))
def _kept(ctx, name, why):
    assert ctx["plan"].kept[name] == why


@then("the plan records the behavior graph")
def _graph(ctx):
    data = json.loads(Path(ctx["plan"].files["plan"]).read_text())
    assert "dist32" in data["graph"]["edges"]
    assert data["graph"]["layers"]
