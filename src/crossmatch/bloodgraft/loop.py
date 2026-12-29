"""The model loop: a drafter proposes a body, the compiler and the C oracle judge it.

    propose -> extract body -> blood check -> blood build -> differential check
       ^                                                           |
       +------------- compiler message or counterexample ----------+

The loop never trusts the drafter. A body is accepted only when the package type-checks,
builds as a cdylib, and the exported function agrees with the sanitized C oracle. Every
attempt, accepted or not, is recorded, because failed attempts with their feedback are the
most useful negative examples a small model can be trained on.
"""

from __future__ import annotations

import dataclasses as dc
import json
import re
import urllib.request
from collections.abc import Callable, Sequence
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from ..blood import Toolchain
from ..bloodtransplant import (
    CheckConfig,
    DylibCandidate,
    Verdict,
    check_function,
)
from ..model import CFunction
from .port import PortPackage
from .primer import PRIMER
from .rules import draft_function

# -- requests ---------------------------------------------------------------------------


@dc.dataclass(frozen=True)
class Feedback:
    stage: str  # extract | compile | build | check
    message: str


@dc.dataclass(frozen=True)
class DraftRequest:
    function: CFunction
    callees: dict[str, str]  # Blood signatures of already-ported callees
    history: tuple[tuple[str, Feedback], ...] = ()  # (body tried, why it failed)
    attempt: int = 1
    callee_functions: dict[str, CFunction] = dc.field(default_factory=dict, compare=False)
    report: Any = dc.field(default=None, compare=False)  # ScanReport, for types in the prompt

    def user_message(self) -> str:
        fn = self.function  # noqa: F841 - used below
        parts = [
            f"Port this C function to Blood.\n\n```c\n{fn.source}\n```\n",
            f"Blood signature (fixed, write only the body):\n```blood\n"
            f"{fn.blood_signature} {{ ... }}\n```\n",
        ]
        if fn.unsigned_arith:
            parts.append("The wrapper already has `@overflow(wrap)`: unsigned arithmetic wraps.\n")
        if fn.constants:
            rows = "\n".join(f"- `{n}` is `{v}{t}`" for n, t, v in fn.constants)
            parts.append("It reads these C constants. Blood has no such names: write the "
                         f"values as typed literals.\n{rows}\n")
        notes = _param_notes(fn)
        if notes:
            parts.append("Parameters:\n" + "\n".join(notes) + "\n")
        types = _type_context(fn, self.report)
        if types:
            parts.append(f"Blood types and constants you can use:\n```blood\n{types}\n```\n")
        if self.callees:
            sigs = "\n".join(self.callees.values())
            parts.append(f"Already ported, callable by name:\n```blood\n{sigs}\n```\n")
        for body, fb in self.history:
            parts.append(
                f"Attempt rejected at stage `{fb.stage}`.\nBody:\n```blood\n{body}\n```\n"
                f"Reason:\n{fb.message}\n"
            )
        if self.history:
            parts.append("Write a corrected body.")
        return "\n".join(parts)

    def messages(self) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": PRIMER},
            {"role": "user", "content": self.user_message()},
        ]


def _param_notes(fn: CFunction) -> list[str]:
    from ..vtypes import blood_type

    notes = []
    if fn.needs_globals:
        names = ", ".join(f"`{f.name}`" for f in fn.globals_t.fields) if fn.globals_t else ""
        notes.append(f"- `g: Globals` holds the C globals {names}; read and write `g.<name>`.")
    for p in fn.params:
        s = p.shape
        if s is None or s.kind == "scalar":
            continue
        name = p.blood_name
        if s.kind == "struct":
            how = {"value": "by value (copy it before changing it)",
                   "in": "through a const pointer", "inout": "through a pointer you may change"}
            notes.append(f"- `{name}: {blood_type(s.vt)}` is the C struct passed {how[s.mode]}.")
        elif s.kind == "cstring":
            notes.append(f"- `{name}` is the C string `{p.name}`, including its terminating 0.")
        elif s.fixed:
            notes.append(f"- `{name}` is the {s.fixed} element(s) C reaches through `{p.name}`"
                         + (" (write them)." if s.mutable else "."))
        else:
            notes.append(f"- `{name}` is the C buffer `{p.name}` with `{s.length}` elements"
                         + (" (write them)." if s.mutable else "."))
    if fn.needs_io:
        notes.append("- The function does I/O: use only the `io_` helpers from the primer.")
    return notes


def _type_context(fn: CFunction, report: Any) -> str:
    """Blood definitions of the structs, Globals and tables this function can see."""
    if report is None:
        return ""
    from .port import render_types

    text = render_types(report)
    body = text.split("namespace port", 1)[-1].strip()
    if not body:
        return ""
    needed = set()
    from ..vtypes import ArrayT, StructT

    def visit(t: Any) -> None:
        if isinstance(t, StructT):
            needed.add(t.name)
            for f in t.fields:
                visit(f.type)
        elif isinstance(t, ArrayT):
            visit(t.elem)

    for p in fn.params:
        if p.shape is not None:
            visit(p.shape.vt)
    visit(fn.ret_vt)
    if fn.needs_globals and fn.globals_t is not None:
        visit(fn.globals_t)
    blocks = [b for b in body.split("\n\n") if b.strip()]
    keep = []
    for b in blocks:
        m = re.search(r"pub (?:struct|const) (\w+)", b)
        if m and (m.group(1) in needed or m.group(1) in fn.tables):
            keep.append(b.strip())
    return "\n\n".join(keep)


class Drafter(Protocol):
    def propose(self, request: DraftRequest) -> str | None: ...


class DrafterError(RuntimeError):
    """The drafter could not answer (server down, timeout). Counts as a failed attempt."""


# -- drafters ---------------------------------------------------------------------------


class RuleDrafter:
    """The mechanical rules from `rules.py`; proposes nothing for what they cannot do."""

    def propose(self, request: DraftRequest) -> str | None:
        if request.attempt != 1:
            return None
        structs = tuple(request.report.structs) if request.report is not None else ()
        return draft_function(request.function, request.callee_functions, structs).body


class ScriptedDrafter:
    """Replays fixed answers. Used by tests and for offline reproduction of a session."""

    def __init__(self, answers: Sequence[str]) -> None:
        self.answers = list(answers)
        self.requests: list[DraftRequest] = []

    def propose(self, request: DraftRequest) -> str | None:
        self.requests.append(request)
        return self.answers.pop(0) if self.answers else None


class CommandDrafter:
    """Runs a command; writes the chat messages as JSON to its stdin, reads the reply."""

    def __init__(self, argv: Sequence[str], timeout: float = 300.0) -> None:
        self.argv = list(argv)
        self.timeout = timeout

    def propose(self, request: DraftRequest) -> str | None:
        import subprocess

        payload = json.dumps({"function": request.function.name, "messages": request.messages()})
        proc = subprocess.run(self.argv, input=payload, capture_output=True, text=True,
                              timeout=self.timeout, check=False)
        return proc.stdout if proc.returncode == 0 and proc.stdout.strip() else None


class OpenAICompatDrafter:
    """Any OpenAI-compatible `/v1/chat/completions` server (llama-server, llama.blood, vLLM).

    Source code is sensitive, so only loopback hosts are allowed unless `allow_remote=True`.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        model: str = "local",
        api_key: str | None = None,
        temperature: float = 0.0,
        timeout: float = 900.0,
        allow_remote: bool = False,
        max_tokens: int | None = 4096,
        template_kwargs: dict[str, Any] | None = None,
    ) -> None:
        host = urlparse(base_url).hostname or ""
        if not allow_remote and not _is_loopback(host):
            raise ValueError(
                f"{host!r} is not a loopback address; pass allow_remote=True to send source there"
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.template_kwargs = dict(template_kwargs or {})

    def propose(self, request: DraftRequest) -> str | None:
        payload: dict[str, Any] = {"model": self.model, "messages": request.messages(),
                                   "temperature": self.temperature}
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if self.template_kwargs:
            # llama-server hands these to the model's Jinja chat template, for example
            # Muse Glimmer's `reasoning_strength` (low | medium | high).
            payload["chat_template_kwargs"] = self.template_kwargs
        req = urllib.request.Request(f"{self.base_url}/v1/chat/completions",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                data = json.load(resp)
        except (OSError, ValueError) as exc:  # timeouts, refused connections, bad JSON
            raise DrafterError(f"model server error: {exc}") from exc
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise DrafterError(f"unexpected model reply: {str(data)[:300]}") from exc


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


# -- extracting a body from model text -----------------------------------------------------

_FENCE = re.compile(r"```[A-Za-z]*\n(.*?)```", re.S)


def extract_body(text: str, fn: CFunction | None = None) -> str | None:
    """Pull the function body out of a model reply.

    Accepts a fenced block or bare text, and either just the body or a whole `fn` definition
    (in which case the body is the text inside its outermost braces).
    """
    if not text or not text.strip():
        return None
    fences = _FENCE.findall(text)
    code = (fences[0] if fences else text).strip("\n")
    m = re.search(r"\bfn\s+\w+\s*(<[^>]*>)?\s*\(", code)
    if m:
        start = code.find("{", m.end())
        if start == -1:
            return None
        end = _matching_brace(code, start)
        if end == -1:
            return None
        code = code[start + 1:end]
    code = "\n".join(ln for ln in code.splitlines() if "crossmatch:" not in ln)
    code = _dedent(code).strip()
    return code or None


def _matching_brace(text: str, start: int) -> int:
    depth = 0
    i = start
    while i < len(text):
        c = text[i]
        if c == "/" and text.startswith("//", i):
            i = text.find("\n", i)
            if i == -1:
                return -1
            continue
        if c == '"':
            i += 1
            while i < len(text) and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _dedent(text: str) -> str:
    lines = text.splitlines()
    pad = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
    return "\n".join(ln[pad:] for ln in lines)


# -- the judge ----------------------------------------------------------------------------


@dc.dataclass(frozen=True)
class Judgement:
    ok: bool
    stage: str
    feedback: str
    verdict: Verdict | None = None


class Judge:
    """Compiler first, then the differential check, each producing feedback a model can use."""

    def __init__(
        self,
        toolchain: Toolchain,
        package: PortPackage,
        source: Path,
        config: CheckConfig | None = None,
        report: Any = None,
    ) -> None:
        self.toolchain = toolchain
        self.package = package
        self.source = Path(source)
        self.config = config or CheckConfig()
        self.report = report  # ScanReport, for the struct layout check

    def judge(self, fn: CFunction) -> Judgement:
        chk = self.toolchain.check(self.package.root)
        if not chk.ok:
            return Judgement(False, "compile", chk.summary())
        out = self.package.root / "build"
        built = self.toolchain.build_cdylib(self.package.root, out, self.package.name)
        if not built.ok or built.library is None:
            return Judgement(False, "build", built.output[-1200:])
        if self.report is not None and built.header is not None:
            from ..bloodtransplant.layout import check_layout

            bad = check_layout(self.report, built.header, out, self.config.include_dirs,
                               self.config.defines)
            if bad:
                return Judgement(False, "layout", "Blood struct layout differs from C:\n" + bad)
        verdict = check_function(fn, self.source, DylibCandidate(built.library, fn), self.config,
                                 links=getattr(self.report, "links", ()))
        if verdict.ok:
            return Judgement(True, "check", verdict.reason, verdict)
        return Judgement(False, "check", _verdict_feedback(verdict), verdict)


def _verdict_feedback(v: Verdict) -> str:
    if v.counterexample is not None:
        return (f"{v.reason}.\nSmallest failing input: {v.counterexample.describe()}.")
    return v.reason


# -- the loop -----------------------------------------------------------------------------


@dc.dataclass(frozen=True)
class Attempt:
    number: int
    body: str | None
    stage: str
    ok: bool
    feedback: str
    verdict: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return dc.asdict(self)


@dc.dataclass(frozen=True)
class LoopOutcome:
    function: str
    status: str  # verified | exhausted | no-proposal
    attempts: tuple[Attempt, ...]

    @property
    def ok(self) -> bool:
        return self.status == "verified"

    def to_dict(self) -> dict[str, Any]:
        return {"function": self.function, "status": self.status,
                "attempts": [a.to_dict() for a in self.attempts]}


def run_loop(
    fn: CFunction,
    package: PortPackage,
    drafter: Drafter,
    judge: Judge,
    callees: dict[str, str] | None = None,
    max_attempts: int = 4,
    on_attempt: Callable[[Attempt], None] | None = None,
    callee_functions: dict[str, CFunction] | None = None,
    report: Any = None,
) -> LoopOutcome:
    """Drive one function from stub to verified, or give up after `max_attempts`."""
    history: list[tuple[str, Feedback]] = []
    attempts: list[Attempt] = []
    previous = package.body(fn.name)
    for n in range(1, max_attempts + 1):
        req = DraftRequest(fn, callees or {}, tuple(history), n, callee_functions or {},
                           report if report is not None else getattr(judge, "report", None))
        try:
            raw = drafter.propose(req)
        except DrafterError as exc:
            att = Attempt(n, None, "draft", False, str(exc))
            attempts.append(att)
            if on_attempt:
                on_attempt(att)
            continue
        if raw is None:
            if not attempts:
                return LoopOutcome(fn.name, "no-proposal", ())
            break
        body = extract_body(raw, fn)
        if body is None:
            att = Attempt(n, None, "extract", False, "no function body found in the reply")
            history.append((raw.strip()[:400], Feedback("extract", att.feedback)))
        else:
            package.write_function(fn, body, "drafted")
            package.save()
            j = judge.judge(fn)
            att = Attempt(n, body, j.stage, j.ok, j.feedback,
                          j.verdict.to_dict() if j.verdict else None)
            if j.ok:
                package.write_function(fn, body, "verified")
                attempts.append(att)
                package.set_status(fn.name, "verified", verdict=att.verdict,
                                   attempts=[a.to_dict() for a in attempts])
                package.save()
                if on_attempt:
                    on_attempt(att)
                return LoopOutcome(fn.name, "verified", tuple(attempts))
            history.append((body, Feedback(j.stage, j.feedback)))
        attempts.append(att)
        if on_attempt:
            on_attempt(att)
    # Failed: put back what was there (a stub or an earlier draft) so the package still builds.
    package.write_function(fn, previous, "stub" if previous is None else "drafted",
                           note=f"loop exhausted after {len(attempts)} attempts")
    package.set_status(fn.name, "differs" if _last_differs(attempts) else package.status(fn.name),
                       attempts=[a.to_dict() for a in attempts])
    package.save()
    return LoopOutcome(fn.name, "exhausted", tuple(attempts))


def _last_differs(attempts: Sequence[Attempt]) -> bool:
    return bool(attempts) and attempts[-1].stage == "check"
