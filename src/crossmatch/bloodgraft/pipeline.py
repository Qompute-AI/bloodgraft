"""Graft a whole translation unit: callees before callers, verified before depended upon."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..bloodtyping.scan import ScanReport
from .loop import Attempt, Drafter, Judge, LoopOutcome, run_loop
from .port import PortPackage


def graft_all(
    report: ScanReport,
    package: PortPackage,
    drafter: Drafter,
    judge: Judge,
    max_attempts: int = 4,
    only: Iterable[str] | None = None,
    on_attempt: Callable[[str, Attempt], None] | None = None,
) -> dict[str, LoopOutcome]:
    """Run the loop over every portable function in porting order.

    A function whose callee is not verified is skipped (and reported), because its check
    would be judging the callee's stub, not the function itself.
    """
    if getattr(judge, "report", None) is None:
        judge.report = report
    wanted = set(only) if only is not None else None
    outcomes: dict[str, LoopOutcome] = {}
    for layer in report.graph.layers():
        for name in layer:
            fn = report.function(name)
            if not fn.portable or (wanted is not None and name not in wanted):
                continue
            if package.status(name) == "verified":
                continue
            unready = [c for c in report.graph.callees(name)
                       if c != name and package.status(c) != "verified"]
            if unready:
                package.entry(name)["note"] = "waiting for " + ", ".join(unready)
                continue
            callees = {
                c: report.function(c).blood_signature or ""
                for c in report.graph.callees(name) if c != name
            }

            def relay(a: Attempt, _n: str = name) -> None:
                if on_attempt:
                    on_attempt(_n, a)

            funcs = {c: report.function(c) for c in report.graph.callees(name) if c != name}
            outcomes[name] = run_loop(fn, package, drafter, judge, callees, max_attempts, relay,
                                      callee_functions=funcs, report=report)
    package.save()
    return outcomes
