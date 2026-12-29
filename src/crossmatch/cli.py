"""`crossmatch`: the command line.

    crossmatch scan      FILE.c                  what can be ported, and why the rest cannot
    crossmatch graph     FILE.c                  the behavior graph (text, Mermaid or JSON)
    crossmatch prime     FILE.c PORT/            write a Blood port package of trapping stubs
    crossmatch draft     FILE.c PORT/            fill bodies by rule, keep what verifies
    crossmatch loop      FILE.c PORT/ --model .. fill the rest with a model, judged by blood + C
    crossmatch check     FILE.c PORT/            re-verify every drafted or verified function
    crossmatch prompt    FILE.c FUNCTION         the chat messages for one function (JSON)
    crossmatch corpus    FILE.c PORT/ OUT/       language-aware SLM corpora from verified work
    crossmatch transplant FILE.c PORT/ OUT/      proxies that route callers to verified ports
    crossmatch doctor                            check clang, sanitizers and Blood

Every command takes `--json` for machine-readable output.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .blood import SUPPORTED_VERSION, Toolchain
from .bloodgraft import (
    CommandDrafter,
    DraftRequest,
    Judge,
    OpenAICompatDrafter,
    PortPackage,
    RuleDrafter,
)
from .bloodgraft.pipeline import graft_all
from .bloodtransplant import CheckConfig, DylibCandidate, check_function
from .bloodtransplant.proxy import plan_transplant
from .bloodtyping import scan_file
from .corpus import FORMATS, write_corpus


def _out(args: argparse.Namespace, data: Any, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(text)


def _shapes(args: argparse.Namespace) -> dict[str, str]:
    """Shape overrides: those stored in the port's manifest, then those on the command line."""
    shapes: dict[str, str] = {}
    port = getattr(args, "port", None)
    if port is not None and (Path(port) / "crossmatch.json").exists():
        shapes.update(json.loads((Path(port) / "crossmatch.json").read_text()).get("shapes", {}))
    for spec in getattr(args, "shape", None) or []:
        key, sep, value = spec.partition("=")
        if not sep or "." not in key:
            raise SystemExit(f"--shape {spec!r}: expected FUNCTION.PARAM=len:NAME|fixed:N|"
                             "cstring|single")
        shapes[key] = value
    return shapes


def _scan(args: argparse.Namespace):
    return scan_file(args.source, [Path(d) for d in args.include], args.define, _shapes(args),
                     link=args.link)


def _config(args: argparse.Namespace) -> CheckConfig:
    domains: dict[str, dict[str, tuple[float, float]]] = {}
    for spec in args.domain or []:
        # fib.n=0:25
        try:
            target, rng = spec.split("=", 1)
            fn, param = target.split(".", 1)
            lo, hi = rng.split(":", 1)
            domains.setdefault(fn, {})[param] = (float(lo), float(hi))
        except ValueError as exc:
            raise SystemExit(f"--domain {spec!r}: expected FUNCTION.PARAM=LOW:HIGH") from exc
    return CheckConfig(
        seed=args.seed, n_random=args.inputs, timeout=args.timeout,
        include_dirs=tuple(Path(d) for d in args.include), defines=tuple(args.define),
        float_ulps=args.ulps, domains=domains,
    )


def _kv(items: Sequence[str]) -> dict[str, str]:
    out = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"expected KEY=VALUE, got {item!r}")
        out[key] = value
    return out


def _toolchain(args: argparse.Namespace) -> Toolchain:
    tc = Toolchain.find(args.blood)
    if tc is None:
        raise SystemExit("blood not found: pass --blood PATH, set $BLOOD, or run `make toolchain`")
    if not tc.supported:
        print(f"warning: blood {tc.version}; Crossmatch is tested with {SUPPORTED_VERSION}",
              file=sys.stderr)
    return tc


# -- commands -------------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    rep = _scan(args)
    lines = []
    for f in rep.functions:
        mark = "portable" if f.portable else "blocked "
        why = "" if f.portable else "  " + "; ".join(
            f"{b.code}: {b.detail}" if b.detail else b.code for b in f.blockers)
        sig = f.blood_signature or f.c_signature
        origin = f"  (from {Path(f.file).name})" if rep.imported(f) else ""
        lines.append(f"{mark}  {f.name:<20} {sig}{why}{origin}")
    s = rep.to_dict()["summary"]
    lines.append(f"\n{s['portable']} of {s['functions']} functions can be ported.")
    if s["imported"]:
        lines.append(f"{s['imported']} functions are imported from linked files.")
    _out(args, rep.to_dict(), "\n".join(lines))
    return 0


def cmd_graph(args: argparse.Namespace) -> int:
    rep = _scan(args)
    status: dict[str, str] = {}
    if args.port:
        pkg = PortPackage.load(args.port)
        for n in pkg.names():
            st = pkg.status(n)
            status[n] = "ported" if st == "verified" else "blocked" if st == "blocked" else "c"
    if args.format == "mermaid":
        print(rep.graph.to_mermaid(status))
    elif args.format == "json" or args.json:
        print(json.dumps(rep.graph.to_dict(), indent=2))
    else:
        for i, layer in enumerate(rep.graph.layers()):
            print(f"layer {i}: " + ", ".join(
                f"{n}{' (recursive)' if n in rep.graph.recursive() else ''}" for n in layer))
    return 0


def cmd_prime(args: argparse.Namespace) -> int:
    rep = _scan(args)
    tc = Toolchain.find(args.blood)
    pkg = PortPackage.prime(rep, args.port, tc.version if tc else None, args.name)
    shapes = _shapes(args)
    if shapes:
        pkg.manifest["shapes"] = shapes
        pkg.save()
    counts: dict[str, int] = {}
    for n in pkg.names():
        counts[pkg.status(n)] = counts.get(pkg.status(n), 0) + 1
    _out(args, {"package": str(pkg.root), "statuses": counts},
         f"primed {pkg.root} ({', '.join(f'{v} {k}' for k, v in sorted(counts.items()))})")
    return 0


def _report_outcomes(args: argparse.Namespace, pkg: PortPackage, outcomes) -> int:
    data = {
        "outcomes": {n: o.to_dict() for n, o in outcomes.items()},
        "statuses": {n: pkg.status(n) for n in pkg.names()},
    }
    lines = [f"{n:<20} {o.status} after {len(o.attempts)} attempt(s)"
             for n, o in outcomes.items()]
    verified = len(pkg.names("verified"))
    lines.append(f"\n{verified} of {len(pkg.names()) - len(pkg.names('blocked'))} portable "
                 "functions are verified.")
    _out(args, data, "\n".join(lines))
    return 0


def _progress(args: argparse.Namespace):
    def show(name: str, a) -> None:
        if not getattr(args, "json", False):
            state = "ok" if a.ok else "rejected"
            print(f"  {name}: attempt {a.number} {a.stage} {state}", file=sys.stderr)
    return show


def cmd_draft(args: argparse.Namespace) -> int:
    rep = _scan(args)
    pkg = PortPackage.load(args.port)
    judge = Judge(_toolchain(args), pkg, Path(rep.path), _config(args), report=rep)
    outcomes = graft_all(rep, pkg, RuleDrafter(), judge, max_attempts=1,
                         only=args.only or None, on_attempt=_progress(args))
    return _report_outcomes(args, pkg, outcomes)


def cmd_loop(args: argparse.Namespace) -> int:
    rep = _scan(args)
    pkg = PortPackage.load(args.port)
    if args.command:
        drafter = CommandDrafter(shlex.split(args.command))
    else:
        drafter = OpenAICompatDrafter(args.model_url, args.model, temperature=args.temperature,
                                      allow_remote=args.allow_remote, timeout=args.model_timeout,
                                      max_tokens=args.max_tokens or None,
                                      template_kwargs=_kv(args.template_kwarg))
    judge = Judge(_toolchain(args), pkg, Path(rep.path), _config(args), report=rep)
    outcomes = graft_all(rep, pkg, drafter, judge, max_attempts=args.attempts,
                         only=args.only or None, on_attempt=_progress(args))
    if args.corpus:
        write_corpus(rep, pkg, args.corpus, outcomes=list(outcomes.values()))
    return _report_outcomes(args, pkg, outcomes)


def cmd_check(args: argparse.Namespace) -> int:
    rep = _scan(args)
    pkg = PortPackage.load(args.port)
    tc = _toolchain(args)
    chk = tc.check(pkg.root)
    if not chk.ok:
        print(chk.summary(), file=sys.stderr)
        return 1
    built = tc.build_cdylib(pkg.root, pkg.root / "build", pkg.name)
    if not built.ok or built.library is None:
        print(built.output, file=sys.stderr)
        return 1
    from .bloodtransplant.layout import check_layout

    cfg = _config(args)
    if built.header is not None:
        bad = check_layout(rep, built.header, pkg.root / "build", cfg.include_dirs, cfg.defines)
        if bad:
            print("Blood struct layout differs from C:\n" + bad, file=sys.stderr)
            return 1
    results = {}
    failed = 0
    for name in pkg.names("drafted", "verified", "differs"):
        if args.only and name not in args.only:
            continue
        fn = rep.function(name)
        v = check_function(fn, rep.path, DylibCandidate(built.library, fn), cfg,
                           links=rep.links)
        results[name] = v.to_dict()
        if v.ok:
            pkg.set_status(name, "verified", verdict=v.to_dict())
        else:
            failed += 1
            pkg.set_status(name, "differs" if v.status == "differs" else pkg.status(name),
                           verdict=v.to_dict())
    pkg.save()
    lines = [f"{n:<20} {r['status']:<9} {r['reason']}" for n, r in results.items()]
    _out(args, results, "\n".join(lines) or "nothing to check")
    return 1 if failed else 0


def cmd_prompt(args: argparse.Namespace) -> int:
    rep = _scan(args)
    fn = rep.function(args.function)
    callees = {c: rep.function(c).blood_signature or ""
               for c in rep.graph.callees(fn.name) if c != fn.name}
    req = DraftRequest(fn, callees, report=rep)
    print(json.dumps({"function": fn.name, "messages": req.messages()}, indent=2))
    return 0


def cmd_corpus(args: argparse.Namespace) -> int:
    rep = _scan(args)
    pkg = PortPackage.load(args.port)
    counts = write_corpus(rep, pkg, args.out, formats=args.format or FORMATS)
    _out(args, counts, "\n".join(f"{k}.jsonl: {v} records" for k, v in counts.items()))
    return 0


def cmd_transplant(args: argparse.Namespace) -> int:
    rep = _scan(args)
    pkg = PortPackage.load(args.port)
    plan = plan_transplant(rep, pkg, args.out, set(args.only) if args.only else None)
    from .blood import SHARED_SUFFIX

    lib = f"{pkg.root / 'build'}/lib{pkg.name}{SHARED_SUFFIX}"
    text = (f"routed to Blood: {', '.join(plan.routed) or 'nothing'}\n"
            f"wrote {plan.files['source']}\n      {plan.files['header']}\n"
            f"      {plan.files['plan']}\n\nBuild your program with "
            f"{Path(plan.files['source']).name} instead of {Path(rep.path).name}, and link "
            f"{lib}.\nSet CROSSMATCH_TRANSPLANT=off to run the original C.")
    _out(args, plan.to_dict(), text)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    import shutil
    import subprocess
    import tempfile

    checks: dict[str, Any] = {"crossmatch": __version__}
    clang = shutil.which("clang")
    checks["clang"] = clang or "missing"
    if clang:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "t.c"
            src.write_text("int main(void){return 0;}\n")
            ok = subprocess.run([clang, "-fsanitize=address,undefined", str(src), "-o",
                                 str(Path(tmp) / "t")], capture_output=True).returncode == 0
            checks["sanitizers"] = "ok" if ok else "unavailable"
    tc = Toolchain.find(args.blood)
    checks["blood"] = f"{tc.version} at {tc.path}" if tc else "missing"
    checks["blood_supported"] = bool(tc and tc.supported)
    checks["sandbox"] = "sandbox-exec" if shutil.which("sandbox-exec") else "none"
    _out(args, checks, "\n".join(f"{k:<16} {v}" for k, v in checks.items()))
    return 0 if clang and tc else 1


# -- parser ---------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crossmatch", description=__doc__.split("\n\n")[0])
    p.add_argument("--version", action="version", version=f"crossmatch {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser, source: bool = True) -> None:
        if source:
            sp.add_argument("source", type=Path, help="C source file")
        sp.add_argument("-I", "--include", action="append", default=[], help="include dir")
        sp.add_argument("-D", "--define", action="append", default=[], help="preprocessor define")
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        sp.add_argument("--blood", help="path to the blood compiler")
        if source:
            sp.add_argument("--shape", action="append", default=[], metavar="FN.PARAM=SPEC",
                            help="pointer shape override: len:NAME, fixed:N, cstring or single")
            sp.add_argument("--link", action="append", default=[], type=Path, metavar="FILE",
                            help="another C file of the program; calls into it are imported")

    def checking(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--seed", type=int, default=0)
        sp.add_argument("--inputs", type=int, default=200, help="random inputs per function")
        sp.add_argument("--timeout", type=float, default=2.0, help="seconds per call")
        sp.add_argument("--ulps", type=int, default=0, help="float tolerance in ULPs (0 = exact)")
        sp.add_argument("--domain", action="append", metavar="FN.PARAM=LO:HI",
                        help="restrict a parameter's inputs, e.g. fib.n=0:25")
        sp.add_argument("--only", action="append", default=[], metavar="FUNCTION")

    sp = sub.add_parser("scan", help="what can be ported, and why the rest cannot")
    common(sp)
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("graph", help="the behavior graph")
    common(sp)
    sp.add_argument("--format", choices=["text", "mermaid", "json"], default="text")
    sp.add_argument("--port", type=Path, help="colour nodes by port status")
    sp.set_defaults(func=cmd_graph)

    sp = sub.add_parser("prime", help="write a Blood port package of trapping stubs")
    common(sp)
    sp.add_argument("port", type=Path)
    sp.add_argument("--name", help="Blood package name")
    sp.set_defaults(func=cmd_prime)

    sp = sub.add_parser("draft", help="fill bodies by rule, keep what verifies")
    common(sp)
    sp.add_argument("port", type=Path)
    checking(sp)
    sp.set_defaults(func=cmd_draft)

    sp = sub.add_parser("loop", help="fill the rest with a model, judged by blood and C")
    common(sp)
    sp.add_argument("port", type=Path)
    checking(sp)
    sp.add_argument("--model-url", default="http://127.0.0.1:8080",
                    help="OpenAI-compatible server (llama-server, llama.blood, vLLM)")
    sp.add_argument("--model", default="local")
    sp.add_argument("--temperature", type=float, default=0.0)
    sp.add_argument("--max-tokens", type=int, default=4096,
                    help="cap on generated tokens, reasoning included (0 = no cap)")
    sp.add_argument("--model-timeout", type=float, default=900.0, help="seconds per request")
    sp.add_argument("--template-kwarg", action="append", default=[], metavar="KEY=VALUE",
                    help="chat template variable, e.g. reasoning_strength=low (Muse Glimmer)")
    sp.add_argument("--allow-remote", action="store_true",
                    help="allow sending source code to a non-loopback server")
    sp.add_argument("--command", help="drafter command: chat JSON on stdin, reply on stdout")
    sp.add_argument("--attempts", type=int, default=4)
    sp.add_argument("--corpus", type=Path, help="also write corpora here, including repairs")
    sp.set_defaults(func=cmd_loop)

    sp = sub.add_parser("check", help="re-verify drafted and verified functions")
    common(sp)
    sp.add_argument("port", type=Path)
    checking(sp)
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("prompt", help="chat messages for one function (JSON)")
    common(sp)
    sp.add_argument("function")
    sp.set_defaults(func=cmd_prompt)

    sp = sub.add_parser("corpus", help="SLM corpora from verified work")
    common(sp)
    sp.add_argument("port", type=Path)
    sp.add_argument("out", type=Path)
    sp.add_argument("--format", action="append", choices=list(FORMATS))
    sp.set_defaults(func=cmd_corpus)

    sp = sub.add_parser("transplant", help="route callers to verified ports")
    common(sp)
    sp.add_argument("port", type=Path)
    sp.add_argument("out", type=Path)
    sp.add_argument("--only", action="append", default=[], metavar="FUNCTION")
    sp.set_defaults(func=cmd_transplant)

    sp = sub.add_parser("doctor", help="check clang, sanitizers and Blood")
    common(sp, source=False)
    sp.set_defaults(func=cmd_doctor)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except KeyError as exc:
        print(f"crossmatch: no function named {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"crossmatch: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
