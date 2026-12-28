# Integration

## Into a C project

Crossmatch works per translation unit and never edits your sources.

```sh
crossmatch scan    src/parse.c -I include
crossmatch prime   src/parse.c ports/parse
crossmatch draft   src/parse.c ports/parse -I include
crossmatch loop    src/parse.c ports/parse -I include --model-url http://127.0.0.1:8080
crossmatch transplant src/parse.c ports/parse build/transplant
```

To switch the program to Blood, build `build/transplant/parse.crossmatch.c` in place of
`src/parse.c` and link the port library:

```make
OBJS := $(filter-out src/parse.o,$(OBJS)) build/transplant/parse.crossmatch.o
LDFLAGS += -Lports/parse/build -lparse_port -Wl,-rpath,@loader_path/../ports/parse/build
```

Callers keep calling `parse_header(...)`. The proxy calls `cm_parse_header` in Blood, or the
renamed original when `CROSSMATCH_TRANSPLANT=off` is set. Run your test suite both ways.

### Pointers, structs, globals and I/O

`crossmatch scan` prints the Blood signature it chose for each function, using the shapes
in [ADR 0005](adr/0005-pointers-structs-globals-io.md). When it cannot tell how many
elements a pointer reaches, it blocks the function and names the fix:

```text
blocked   sum_unknown   pointer-length-unknown: param `p`: cannot tell how many elements
          `const int *` points to; pass --shape sum_unknown.p=len:PARAM, fixed:N, cstring or single
```

Overrides are `FUNCTION.PARAM=len:OTHER_PARAM`, `fixed:N`, `cstring` or `single`. Give them to
`prime`, which stores them in the port's manifest so later commands use them too:

```sh
crossmatch prime src/sum.c ports/sum --shape sum_unknown.p=fixed:8
```

The proxy keeps the C behavior where Blood would trap. It calls the original C function when
a pointer argument is `NULL`, a signed length is negative, or a mutable buffer overlaps
another pointer argument. Globals are copied into Blood and back around each call. Output
goes through the process's own `stdio`, so lines from C and from Blood stay in order.

To gate CI, run `crossmatch check src/parse.c ports/parse`. It exits non-zero when any
drafted or verified port disagrees with the current C, so a change to the original that the
port did not follow fails the build.

## With small language models

### Serving

* **llama.cpp** (`llama-server`): `--model-url http://127.0.0.1:8080`. Pass chat template
  variables with `--template-kwarg`, for example `reasoning_strength=medium` for Muse Glimmer.
* **llama.blood**, **vLLM**, **LM Studio**, **Ollama** (OpenAI endpoint): the same
  `--model-url`.
* **Anything else**: `--command "my-runtime --json"`. It gets
  `{"function", "messages"}` on stdin and replies with text containing a fenced `blood`
  block. See [`examples/scripted_drafter.py`](../examples/scripted_drafter.py).

### Prompt format

`crossmatch prompt FILE.c FN` prints the exact messages:

1. A **system** message, the primer (`crossmatch.bloodgraft.primer.PRIMER`). It covers the
   type table, syntax, the overflow and conversion rules where C ports go wrong, and the
   output format. It is versioned (`blood-0.0.25/1`) and every corpus record names it.
2. A **user** message with the C source, the fixed Blood signature, whether `@overflow(wrap)`
   applies, the values of any C constants read, the signatures of verified callees, and,
   on retries, each rejected body with its exact rejection.

The reply may be a bare body, a fenced block, or a whole `fn` definition. Crossmatch
extracts the body.

### Training on the corpus

`chat.jsonl` and `repairs.jsonl` are in the messages format that MLX-LM (`mlx_lm.lora
--data`), TRL `SFTTrainer`, Axolotl (`type: chat_template`) and llama.cpp fine-tuning
accept. Filter with `meta`:

```sh
jq -c 'select(.meta.usable_inputs >= 100 and .meta.distinct_results >= 8)' chat.jsonl
```

Hold out by `meta.source_sha256` so that no function appears in both training and evaluation.

## As a library

```python
from crossmatch.bloodtyping import scan_file
from crossmatch.bloodgraft import PortPackage, Judge, OpenAICompatDrafter, RuleDrafter
from crossmatch.bloodgraft.pipeline import graft_all
from crossmatch.blood import Toolchain

report = scan_file("arith.c")
port = PortPackage.prime(report, "port", "0.0.25")
judge = Judge(Toolchain.find(), port, report.path)
graft_all(report, port, RuleDrafter(), judge, max_attempts=1)
graft_all(report, port, OpenAICompatDrafter(template_kwargs={"reasoning_strength": "medium"}),
          judge)
```

Every result type has `to_dict()` for JSON.
