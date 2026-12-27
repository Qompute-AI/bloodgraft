# Design

## Goal

Replace C functions with Blood functions that behave identically wherever C is defined, and
produce, as a side effect, training data that teaches small models to do the same.

## Pipeline

```
C source ──► BloodTyping ──► Port package ──► BloodGraft ──► judges ──► verified ──► BloodTransplant
              scan, types     stubs, manifest   rules | model   blood       │            proxies, plan
              blockers, graph                                   oracle      └──► corpus
```

### BloodTyping (`crossmatch.bloodtyping`)

* `clang -Xclang -ast-dump=json` is the only C front end. Locations in the JSON dump are
  delta-compressed, so `clang.py` replays the dump in order to attach a file and byte range
  to every node. Declarations from headers are dropped.
* Types are resolved through the typedef chain to a base C type, then mapped to a fixed-width
  Blood type for LP64 (`long` is 64 bits). Pointers, records, `long double`, `__int128`,
  `volatile` and plain `char` have no faithful scalar mapping and become blockers.
* A body is walked for state and effects. Each of these is a blocker with a code and a detail:
  references to non-parameter variables (`global-state`), `static` locals (`static-local`),
  calls outside the unit (`external-call`), calls through pointers (`indirect-call`), `goto`,
  inline assembly. `const` integer globals with literal initializers are not state: their
  values are recorded and inlined.
* Blockers propagate: a function that calls a blocked function is `calls-blocked`.
* The **behavior graph** holds in-unit call edges. Tarjan's algorithm gives strongly connected
  components, and from them recursion and porting layers. Layer 0 has no in-unit callees.
  Each later layer depends only on earlier ones, and a recursive group shares one layer.

### The port package (`crossmatch.bloodgraft.port`)

One Blood package per C file:

* `fn_<name>.blood` holds the plain function between `crossmatch:body-begin/end` markers,
  plus `@export("cm_<name>") pub fn cm_<name>(...) { <name>(...) }`. Blood lets only
  same-package code reach an export, so exports delegate to a plain function that other
  ports can call.
* Unsigned arithmetic (`+ - * <<`, unary `-`) gets `@overflow(wrap)`, because C unsigned
  arithmetic wraps and Blood traps by default.
* A stub is `assert false` followed by a typed zero. An unported function can never return
  a plausible wrong answer.
* `crossmatch.json` records the source hash, toolchain, and per-function status, verdict and
  attempts. Priming again never overwrites a body. If the C source changed, statuses drop
  back to `drafted` for re-verification.

### BloodGraft (`crossmatch.bloodgraft`)

* **Rules** (`rules.py`) translate expression-bodied and early-return functions: arithmetic,
  comparisons, logic, ternaries, casts, calls and constants. clang makes every implicit
  conversion an explicit cast node, so C's usual arithmetic conversions come out of the AST
  and need no reimplementation. Loops and anything else raise `Unsupported` and wait for a
  model.
* **The loop** (`loop.py`) asks a drafter for a body, extracts it from whatever the model
  wrote, writes it, and calls the judge. A rejection's exact text goes into the next request.
  After the last failure the previous body or stub is restored. Every attempt is stored in
  the manifest.
* **Drafters**: `RuleDrafter`, `ScriptedDrafter` (tests, replay), `CommandDrafter`,
  `OpenAICompatDrafter` (loopback by default, `max_tokens`, `chat_template_kwargs`). A
  drafter error (timeout, refused connection) is a failed attempt.

### BloodTransplant (`crossmatch.bloodtransplant`)

**Oracle.** A generated harness `#include`s the original file, which gives it `static`
functions and the exact shipped code. `main` is renamed. The harness is built with
`-fsanitize=address,undefined,float-cast-overflow -fno-sanitize-recover=all
-ffp-contract=off` and cached by content hash. It reads all inputs, then forks a child per
input with a per-case timeout. Each result is `ok`, `ub`, `crash` or `hang`. It runs under
`sandbox-exec` with no network and no writes outside its work directory.

**Inputs.** Boundaries of each type come first (min, max, 0, ±1, powers of two and their
neighbors; for floats ±0, ±inf, NaN, subnormals). Seeded random values follow, a third of
them tied to an earlier argument so equality branches run. Cases are deduplicated by
encoding. `--domain` narrows a parameter, for example for naive `fib`.

**Candidate.** The Blood cdylib is called from a worker process through ctypes, using the
header that `blood build --emit-header` writes. After each call the worker reads
`blood_last_trap_code()`. A crash or hang kills the worker, and the next case starts a new one.

**Verdict.**

| Status | Meaning |
|---|---|
| `matched` | Agrees on every usable input, with at least 16 usable inputs and at least 2 distinct C results |
| `differs` | At least one usable input disagrees, traps, crashes or hangs. The smallest such input is reported |
| `unproven` | Too few usable inputs, or C's answer never varied |
| `error` | Missing export, unloadable library, oracle build failure, blocked function |

**Proxy.** The transplanted copy of the source renames each verified definition to
`crossmatch_c_<name>` and appends a proxy with the original name and C types. The proxy
calls `cm_<name>` unless `CROSSMATCH_TRANSPLANT=off`. Static functions get static proxies.
Forward declarations after the includes let earlier callers see the proxies.

## Corpus (`crossmatch.corpus`)

Records come only from `verified` entries or from loops that ended verified after a
rejection. See the README for formats. `meta` carries the evidence.

## Threat model

* **The C under test runs.** It runs in a sandboxed, sanitized, forked harness. Treat it as
  trusted code; Crossmatch is not a malware sandbox.
* **Source privacy.** Prompts contain source. Drafters refuse non-loopback servers unless
  told otherwise, and `serve.sh` binds loopback.
* **Model output is untrusted.** It only ever becomes a function body in the port package,
  and it reaches nothing until Blood compiles it and the oracle agrees with it. Blood's
  capability system keeps a port with no `needs` clause from doing I/O.

## Known gaps

* Scalars only. Pointers and structs need an ownership model across the ABI (Blood slices
  are `(ptr, len)`, structs `@repr(C)`) and a way to compare memory effects.
* Agreement on samples is not equivalence. Blood's model checker (`pkg/verify`) could prove
  small finite domains.
* Single translation unit at a time; cross-file call graphs are not merged yet.
