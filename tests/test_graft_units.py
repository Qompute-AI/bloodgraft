from __future__ import annotations

import pytest

from crossmatch.bloodgraft import (
    PRIMER,
    DraftRequest,
    OpenAICompatDrafter,
    draft_function,
    extract_body,
    render_function,
)
from crossmatch.bloodtyping import scan_file


@pytest.fixture(scope="module")
def report(fixtures):
    return scan_file(fixtures / "c" / "arith.c")


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("add32", "(a + b)"),
        ("addu32", "(a + b)"),
        ("is_even", "(((n & 1u32) == 0u32))".replace("((", "(", 1).replace("))", ")", 1)),
    ],
)
def test_exact_drafts_for_the_simplest_functions(report, name, body):
    assert draft_function(report.function(name)).body == body


def test_comparison_returned_as_int_becomes_an_if_expression(report):
    body = draft_function(report.function("below_limit")).body
    assert body.startswith("if (x < ")
    assert body.endswith("{ 1i32 } else { 0i32 }")


def test_ternary_and_early_returns_become_if_expressions(report):
    assert draft_function(report.function("abs32")).body == "(if (a < 0i32) { (-a) } else { a })"
    clamp = draft_function(report.function("clamp32")).body
    assert clamp == "if (x < lo) { lo } else { if (x > hi) { hi } else { x } }"


def test_narrowing_cast_uses_a_conversion_method_not_as(report):
    assert draft_function(report.function("low_byte")).body == "(x).to_u8()"


def test_literals_are_typed_by_the_c_type_they_were_converted_to(report):
    body = draft_function(report.function("fib")).body
    assert "2u32" in body
    assert "1u32" in body


def test_blocked_functions_are_not_drafted(report):
    d = draft_function(report.function("next_id"))
    assert not d.ok
    assert "static-local" in d.reason


@pytest.mark.parametrize(
    "reply",
    [
        "(a + b)",
        "```blood\n(a + b)\n```",
        "Here you go:\n```\n(a + b)\n```\nHope that helps.",
        "```blood\npub fn add32(a: i32, b: i32) -> i32 {\n    (a + b)\n}\n```",
        "fn add32(a: i32, b: i32) -> i32 { (a + b) }",
    ],
)
def test_extract_body_accepts_what_models_actually_write(reply):
    assert extract_body(reply) == "(a + b)"


def test_extract_body_handles_braces_in_strings_and_comments():
    reply = 'fn f(x: i32) -> i32 {\n    // a } in a comment\n    if x > 0i32 { x } else { 0i32 }\n}'
    body = extract_body(reply)
    assert body.startswith("// a }")
    assert body.rstrip().endswith("{ 0i32 }")


def test_extract_body_rejects_empty_and_unbalanced():
    assert extract_body("") is None
    assert extract_body("   \n") is None
    assert extract_body("fn f() -> i32 { 1i32") is None


def test_extract_body_drops_crossmatch_markers():
    assert extract_body("// crossmatch:body-begin\n(a + b)\n// crossmatch:body-end") == "(a + b)"


def test_rendered_function_is_exported_through_a_plain_function(report):
    text = render_function(report.function("add32"), "(a + b)", "drafted")
    assert 'pub fn add32(a: i32, b: i32) -> i32 {' in text
    assert '@export("cm_add32")' in text
    assert "pub fn cm_add32(a: i32, b: i32) -> i32 { add32(a, b) }" in text


def test_stub_returns_a_typed_zero_after_trapping(report):
    text = render_function(report.function("madd"), None, "stub")
    assert "assert false" in text
    assert "0.0f64" in text
    text = render_function(report.function("is_even"), None, "stub")
    assert "false" in text


def test_request_carries_c_source_signature_and_history(report):
    fn = report.function("max32")
    from crossmatch.bloodgraft import Feedback

    req = DraftRequest(fn, {}, (("a", Feedback("check", "max32(1, 2) differs")),), 2)
    msg = req.user_message()
    assert "int max32(int a, int b)" in msg
    assert "fn max32(a: i32, b: i32) -> i32" in msg
    assert "max32(1, 2) differs" in msg
    assert req.messages()[0]["content"] == PRIMER


def test_primer_states_the_overflow_rules():
    assert "@overflow(wrap)" in PRIMER
    assert "to_u8()" in PRIMER
    assert "u32" in PRIMER


def test_remote_model_servers_need_explicit_consent():
    OpenAICompatDrafter("http://127.0.0.1:8080")
    OpenAICompatDrafter("http://localhost:11434")
    with pytest.raises(ValueError, match="loopback"):
        OpenAICompatDrafter("https://api.example.com")
    OpenAICompatDrafter("https://api.example.com", allow_remote=True)


def test_an_unreachable_model_server_is_a_drafter_error(report):
    from crossmatch.bloodgraft import DrafterError

    d = OpenAICompatDrafter("http://127.0.0.1:9", timeout=2)
    with pytest.raises(DrafterError, match="model server error"):
        d.propose(DraftRequest(report.function("gcd"), {}))


def test_a_drafter_error_is_a_failed_attempt_not_a_crash(report, tmp_path):
    from crossmatch.bloodgraft import DrafterError, PortPackage, run_loop

    class Down:
        def propose(self, request):
            raise DrafterError("model server error: timed out")

    pkg = PortPackage.prime(report, tmp_path / "port", "0.0.25")
    out = run_loop(report.function("gcd"), pkg, Down(), judge=None, max_attempts=2)
    assert out.status == "exhausted"
    assert [a.stage for a in out.attempts] == ["draft", "draft"]
    assert pkg.status("gcd") == "stub"
    assert "assert false" in pkg.file_for("gcd").read_text()


def test_const_globals_are_recorded_with_their_values(report):
    fn = report.function("below_limit")
    assert fn.portable
    assert fn.constants == (("LIMIT", "i32", 10),)


def test_rules_inline_const_globals_as_typed_literals(report):
    assert draft_function(report.function("below_limit")).body == (
        "if (x < 10i32) { 1i32 } else { 0i32 }"
    )


def test_the_prompt_gives_the_model_the_value_of_each_constant(report):
    msg = DraftRequest(report.function("below_limit"), {}).user_message()
    assert "`LIMIT` is `10i32`" in msg


def test_template_kwargs_reach_the_server_payload(monkeypatch, report):
    import io
    import json as _json

    import crossmatch.bloodgraft.loop as loop

    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen.update(_json.loads(req.data))
        return Resp(b'{"choices": [{"message": {"content": "x"}}]}')

    monkeypatch.setattr(loop.urllib.request, "urlopen", fake_urlopen)
    d = OpenAICompatDrafter(template_kwargs={"reasoning_strength": "low"}, max_tokens=512)
    assert d.propose(DraftRequest(report.function("gcd"), {})) == "x"
    assert seen["chat_template_kwargs"] == {"reasoning_strength": "low"}
    assert seen["max_tokens"] == 512
