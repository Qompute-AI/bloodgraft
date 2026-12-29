"""The differential check: does the port agree with C wherever C is defined?

Both sides produce an observation for every case (`codec`): the return value, every
mutable parameter and every global after the call, and stdout and stderr. A port is
accepted only if every observation matches on every case for which C is defined.
"""

from __future__ import annotations

import dataclasses as dc
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model import CFunction
from .candidate import Candidate, CandidateError
from .codec import (
    Case,
    FnSpec,
    decode_observation,
    encode_case,
    first_difference,
    observation_key,
    render_case,
    render_leaf,
    state_changed,
)
from .inputs import generate_cases
from .oracle import Oracle, OracleError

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
    # function -> parameter -> inclusive (low, high); length parameters included
    domains: dict[str, dict[str, tuple[float, float]]] = dc.field(default_factory=dict)


@dc.dataclass(frozen=True)
class Counterexample:
    spec: FnSpec
    case: Case
    at: str = ""  # label of the first differing part, e.g. `out[3]`, `g.counter`, `stdout`
    expected: str = ""
    got: str = ""
    trap: str = ""

    @property
    def function(self) -> str:
        return self.spec.name

    def render(self) -> str:
        return render_case(self.spec, self.case)

    def to_dict(self) -> dict[str, Any]:
        return {"call": self.render(), "at": self.at, "expected": self.expected,
                "got": self.trap or self.got}

    def describe(self) -> str:
        if self.trap:
            return f"{self.render()}: C returns normally, the Blood port {self.trap}"
        where = f" in `{self.at}`" if self.at and self.at != "return" else ""
        return f"{self.render()}{where}: C gives {self.expected}, the Blood port gave {self.got}"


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


def _size(spec: FnSpec, case: Case) -> tuple[int, float]:
    """How large a case is, to pick the smallest counterexample: elements, then magnitude."""
    toks = encode_case(spec, case).split()
    total = 0.0
    for t in toks:
        try:
            total += abs(int(t))
        except ValueError:
            total += len(t)
    return len(toks), total


def check_function(
    fn: CFunction,
    source: Path | str,
    candidate: Candidate,
    config: CheckConfig | None = None,
    links: Sequence[Path | str] = (),
) -> Verdict:
    """`links` are the other C files of the program. A function imported from one of them
    is run with its own file included and the rest, `source` among them, linked."""
    cfg = config or CheckConfig()
    if not fn.portable:
        return Verdict(fn.name, ERROR, reason="function is blocked: "
                       + ", ".join(b.code for b in fn.blockers), seed=cfg.seed)
    try:
        candidate.prepare()
    except CandidateError as exc:
        return Verdict(fn.name, ERROR, reason=str(exc), seed=cfg.seed)

    spec = FnSpec.of(fn)
    cases = generate_cases(spec, seed=cfg.seed, n_random=cfg.n_random,
                           domains=cfg.domains.get(fn.name, {}),
                           global_inits=fn.global_inits or {})
    try:
        files = list(dict.fromkeys(Path(p).resolve() for p in (source, *links)))
        own = Path(fn.file).resolve() if fn.file else files[0]
        if own not in files:
            own = files[0]
        oracle = Oracle(fn, own, cfg.include_dirs, cfg.defines, cfg.timeout, cfg.sandbox,
                        links=[p for p in files if p != own])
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
    distinct = {observation_key(r.observation) for _, r in usable}
    base["distinct_results"] = len(distinct)

    # A function that reads nothing (no parameters, no globals, no stdin) has exactly one
    # possible call, so one agreeing result checks all of its behavior.
    no_inputs = not spec.params and spec.globals_t is None and not spec.reads_stdin
    if no_inputs and usable:
        got = candidate.call_all([usable[0][0]])
        if got and got[0].status == "ok":
            obs = decode_observation(spec, usable[0][0], got[0].tokens)
            i = first_difference(usable[0][1].observation, obs, cfg.float_ulps)
            if i is None:
                return Verdict(fn.name, MATCHED, "agrees with C on its only possible call "
                               "(it reads no input)", **base)
    if len(usable) < cfg.min_usable and not no_inputs:
        return Verdict(fn.name, UNPROVEN, f"only {len(usable)} usable inputs "
                       f"(need {cfg.min_usable})", **base)

    got = candidate.call_all([c for c, _ in usable])
    bad: list[Counterexample] = []
    for (case, expect), res in zip(usable, got, strict=True):
        if res.status == "skipped":
            continue
        if res.status in ("trap", "crash", "hang"):
            what = {"trap": "trapped", "crash": "crashed", "hang": "did not return"}[res.status]
            detail = f" ({res.detail})" if res.detail else ""
            bad.append(Counterexample(spec, case, trap=f"{what}{detail}"))
            continue
        try:
            obs = decode_observation(spec, case, res.tokens)
        except ValueError as exc:
            bad.append(Counterexample(spec, case, trap=f"answered malformed data ({exc})"))
            continue
        i = first_difference(expect.observation, obs, cfg.float_ulps)
        if i is not None:
            bad.append(Counterexample(spec, case, expect.observation[i].label,
                                      render_leaf(expect.observation[i]), render_leaf(obs[i])))
    if bad:
        best = min(bad, key=lambda b: _size(spec, b.case))
        kind = "failed (" + best.trap + ")" if best.trap else "returned a different value"
        return Verdict(fn.name, DIFFERS, f"{len(bad)} of {len(usable)} usable inputs differ; "
                       f"port {kind} on {best.render()}", mismatches=len(bad),
                       counterexample=best, **base)
    if len(distinct) < 2 and not any(state_changed(spec, c, r.observation) for c, r in usable):
        return Verdict(fn.name, UNPROVEN, "C gave the same answer on every usable input and "
                       "changed nothing, so agreeing proves nothing", **base)
    return Verdict(fn.name, MATCHED, f"agrees with C on {len(usable)} inputs", **base)


def check_many(
    pairs: Sequence[tuple[CFunction, Candidate]],
    source: Path | str,
    config: CheckConfig | None = None,
) -> list[Verdict]:
    return [check_function(fn, source, cand, config) for fn, cand in pairs]
