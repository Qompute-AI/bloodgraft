#!/bin/sh
# Serve the drafting model over an OpenAI-compatible API on loopback.
#
#   deploy/serve.sh start     start llama-server in the background, wait until healthy
#   deploy/serve.sh stop      stop it
#   deploy/serve.sh status    print whether it is up
#   deploy/serve.sh logs      follow the server log
#
# Configuration: deploy/model/model.env (override any value from the environment).
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
# shellcheck source=model/model.env
. "$ROOT/deploy/model/model.env"

SERVER="${LLAMA_SERVER:-$ROOT/.vendor/llama.cpp/build/bin/llama-server}"
RUN="$ROOT/.vendor/run"
PIDFILE="$RUN/llama-server.pid"
LOG="$RUN/llama-server.log"
URL="http://$HOST:$PORT"

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
healthy() { curl -fsS -m 2 "$URL/health" 2>/dev/null | grep -q '"ok"'; }

start() {
    if running; then echo "already running (pid $(cat "$PIDFILE")) at $URL"; return 0; fi
    [ -x "$SERVER" ] || { echo "llama-server not built: run deploy/llama/fetch.sh && deploy/llama/build.sh" >&2; exit 1; }
    [ -f "$MODEL_PATH" ] || { echo "model not found: $MODEL_PATH (set MODEL_PATH)" >&2; exit 1; }
    case "$HOST" in
        127.*|localhost|::1) ;;
        *) [ "${ALLOW_REMOTE:-0}" = 1 ] || { echo "refusing non-loopback HOST=$HOST (set ALLOW_REMOTE=1)" >&2; exit 1; } ;;
    esac
    arch=$(python3 "$ROOT/deploy/model/gguf_info.py" "$MODEL_PATH" | sed -n 's/^general.architecture = //p')
    if [ "$arch" != "$MODEL_ARCH" ]; then
        echo "model architecture is '$arch', expected '$MODEL_ARCH'" >&2
        exit 1
    fi
    mkdir -p "$RUN"
    echo "starting $MODEL_NAME ($arch) at $URL"
    nohup "$SERVER" \
        --model "$MODEL_PATH" --alias "$MODEL_NAME" \
        --host "$HOST" --port "$PORT" \
        --ctx-size "$CTX" --n-gpu-layers "$GPU_LAYERS" --parallel "$PARALLEL" \
        --jinja --no-webui \
        > "$LOG" 2>&1 &
    echo $! > "$PIDFILE"
    i=0
    while ! healthy; do
        i=$((i + 1))
        if ! running; then echo "server exited; see $LOG" >&2; tail -20 "$LOG" >&2; exit 1; fi
        [ $i -gt 600 ] && { echo "server did not become healthy in 10 minutes" >&2; exit 1; }
        sleep 1
    done
    echo "ready (pid $(cat "$PIDFILE")) after ${i}s"
}

stop() {
    if running; then kill "$(cat "$PIDFILE")"; echo "stopped"; else echo "not running"; fi
    rm -f "$PIDFILE"
}

case "${1:-}" in
    start) start ;;
    stop) stop ;;
    status) if running && healthy; then echo "up at $URL (pid $(cat "$PIDFILE"))"; else echo "down"; exit 1; fi ;;
    logs) tail -f "$LOG" ;;
    *) echo "usage: $0 start|stop|status|logs" >&2; exit 2 ;;
esac
