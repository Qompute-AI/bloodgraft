<p align="center">
  <img src="assets/qompute-ai-logo.png" alt="Qompute AI" width="96">
</p>

<h1 align="center">Crossmatch</h1>

<p align="center">
  <b>Verified C-to-Blood porting, one function at a time.</b><br>
  A sanitized C oracle and the Blood compiler decide. Models only propose.
</p>

<p align="center">
  <a href="https://qompute-ai.github.io/bloodgraft/">Site</a> ·
  <a href="docs/design.md">Design</a> ·
  <a href="docs/integration.md">Integration</a> ·
  <a href="deploy/README.md">Model deployment</a> ·
  <a href="features/">Behavior specs</a>
</p>

---

Crossmatch ports C functions to [Blood](https://blood-lang.org) and keeps only the ports
that behave exactly like the original. Each C function is compiled with AddressSanitizer
and UndefinedBehaviorSanitizer and run on generated inputs. The Blood port has to agree with
it on every input for which C is defined. A port that does not compile, traps, crashes,
hangs or returns one wrong bit is rejected with the reason, and the function stays a
trapping stub.

The name comes from transfusion, where donor and recipient blood are crossmatched before
anything is given. The three namespaces follow the same steps:

| Namespace | Step | What it does |
|---|---|---|
| `crossmatch.bloodtyping` | Blood typing | Reads the clang AST, maps C types to fixed-width Blood types, decides what is portable and why the rest is not, and builds the behavior graph |
| `crossmatch.bloodgraft` | The graft | Writes Blood bodies, mechanically by rule or by a language model in a loop judged by the compiler and the oracle |
| `crossmatch.bloodtransplant` | The transplant | Proves the graft against the sanitized C oracle, then generates proxies that route every caller of the C symbol to the Blood export |

Every verified port, and every rejected attempt paired with its exact rejection, is also
written out as a language-aware corpus for small models.

> **Status: early.** Blood is pre-alpha (Crossmatch is tested with Blood 0.0.25), and so is
> Crossmatch. Agreement on generated inputs is strong evidence, not a proof. Scalar
> functions are supported today. Pointers, structs, globals and I/O are reported as blockers.

## What a run looks like

On [`tests/fixtures/c/arith.c`](tests/fixtures/c/arith.c), 22 functions:

```text
$ crossmatch scan arith.c
portable  add32                fn add32(a: i32, b: i32) -> i32
portable  gcd                  fn gcd(a: u32, b: u32) -> u32
blocked   bump                 fn bump() -> i32  global-state: reads or writes `g_counter`
blocked   say                  fn say(x: i32) -> i32  external-call: calls `printf`
...
17 of 22 functions can be ported.

$ crossmatch prime arith.c port/                # trapping stubs, one file per function
$ crossmatch draft arith.c port/ --domain fib.n=0:25
16 of 17 portable functions are verified.       # by rule, each one checked against C
$ crossmatch loop  arith.c port/ --model-url http://127.0.0.1:8080 \
      --template-kwarg reasoning_strength=medium
gcd                  verified after 1 attempt(s)  # written by Muse Glimmer, judged by blood + C
$ crossmatch transplant arith.c port/ out/       # callers now reach Blood; C is one env var away
```

That is a real run on an M4 Max. The model was Muse Glimmer 30B, Q4_K_M, served by upstream
llama.cpp. Its `gcd` agreed with the sanitized C on all 467 generated inputs. The deliberate
traps in the fixture behaved as intended: `shl32(1, 40)` and `div32(1, 0)` are undefined in
C, so those inputs were skipped and counted, not compared.

## Install

Requirements: macOS 15+ on Apple Silicon (Linux works for scanning and the oracle), Xcode
Command Line Tools (clang with sanitizers), Python 3.11+.

```sh
git clone https://github.com/Qompute-AI/bloodgraft && cd bloodgraft
make venv          # .venv with crossmatch and the dev tools
make toolchain     # Blood 0.0.25 into .toolchain/, SHA-256 checked
.venv/bin/crossmatch doctor
make demo          # scan, prime, draft, loop (scripted), corpus, transplant
```

## How it decides

```mermaid
flowchart LR
  C[C source] --> T[BloodTyping<br/>clang AST, types, blockers,<br/>behavior graph]
  T --> P[Port package<br/>trapping stubs]
  P --> G[BloodGraft<br/>rules or model]
  G --> B{blood check<br/>blood build}
  B -- diagnostic --> G
  B --> O{Oracle<br/>ASan + UBSan,<br/>forked per input}
  O -- smallest counterexample --> G
  O -- agrees --> V[verified]
  V --> X[BloodTransplant<br/>proxies keep the C symbol]
  V --> K[(SLM corpus)]
```

* **Undefined behavior is never held against a port.** Signed overflow, shifts past the
  width, division by zero, out-of-range float conversion and out-of-bounds reads are caught
  by the sanitizers and excluded. Every input runs in a fresh forked child, because UBSan in
  recover mode reports each source location only once.
* **Results are compared bit for bit.** Floats travel as IEEE-754 bit patterns, `0.0` and
  `-0.0` differ, and all NaNs are equal. `--ulps N` relaxes this explicitly.
* **Constant answers prove nothing.** If C returns the same value on every usable input, the
  verdict is `unproven`, not `matched`.
* **Ports run out of process.** A port that segfaults or loops forever is a failing input,
  not a dead checker.
* **Callees first.** The behavior graph orders work so a function is only judged once its
  callees are verified.

The rules are in [`docs/design.md`](docs/design.md) and the decisions in [`docs/adr/`](docs/adr/).

## Commands

| Command | Does |
|---|---|
| `crossmatch scan FILE.c` | What can be ported, and why the rest cannot |
| `crossmatch graph FILE.c [--format mermaid]` | Porting layers, recursion, call edges |
| `crossmatch prime FILE.c PORT/` | A Blood package of trapping stubs and a manifest. Never overwrites a body |
| `crossmatch draft FILE.c PORT/` | Rule-based bodies, each verified |
| `crossmatch loop FILE.c PORT/` | Model-written bodies, judged, with feedback, up to `--attempts` |
| `crossmatch check FILE.c PORT/` | Re-verify everything against the current C |
| `crossmatch prompt FILE.c FN` | The exact chat messages for one function, as JSON |
| `crossmatch corpus FILE.c PORT/ OUT/` | `chat`, `alpaca`, `pairs`, `repairs`, `graph` JSONL |
| `crossmatch transplant FILE.c PORT/ OUT/` | Proxies, header and plan for routing callers to Blood |
| `crossmatch doctor` | clang, sanitizers, sandbox, Blood |

Every command takes `--json`. Check options: `--seed`, `--inputs`, `--timeout`, `--ulps`,
`--domain FN.PARAM=LO:HI`, `--only FN`.

## Models

Any OpenAI-compatible server works (`--model-url`). So does any command that reads chat JSON
on stdin and writes the reply to stdout (`--command`). Model servers must be on loopback
unless you pass `--allow-remote`, because the prompt contains your source.

The project's own deployment serves **Muse Glimmer** (`muse-glimmer` architecture) with
upstream llama.cpp, pinned in [`deploy/llama/llama.cpp.lock`](deploy/llama/llama.cpp.lock):

```sh
deploy/llama/fetch.sh && deploy/llama/build.sh   # upstream llama.cpp into .vendor/
deploy/serve.sh start                            # 127.0.0.1:8080, model from deploy/model/model.env
deploy/smoke.sh                                  # the whole pipeline with the real model
```

See [`deploy/README.md`](deploy/README.md) for settings and measured speeds.

## Corpora

`crossmatch corpus` and `crossmatch loop --corpus` write JSONL that trainers and SLM runtimes
read directly:

* `chat.jsonl` contains `{"messages": [system, user, assistant]}` records. The system message
  is the Blood primer, so a model needs no prior Blood. MLX-LM, llama.cpp fine-tuning, TRL
  and Axolotl read it.
* `repairs.jsonl` contains multi-turn records: the failed body, the exact compiler or oracle
  message, then the accepted fix.
* `pairs.jsonl` contains C, Blood body, full Blood function, both signatures and features,
  for retrieval and evaluation.
* `graph.jsonl` has one record per function: callers, callees, layer, blockers and status,
  so an agent can plan a whole file.
* `alpaca.jsonl` is the same content for older stacks.

Every record carries `meta` with the toolchain, the primer version, the source hash and the
verdict numbers, so a dataset can be filtered by how strongly each example was checked.

## Tests

The project was built test-first. Behavior is specified in Gherkin under
[`features/`](features/) and run with pytest-bdd, alongside unit and property tests
(Hypothesis).

```sh
make test        # 141 tests; the @blood scenarios compile and run real Blood
make test-fast   # without the Blood toolchain
```

## Limits

* Scalar parameters and results only: integers up to 64 bits, `float`, `double`, `bool`.
* The oracle runs the C code under test. Use it on code you trust. It runs under a macOS
  sandbox profile that denies the network and writes outside its work directory.
* Plain `char` is reported, not guessed, because its signedness is platform-defined.
* Blood changes often. Ports name the toolchain they were verified with.

## License

MIT, © 2026 Qompute AI. Blood is by [Anomaly](https://github.com/anomalyco/blood).
llama.cpp is by [ggml-org](https://github.com/ggml-org/llama.cpp). Neither is affiliated
with this project.
