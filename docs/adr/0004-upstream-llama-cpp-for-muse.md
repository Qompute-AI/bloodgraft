# ADR 0004: Serve the drafting model with upstream llama.cpp, pinned

Status: accepted

## Context

The drafting model is Muse Glimmer (GGUF architecture `muse-glimmer`, 28B, Q4_K_M, 17 GB).
The Qompute llama.cpp fork (`llama-cpp-qf64`, all branches and the `qfx-cache-family`
worktree) has no `muse-glimmer` architecture. Upstream `ggml-org/llama.cpp` does.

## Decision

* `deploy/llama/fetch.sh` clones upstream into `.vendor/llama.cpp` (git-ignored, scoped to
  this project) and checks out the commit in `deploy/llama/llama.cpp.lock`. `--latest`
  re-pins to the newest master. The script refuses a checkout without `muse-glimmer`.
* `deploy/llama/build.sh` builds `llama-server` with Metal on Apple Silicon.
* `deploy/serve.sh` starts it on `127.0.0.1:8080` with `--jinja`, so the model's ATEM chat
  template is applied and reasoning is returned separately in `reasoning_content`. It checks
  the GGUF header's architecture before starting and refuses non-loopback hosts unless
  `ALLOW_REMOTE=1`.
* Model location and server settings live in `deploy/model/model.env`.

## Consequences

The model works with Crossmatch through the generic OpenAI-compatible drafter, with no
model-specific code. Moving back to the fork later only needs `LLAMA_DIR` or `LLAMA_SERVER`.
