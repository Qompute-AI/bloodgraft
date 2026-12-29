from __future__ import annotations

import subprocess

import pytest

from crossmatch.blood import SHARED_SUFFIX
from crossmatch.bloodtransplant import CheckConfig, DylibCandidate, check_function
from crossmatch.bloodtyping import scan_file


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "answer.c"
    src.write_text("int answer(void) { return 6 * 7; }\n")
    return src


def _port(tmp_path, value):
    c = tmp_path / f"port{value}.c"
    c.write_text("#include <stdint.h>\nint32_t blood_last_trap_code(void) { return 0; }\n"
                 f"int32_t cm_answer(void) {{ return {value}; }}\n")
    lib = tmp_path / f"libport{value}{SHARED_SUFFIX}"
    subprocess.run(["clang", "-shared", "-fPIC", "-o", str(lib), str(c)], check=True)
    return lib


def test_a_function_without_inputs_is_checked_by_its_only_call(tmp_path, source):
    """Regression: functions that read nothing were 'unproven' for having fewer than 16
    inputs, although their single possible call checks all of their behavior."""
    fn = scan_file(source).function("answer")
    v = check_function(fn, source, DylibCandidate(_port(tmp_path, 42), fn), CheckConfig(seed=1))
    assert v.status == "matched", v.to_dict()
    assert "only possible call" in v.reason


def test_a_wrong_port_of_a_function_without_inputs_differs(tmp_path, source):
    fn = scan_file(source).function("answer")
    v = check_function(fn, source, DylibCandidate(_port(tmp_path, 41), fn), CheckConfig(seed=1))
    assert v.status == "differs", v.to_dict()
    assert v.counterexample.expected == "42"
