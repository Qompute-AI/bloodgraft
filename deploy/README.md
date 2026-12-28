# Model deployment

Crossmatch drafts with any OpenAI-compatible server. This directory deploys the project's
default drafter: **Muse Glimmer** on **upstream llama.cpp**, on loopback.

| File | Purpose |
|---|---|
| `llama/fetch.sh` | Clone `ggml-org/llama.cpp` into `.vendor/llama.cpp` (git-ignored) at the pinned commit. `--latest` re-pins to master |
| `llama/llama.cpp.lock` | The pinned commit |
| `llama/build.sh` | Build `llama-server` (Metal on Apple Silicon, CUDA when `nvcc` exists) |
| `model/model.env` | Model path, expected architecture, server and drafting settings |
| `model/gguf_info.py` | Read a GGUF header without dependencies |
| `serve.sh` | `start`, `stop`, `status`, `logs` |
| `smoke.sh` | The whole pipeline against the running model |

```sh
deploy/llama/fetch.sh
deploy/llama/build.sh
deploy/serve.sh start
deploy/smoke.sh
deploy/serve.sh stop
```

## Why upstream llama.cpp

The model's GGUF declares `general.architecture = muse-glimmer`. Upstream llama.cpp supports
it. The Qompute fork (`llama-cpp-qf64`, all branches and worktrees) did not when this was
written. `fetch.sh` refuses any checkout that lacks the architecture, and `serve.sh` reads
the GGUF header and refuses a model whose architecture differs from `MODEL_ARCH`.

## The model

| | |
|---|---|
| File | `Muse-Glimmer-30B-KQuant-17GB-Q4_K_M.gguf` (16.8 GB) |
| Architecture | `muse-glimmer`, 28B, 52 layers, 6656 wide, 32 heads / 2 KV heads |
| Context | 131072 (served at `CTX=16384`) |
| Attention | Sliding window 2048, every fourth layer global |
| Chat template | ATEM: reasoning channel, tool channels, user channel. Needs `--jinja` |

Override the path with `MODEL_PATH=... deploy/serve.sh start`.

## Measured (M4 Max, 128 GB, Metal, all layers on GPU)

| | |
|---|---|
| Load to healthy | about 10 s (warm file cache) |
| Prompt | 86 to 159 tokens/s |
| Generation | 11 to 13 tokens/s |
| `gcd`, reasoning `medium` | 360 tokens, 30 s, verified on the first attempt |
| `hard.c`, reasoning `medium` | 4 of 4 verified; `count_lines` after one repair |
| `gcd`, reasoning `high` | 858 tokens, 71 s |
| Retries at `high` | used the full 4096-token budget reasoning without an answer |

The ATEM template reasons at `high` by default. `smoke.sh` passes
`reasoning_strength=$REASONING_STRENGTH` (default `medium`) through `chat_template_kwargs`,
and caps generation with `MAX_TOKENS`.

## Security

* `serve.sh` binds `127.0.0.1` and refuses other hosts unless `ALLOW_REMOTE=1`.
* Crossmatch's drafter refuses non-loopback URLs unless `--allow-remote`.
* llama-server runs without an API key. Keep it on loopback.
