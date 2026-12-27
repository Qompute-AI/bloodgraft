"""The differential check: does the port agree with C wherever C is defined?"""

from __future__ import annotations

import dataclasses as dc
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model import CFunction
from .candidate import Candidate, CandidateError
from .inputs import generate_inputs
from .oracle import Oracle, OracleError
from .values import magnitude, render, same

MATCHED = "matched"
DIFFERS = "differs"
UNPROVEN = "unproven"
ERROR = "error"


@dc.dataclass(frozen=True)
class CheckConfig:
    seed: int = 0
    n_random: int = 200
    min_usable: int = 16
    timeout: float = 2.0
    include_dirs: tuple[Path, ...] = ()
    defines: tuple[str, ...] = ()
    sandbox: bool | None = None
    float_ulps: int = 0  # 0 = bit-exact; N allows N units in the last place
    # function -> parameter -> inclusive (low, high); see `generate_inputs(ranges=...)`
    domains: dict[str, dict[str, tuple[float, float]]] = dc.field(default_factory=dict)


@dc.dataclass(frozen=True)
class Counterexample:
    function: CFunction
    args: tuple[Any, ...]
    expected: Any
    got: Any = None
    trap: str = ""

    def render(self) -> str:
        args = ", ".join(
            render(p.ctype, v) for p, v in zip(self.function.params, self.args, strict=True)
        )
        return f"{self.function.name}({args})"

    def to_dict(self) -> dict[str, Any]:
        t = self.function.ret
        return {
            "call": self.render(),
            "expected": render(t, self.expected),
            "got": self.trap or render(t, self.got),
        }


@dc.dataclass(frozen=True)
class Verdict:
    function: str
    status: str
    reason: str = ""
    n_inputs: int = 0
    usable: int = 0
    ub_skipped: int = 0
    crashes: int = 0
    hangs: int = 0
    distinct_results: int = 0
    mismatches: int = 0
    seed: int = 0
    counterexample: Counterexample | None = None

    @property
    def ok(self) -> bool:
        return self.status == MATCHED

    def to_dict(self) -> dict[str, Any]:
        d = {k: v for k, v in dc.asdict(self).items() if k != "counterexample"}
        d["counterexample"] = self.counterexample.to_dict() if self.counterexample else None
        return d


def check_function(
    fn: CFunction,
    source: Path | str,
    candidate: Candidate,
    config: CheckConfig | None = None,
) -> Verdict:
    cfg = config or CheckConfig()
    try:
        candidate.prepare()
    except CandidateError as exc:
        return Verdict(fn.name, ERROR, reason=str(exc), seed=cfg.seed)
    if not fn.portable:
        return Verdict(fn.name, ERROR, reason="function is blocked: "
                       + ", ".join(b.code for b in fn.blockers), seed=cfg.seed)

    dom = cfg.domains.get(fn.name, {})
    cases = generate_inputs(
        [p.ctype for p in fn.params], seed=cfg.seed, n_random=cfg.n_random,
        ranges=[dom.get(p.name) for p in fn.params],
    )
    try:
        oracle = Oracle(fn, Path(source), cfg.include_dirs, cfg.defines, cfg.timeout, cfg.sandbox)
        results = oracle.run(cases)
    except OracleError as exc:
        return Verdict(fn.name, ERROR, reason=str(exc), n_inputs=len(cases), seed=cfg.seed)

    usable = [(c, r) for c, r in zip(cases, results, strict=True) if r.status == "ok"]
    base = {
        "n_inputs": len(cases),
        "usable": len(usable),
        "ub_skipped": sum(r.status == "ub" for r in results),
        "crashes": sum(r.status == "crash" for r in results),
        "hangs": sum(r.status == "hang" for r in results),
        "seed": cfg.seed,
    }
    distinct = {repr(_canon(fn, r.value)) for _, r in usable}
    base["distinct_results"] = len(distinct)

    if len(usable) < cfg.min_usable:
        return Verdict(fn.name, UNPROVEN, f"only {len(usable)} usable inputs "
                       f"(need {cfg.min_usable})", **base)

    got = candidate.call_all([c for c, _ in usable])
    bad: list[Counterexample] = []
    for (case, expect), res in zip(usable, got, strict=True):
        if res.status == "skipped":
            continue
        if res.status in ("trap", "crash", "hang"):
            bad.append(Counterexample(fn, case, expect.value, trap=res.detail or res.status))
        elif not same(fn.ret, expect.value, res.value, cfg.float_ulps):
            bad.append(Counterexample(fn, case, expect.value, res.value))
    if bad:
        best = min(bad, key=lambda b: sum(
            magnitude(p.ctype, v) for p, v in zip(fn.params, b.args, strict=True)))
        kind = "failed (" + best.trap + ")" if best.trap else "returned a different value"
        return Verdict(fn.name, DIFFERS, f"{len(bad)} of {len(usable)} usable inputs differ; "
                       f"port {kind} on {best.render()}", mismatches=len(bad),
                       counterexample=best, **base)
    if len(distinct) < 2:
        return Verdict(fn.name, UNPROVEN, "C gave the same answer on every usable input, "
                       "so agreeing proves nothing", **base)
    return Verdict(fn.name, MATCHED, f"agrees with C on {len(usable)} inputs", **base)


def _canon(fn: CFunction, v: Any) -> Any:
    if fn.ret.kind == "float":
        return "nan" if v != v else (v, math.copysign(1.0, v))
    return v


def check_many(
    pairs: Sequence[tuple[CFunction, Candidate]],
    source: Path | str,
    config: CheckConfig | None = None,
) -> list[Verdict]:
    return [check_function(fn, source, cand, config) for fn, cand in pairs]
