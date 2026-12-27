"""Language-aware SLM corpora, written straight from verified work.

Every record comes from a port that the Blood compiler accepted and the sanitized C oracle
agreed with, or from a rejected attempt together with the exact reason it was rejected. No
record is produced from a model's say-so.

Formats (one JSON object per line, UTF-8):

* `chat`     OpenAI / llama.cpp / MLX-LM chat format: {"messages": [system, user, assistant]}.
             The system message is the Blood primer, so a model needs no prior Blood.
* `alpaca`   {"instruction", "input", "output"} for older fine-tuning stacks.
* `pairs`    {"c", "blood", "signature", ...} for retrieval and evaluation.
* `repairs`  {"messages": [..., failed body, feedback, fixed body]}: compiler- and
             oracle-feedback repair turns, which is what a code agent needs most.
* `graph`    one record per function: callers, callees, layer, status, verdict, so an agent
             can plan a whole-file port.

Each record carries `meta`: language pair, primer version, toolchain, source hash, and the
verdict numbers (usable inputs, skipped undefined inputs, seed), so a dataset can be filtered
by how strongly each example was checked.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from .bloodgraft.loop import DraftRequest, LoopOutcome
from .bloodgraft.port import PortPackage
from .bloodgraft.primer import PRIMER, PRIMER_VERSION
from .bloodtyping.scan import ScanReport

FORMATS = ("chat", "alpaca", "pairs", "repairs", "graph")
SCHEMA = "crossmatch.corpus/1"


def _meta(report: ScanReport, package: PortPackage, name: str) -> dict[str, Any]:
    e = package.entry(name)
    v = e.get("verdict") or {}
    return {
        "schema": SCHEMA,
        "languages": {"from": "c", "to": "blood"},
        "primer": PRIMER_VERSION,
        "toolchain": package.manifest.get("toolchain"),
        "source": Path(report.path).name,
        "source_sha256": report.sha256,
        "function": name,
        "status": e.get("status"),
        "usable_inputs": v.get("usable"),
        "ub_skipped": v.get("ub_skipped"),
        "distinct_results": v.get("distinct_results"),
        "seed": v.get("seed"),
    }


def _callee_sigs(report: ScanReport, name: str) -> dict[str, str]:
    return {c: report.function(c).blood_signature or ""
            for c in report.graph.callees(name) if c != name}


def _full_function(report: ScanReport, name: str, body: str) -> str:
    fn = report.function(name)
    wrap = "@overflow(wrap)\n" if fn.unsigned_arith else ""
    inner = "\n".join("    " + ln if ln.strip() else ln for ln in body.splitlines())
    return f"{wrap}pub {fn.blood_signature} {{\n{inner}\n}}"


def verified_records(
    report: ScanReport, package: PortPackage, fmt: str
) -> Iterable[dict[str, Any]]:
    if fmt not in ("chat", "alpaca", "pairs"):
        raise ValueError(fmt)
    for name in package.names("verified"):
        body = package.body(name)
        if body is None:
            continue
        fn = report.function(name)
        req = DraftRequest(fn, _callee_sigs(report, name))
        answer = f"```blood\n{body}\n```"
        meta = _meta(report, package, name)
        if fmt == "chat":
            yield {"messages": [*req.messages(), {"role": "assistant", "content": answer}],
                   "meta": meta}
        elif fmt == "alpaca":
            yield {"instruction": PRIMER, "input": req.user_message(), "output": answer,
                   "meta": meta}
        else:
            yield {"c": fn.source, "blood_body": body,
                   "blood": _full_function(report, name, body),
                   "c_signature": fn.c_signature, "blood_signature": fn.blood_signature,
                   "features": list(fn.features), "meta": meta}


def repair_records(
    report: ScanReport, package: PortPackage, outcomes: Sequence[LoopOutcome]
) -> Iterable[dict[str, Any]]:
    """A multi-turn record for every loop that failed at least once and then succeeded."""
    for o in outcomes:
        if not o.ok or len(o.attempts) < 2:
            continue
        fn = report.function(o.function)
        req = DraftRequest(fn, _callee_sigs(report, o.function))
        msgs = req.messages()
        for a in o.attempts[:-1]:
            shown = a.body if a.body is not None else "(no body found)"
            msgs.append({"role": "assistant", "content": f"```blood\n{shown}\n```"})
            msgs.append({"role": "user", "content":
                         f"Rejected at stage `{a.stage}`:\n{a.feedback}\nWrite a corrected body."})
        msgs.append({"role": "assistant", "content": f"```blood\n{o.attempts[-1].body}\n```"})
        yield {"messages": msgs, "meta": {**_meta(report, package, o.function),
                                          "attempts": len(o.attempts),
                                          "stages": [a.stage for a in o.attempts]}}


def graph_records(report: ScanReport, package: PortPackage) -> Iterable[dict[str, Any]]:
    layer_of = {n: i for i, layer in enumerate(report.graph.layers()) for n in layer}
    rec = report.graph.recursive()
    for fn in report.functions:
        e = package.manifest["functions"].get(fn.name, {})
        yield {
            "function": fn.name,
            "c_signature": fn.c_signature,
            "blood_signature": fn.blood_signature,
            "callees": list(report.graph.callees(fn.name)),
            "callers": list(report.graph.callers(fn.name)),
            "layer": layer_of.get(fn.name),
            "recursive": fn.name in rec,
            "status": e.get("status"),
            "blockers": [b.to_dict() for b in fn.blockers],
            "features": list(fn.features),
            "complexity": fn.complexity,
            "meta": {"schema": SCHEMA, "source": Path(report.path).name,
                     "source_sha256": report.sha256},
        }


def write_corpus(
    report: ScanReport,
    package: PortPackage,
    out_dir: Path | str,
    formats: Sequence[str] = FORMATS,
    outcomes: Sequence[LoopOutcome] = (),
) -> dict[str, int]:
    """Write one JSONL file per format; return the number of records in each."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for fmt in formats:
        if fmt in ("chat", "alpaca", "pairs"):
            recs = list(verified_records(report, package, fmt))
        elif fmt == "repairs":
            recs = list(repair_records(report, package, outcomes))
        elif fmt == "graph":
            recs = list(graph_records(report, package))
        else:
            raise ValueError(f"unknown corpus format {fmt!r}")
        path = out / f"{fmt}.jsonl"
        with path.open("a" if fmt == "repairs" and path.exists() else "w") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        counts[fmt] = len(recs)
    (out / "README.md").write_text(_card(report, package, counts))
    return counts


def _card(report: ScanReport, package: PortPackage, counts: dict[str, int]) -> str:
    rows = "\n".join(f"| `{k}.jsonl` | {v} |" for k, v in counts.items())
    return f"""# Crossmatch corpus: C to Blood

Generated from `{Path(report.path).name}` (sha256 `{report.sha256[:16]}...`) with
toolchain Blood `{package.manifest.get('toolchain')}` and primer `{PRIMER_VERSION}`.

Every example in `chat`, `alpaca` and `pairs` was compiled by Blood and agreed with the
original C function, compiled with AddressSanitizer and UndefinedBehaviorSanitizer, on every
generated input for which C is defined. `repairs` holds the rejected attempts with the exact
compiler or oracle message, followed by the accepted fix.

| File | Records |
|---|---:|
{rows}

Agreement on sampled inputs is strong evidence, not a proof. Filter on `meta.usable_inputs`
and `meta.distinct_results` for stricter subsets.
"""
