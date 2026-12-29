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
> Crossmatch. Agreement on generated inputs is strong evidence, not a proof.

## What it ports

| C | Blood |
|---|---|
| scalars (`int8_t` to `uint64_t`, `float`, `double`, `bool`, `char`) | `i8` to `u64`, `f32`, `f64`, `bool` |
| `const T *p` / `T *p` with a length parameter | `p: [T]` / `mut p: [T]` |
| `const char *s` | `s: [i8]`, including its NUL |
| `T *q` used as one value | `mut q: [T]` of length 1 |
| `T p[N]` parameters, and `&local` passed to one of them | `[T]` of length N; a local is boxed and copied back |
| `p + off`, `&p[k]` and array fields `q->lane` passed as pointers | subslices `p[off..]` and fields `q.lane` |
| structs by value, `const S *`, `S *`, and returned | `@repr(C)` structs: `s: S`, `mut s: S`, `-> S` |
| mutable globals | fields of `mut g: Globals` |
| `static const T table[N]` | `const TABLE: [T; N]` |
| `printf`, `fprintf`, `puts`, `putchar`, `getchar`, ... on stdin, stdout, stderr | `needs { CIo }` |
| enums | the integer type C gives them (`u32` with no negative value, else `i32`), constants inlined |
| `memset`, `memcpy`, `memmove`, `memcmp`, `strlen`, `strcmp`, `strncmp`, `sizeof` | loops and helpers with the C results |
| `fabs`, `sqrt`, `floor`, `ceil`, `trunc`, `isfinite`, `isnan`, `isinf` (`f` variants too) | Blood's exact IEEE operations |
| calls into another file of the program (`--link FILE`) | the callee is imported and checked against its own file |
| `if (p == NULL) return ERR;` | dropped: ports never see NULL; the proxy sends NULL calls to C |

Each shape's C ABI was checked against Blood's own `--emit-header` output, and the struct
layouts are checked again after every build. [ADR 0005](docs/adr/0005-pointers-structs-globals-io.md)
has the rules and what is still blocked: pointer returns, pointers inside structs, unions,
bit-fields, `static` locals, `goto`, allocation and file I/O. `sin`, `pow` and other libm
functions whose results differ between libraries are not ported.

### On a real code base
Of the 1917 C functions in sentientNS, 353 are portable file by file, and 371 when each file
is linked with the files that define its callees ([ADR 0006](docs/adr/0006-cross-file-calls.md)).
Of the 259 portable functions in 14 kernel files (`scw.c`, `atomic_frame.c`,
`quaternion_kernel.c` and others), 217 are drafted by rule and verified against C. 31 are not
drafted yet (local pointers, `continue` in a `for` loop, `__int128`, compound literals). 11
compile but are left unverified because their inputs gave too little evidence; none
disagreed with C. The largest remaining gains are pointer parameters, global state and
pointer returns.

## What a run looks like

On [`tests/fixtures/c/mem.c`](tests/fixtures/c/mem.c), 20 functions using buffers, strings,
structs, globals, a lookup table and stdio:

```text
$ crossmatch scan mem.c
portable  count_byte    fn count_byte(buf: [u8], len: u64, c: u8) -> u64
portable  box_grow      fn box_grow(mut b: BoxT, d: i32)
portable  tick          fn tick(mut g: Globals) -> i32
portable  report        fn report(name: [i8], v: i32) needs { CIo }
blocked   identity_ptr  int * identity_ptr(int * p)  pointer-return: returns `int *`
...
17 of 20 functions can be ported.

$ crossmatch prime mem.c port/        # stubs, struct types, Globals, the I/O shim
$ crossmatch draft mem.c port/        # 17 of 17 drafted by rule, each verified against C
$ crossmatch transplant mem.c port/ out/
```

The rules drafted all 17. Each one compiled, passed the layout check, and agreed with the
sanitized C on its return value, its mutable parameters, its globals, and its stdout and
stderr. A test program built against the transplanted file prints the same with
`CROSSMATCH_TRANSPLANT` on and off. The overlapping call `add_into(d, d, 3)` and a `NULL`
buffer fall back to C in the proxy, as designed.

For what the rules cannot express, a model writes the body. On
[`tests/fixtures/c/hard.c`](tests/fixtures/c/hard.c) there is pointer arithmetic over a string,
a `switch`, an assignment inside a loop condition reading stdin, and `buf[i++] = buf[--j]`.
Muse Glimmer 30B (Q4_K_M, upstream llama.cpp, M4 Max) ported all four:

```text
$ crossmatch loop hard.c port/ --model-url http://127.0.0.1:8080 \
      --template-kwarg reasoning_strength=medium --corpus corpus/
count_lines          verified after 2 attempt(s)
count_words          verified after 1 attempt(s)
reverse              verified after 1 attempt(s)
vowel_class          verified after 1 attempt(s)
```

The first `count_lines` used `let n = n + 1i32` inside the loop, which declares a new `n`
instead of updating the old one, so the loop never ended. The worker reported the hang. The
feedback named the smallest failing input (stdin `"0\n"`), and the second attempt assigned
correctly. That exchange is now a record in `repairs.jsonl`, and the primer states the rule.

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

Every command takes `--json`. Commands that take `FILE.c` also take `--link OTHER.c` (repeat
it) for the other files of the program whose functions `FILE.c` calls. Check options: `--seed`, `--inputs`, `--timeout`, `--ulps`,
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
make test        # 267 tests; the @blood scenarios compile and run real Blood
make test-fast   # without the Blood toolchain
```

## Limits

* See "What it ports" for the supported shapes. Inputs never pass `NULL`, so a C branch for
  `NULL` is not compared; the proxy sends `NULL` calls to C.
* The oracle runs the C code under test. Use it on code you trust. It runs under a macOS
  sandbox profile that denies the network and writes outside its work directory.
* Plain `char` takes the platform's signedness (signed on Apple arm64). A port is verified for
  the platform it was checked on.
* Blood changes often. Ports name the toolchain they were verified with.

## License

MIT, © 2026 Qompute AI. Blood is by [Anomaly](https://github.com/anomalyco/blood).
llama.cpp is by [ggml-org](https://github.com/ggml-org/llama.cpp). Neither is affiliated
with this project.
