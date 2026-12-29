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
* Types are resolved through typedefs and records (`types.py`). Scalars map to fixed-width
  Blood types for LP64 (`long` is 64 bits). Plain `char` takes the platform's signedness,
  which is signed on Apple arm64 and recorded in the manifest. Structs with scalar,
  nested-struct and fixed-array fields become `@repr(C)` Blood structs. Unions, bit-fields,
  flexible arrays, pointer fields, `long double` and `__int128` are blockers.
* Every parameter gets a **shape** (ADR 0005): `scalar`, `struct` (by value, `const *`, or
  `*`), `buffer` (a slice whose length comes from a length parameter, constant indices,
  single-element use, or `--shape`), or `cstring` (a NUL-terminated `const char *`, passed with
  its NUL). A pointer whose extent cannot be determined is `pointer-length-unknown`, and the
  message names the `--shape` override.
* File-scope variables are classified. `const` integers with literal initializers are inlined.
  `const` scalar arrays with literal initializers become Blood constants. Every other global
  a port touches becomes a field of one `Globals` struct, passed as `mut g`. Pointer globals
  and `const` globals whose initializer cannot be evaluated are `global-state`.
* A body is walked for state and effects. `printf`, `fprintf`, `puts`, `fputs`, `putchar`,
  `fputc`, `putc`, `fwrite` and `fflush` on stdout or stderr, and `getchar`, `getc` and `fgetc`
  on stdin, make the function `needs { CIo }`. Other streams are `file-io`. Each of these is
  a blocker with a code and a detail: `static` locals, external calls other than the libc
  memory, string and exact libm functions and the functions of linked files, calls through
  pointers, `goto`, inline assembly, pointer returns.
* Blockers propagate: a function that calls a blocked function is `calls-blocked`. So do
  the needs for `Globals` and `CIo`, because Blood checks `needs` across calls.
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
* `types.blood` holds the structs, `Globals` and constant tables. `crossmatch_io.blood` and
  `crossmatch_io.c` are the I/O service and its C shim, compiled into the package with
  `Ffi.common.c_sources`. The shim writes through `stdio` in a program and captures during
  checks, controlled through the `cm__io_*` exports.
* `crossmatch.json` records the source hash, toolchain, and per-function status, verdict and
  attempts. Priming again never overwrites a body. If the C source changed, statuses drop
  back to `drafted` for re-verification.

### BloodGraft (`crossmatch.bloodgraft`)

* **Rules** (`rules.py`) have two translators. The expression translator turns `if`/`return`
  bodies into one Blood expression. The statement translator handles locals, assignments,
  compound assignments (through clang's computation types), `++`/`--`, `if`, `while`, `do`,
  `for`, `break`, `continue`, early `return`, slices, struct fields, `Globals`, constant
  tables, calls to other ports, and `printf`-family output with literal formats. Assigned
  parameters are copied to locals first, because Blood parameters are read borrows. clang
  makes every implicit conversion an explicit cast node, so C's integer promotions come out
  of the AST. `switch`, assignments inside expressions, `++` inside indices, pointer
  arithmetic and `continue` in a `for` with an increment raise `Unsupported` and wait for a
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
functions, file-scope globals and the exact shipped code. `main` is renamed. The harness is
built with `-fsanitize=address,undefined,float-cast-overflow -fno-sanitize-recover=all
-ffp-contract=off` and cached by content hash. It reads every case from a file, allocates
each buffer at exactly its length, so ASan sees a read past the end, and sets the globals.
Then it forks one child per case. The child gets a stdin pipe holding the case's input and
its own stdout and stderr files. Sanitizer reports go to per-process logs (`log_path`), and
`abort_on_error=0` keeps the macOS crash reporter out of the way. The child writes the
observation, meaning the return value, the mutable parameters and the globals after the call, to
a pipe. Each case is `ok`, `ub`, `crash` or `hang`. The harness runs under `sandbox-exec` with
no network and no writes outside its work directory.

**Codec.** `codec.py` defines one text format for cases and observations, shared by the
oracle, the worker and the comparison. Observations decode into labelled leaves
(`return.x`, `out[3]`, `g.hist[2]`, `stdout`), so the first difference is reported by name.

**Layout.** After every build, `layout.py` compiles a C file that includes the source and
Blood's header, and `_Static_assert`s `sizeof` and each `offsetof` for every struct and for
the C mirror of `Globals`.

**Inputs.** Boundaries of each type come first (min, max, 0, ±1, powers of two and their
neighbors; for floats ±0, ±inf, NaN, subnormals). Seeded random values follow, a third of
them tied to an earlier argument so equality branches run. For other shapes, the first case
starts from the C initializers of the globals. Buffer lengths favor 0, 1, 2, 3, 7, 8 and 16,
plus random lengths up to 64. Byte buffers, strings and stdin are half printable text.
Cases are deduplicated by encoding. `--domain` narrows a parameter, including a length.

**Candidate.** The Blood cdylib is called from a worker process through ctypes, with the ABI
that `blood build --emit-header` gives: slices as `(ptr, len)`, structs by value or pointer,
`Globals` by pointer, and I/O through the shim's capture mode. After each call the worker
reads `blood_last_trap_code()`. A crash or hang kills the worker, and the next case starts a
new one.

**Verdict.**

| Status | Meaning |
|---|---|
| `matched` | Agrees on every usable input, with at least 16 usable inputs and at least 2 distinct C results |
| `differs` | At least one usable input disagrees, traps, crashes or hangs. The smallest such input is reported |
| `unproven` | Too few usable inputs, or C's answer never varied |
| `error` | Missing export, unloadable library, oracle build failure, blocked function |

**Proxy.** The transplanted copy of the source renames each verified definition to
`crossmatch_c_<name>`, puts the proxy's prototype just before it, and appends proxies with
the original names and C types after every type definition. A proxy calls `cm_<name>`
unless `CROSSMATCH_TRANSPLANT=off`. It falls back to the C original when a pointer is
`NULL`, a signed length is negative, or a mutable buffer overlaps another pointer argument.
Blood traps on all three, and C accepts them. Globals are copied into the C mirror of
`Globals` and back around the call. Static functions get static proxies.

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

* Still blocked: pointer returns, pointers inside structs, `void *`, pointers to pointers,
  function pointers, unions, bit-fields, `static` locals, `goto`, `setjmp`, allocation and
  file I/O. Inputs never pass `NULL`, so a `NULL` branch in C is not compared. The proxy
  routes `NULL` calls to C.
* Agreement on samples is not equivalence. Blood's model checker (`pkg/verify`) could prove
  small finite domains.
* Calls into other files are imported one level deep, and only when the callee does not use
  its own file's globals ([ADR 0006](adr/0006-cross-file-calls.md)).
* libm functions other than the exact IEEE ones (`sin`, `exp`, `pow`) are blocked, because
  their last bit differs between libraries.
