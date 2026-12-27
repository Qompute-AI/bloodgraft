#!/bin/sh
# End-to-end smoke test with the real model: draft by rule, then let the model port the
# rest of the example, judged by Blood and the sanitized C oracle, and write the corpus.
#
#   deploy/serve.sh start && deploy/smoke.sh
set -eu
# Detached runs (nohup, CI) may have no stdin; Python refuses to start without one.
exec </dev/null

ROOT=$(cd "$(dirname "$0")/.." && pwd)
. "$ROOT/deploy/model/model.env"
CM="$ROOT/.venv/bin/crossmatch"
OUT="$ROOT/out/smoke"

rm -rf "$OUT" && mkdir -p "$OUT"
cp "$ROOT/tests/fixtures/c/arith.c" "$OUT/"
"$CM" doctor
"$CM" prime "$OUT/arith.c" "$OUT/port"
"$CM" draft "$OUT/arith.c" "$OUT/port" --domain fib.n=0:25
"$CM" loop "$OUT/arith.c" "$OUT/port" \
    --model-url "http://$HOST:$PORT" --model "$MODEL_NAME" --attempts "$ATTEMPTS" \
    --max-tokens "$MAX_TOKENS" --template-kwarg "reasoning_strength=$REASONING_STRENGTH" \
    --corpus "$OUT/corpus" --json > "$OUT/loop.json"
python3 - "$OUT/loop.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
for name, o in d["outcomes"].items():
    stages = ", ".join(f"{a['stage']}:{'ok' if a['ok'] else 'no'}" for a in o["attempts"])
    print(f"{name:<16} {o['status']:<12} {stages}")
s = d["statuses"]
print(f"verified {sum(v == 'verified' for v in s.values())} of "
      f"{sum(v != 'blocked' for v in s.values())} portable functions")
EOF
"$CM" corpus "$OUT/arith.c" "$OUT/port" "$OUT/corpus"
"$CM" transplant "$OUT/arith.c" "$OUT/port" "$OUT/transplant"
