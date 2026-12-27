"""The behavior graph: who calls whom inside one translation unit.

Porting order, blocker propagation and the transplant plan are all derived from this graph.
"""

from __future__ import annotations

import dataclasses as dc
from collections.abc import Iterable
from typing import Any


@dc.dataclass(frozen=True)
class BehaviorGraph:
    nodes: tuple[str, ...]
    edges: dict[str, tuple[str, ...]]  # caller -> callees that are defined in the same unit

    @classmethod
    def build(cls, calls: dict[str, Iterable[str]]) -> BehaviorGraph:
        names = tuple(calls)
        known = set(names)
        edges = {
            n: tuple(dict.fromkeys(c for c in calls[n] if c in known)) for n in names
        }
        return cls(names, edges)

    def callees(self, name: str) -> tuple[str, ...]:
        return self.edges.get(name, ())

    def callers(self, name: str) -> tuple[str, ...]:
        return tuple(n for n in self.nodes if name in self.edges[n])

    def sccs(self) -> list[tuple[str, ...]]:
        """Strongly connected components (Tarjan), callees before callers."""
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on: set[str] = set()
        out: list[tuple[str, ...]] = []
        counter = [0]

        def visit(v: str) -> None:
            index[v] = low[v] = counter[0]
            counter[0] += 1
            stack.append(v)
            on.add(v)
            for w in self.edges[v]:
                if w not in index:
                    visit(w)
                    low[v] = min(low[v], low[w])
                elif w in on:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(tuple(sorted(comp)))

        for n in self.nodes:
            if n not in index:
                visit(n)
        return out

    def recursive(self) -> set[str]:
        rec: set[str] = set()
        for comp in self.sccs():
            if len(comp) > 1:
                rec.update(comp)
            elif comp[0] in self.edges[comp[0]]:
                rec.add(comp[0])
        return rec

    def layers(self) -> list[list[str]]:
        """Port order: layer 0 has no in-unit callees; each layer only needs earlier layers.

        A recursive group is placed together in one layer.
        """
        comps = self.sccs()
        comp_of = {n: i for i, comp in enumerate(comps) for n in comp}
        depth: dict[int, int] = {}
        for i, comp in enumerate(comps):  # Tarjan emits callees first
            deps = {comp_of[c] for n in comp for c in self.edges[n] if comp_of[c] != i}
            depth[i] = 1 + max((depth[d] for d in deps), default=-1)
        by_depth: dict[int, list[str]] = {}
        for n in self.nodes:
            by_depth.setdefault(depth[comp_of[n]], []).append(n)
        return [sorted(by_depth[d]) for d in sorted(by_depth)]

    def dependents_closure(self, name: str) -> list[str]:
        """Everything that must be re-checked if `name` changes (transitive callers)."""
        seen: dict[str, None] = {}
        todo = [name]
        while todo:
            cur = todo.pop()
            for caller in self.callers(cur):
                if caller not in seen and caller != name:
                    seen[caller] = None
                    todo.append(caller)
        return list(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": list(self.nodes),
            "edges": {k: list(v) for k, v in self.edges.items()},
            "layers": self.layers(),
            "recursive": sorted(self.recursive()),
        }

    def to_mermaid(self, status: dict[str, str] | None = None) -> str:
        """A Mermaid flowchart. `status` maps a function to ported | blocked | c."""
        status = status or {}
        lines = ["flowchart LR"]
        for n in self.nodes:
            lines.append(f"  {n}[{n}]")
        for caller, callees in self.edges.items():
            for callee in callees:
                lines.append(f"  {caller} --> {callee}")
        lines.append("  classDef ported fill:#d7f0dd,stroke:#2d8a4e,color:#103a1f")
        lines.append("  classDef blocked fill:#fde2e2,stroke:#c0392b,color:#5b1a14")
        lines.append("  classDef c fill:#e8eef7,stroke:#2e6fb7,color:#17314f")
        for n in self.nodes:
            if n in status:
                lines.append(f"  class {n} {status[n]}")
        return "\n".join(lines)
