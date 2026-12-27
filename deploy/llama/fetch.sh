#!/bin/sh
# Fetch upstream llama.cpp into this project's own scoped location (.vendor/llama.cpp).
#
#   deploy/llama/fetch.sh            check out the commit pinned in deploy/llama/llama.cpp.lock
#   deploy/llama/fetch.sh --latest   check out the newest upstream master and re-pin it
#
# Crossmatch uses upstream llama.cpp, not a fork: upstream is where the `muse-glimmer`
# architecture lives. The checkout is git-ignored; only the lock file is versioned.
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DEST="${LLAMA_DIR:-$ROOT/.vendor/llama.cpp}"
LOCK="$ROOT/deploy/llama/llama.cpp.lock"
REMOTE="https://github.com/ggml-org/llama.cpp.git"

mode=pinned
[ "${1:-}" = "--latest" ] && mode=latest

if [ ! -d "$DEST/.git" ]; then
    mkdir -p "$(dirname "$DEST")"
    git clone --filter=blob:none "$REMOTE" "$DEST"
fi

git -C "$DEST" fetch --quiet origin master

if [ "$mode" = latest ] || [ ! -f "$LOCK" ]; then
    commit=$(git -C "$DEST" rev-parse origin/master)
    {
        echo "# llama.cpp pinned by deploy/llama/fetch.sh --latest"
        echo "remote=$REMOTE"
        echo "commit=$commit"
        echo "date=$(git -C "$DEST" show -s --format=%cI "$commit")"
    } > "$LOCK"
    echo "pinned llama.cpp $commit"
else
    commit=$(sed -n 's/^commit=//p' "$LOCK")
fi

git -C "$DEST" -c advice.detachedHead=false checkout --quiet "$commit"

# The model needs the muse-glimmer architecture; refuse a checkout that lacks it.
if ! grep -q '"muse-glimmer"' "$DEST/src/llama-arch.cpp"; then
    echo "error: llama.cpp $commit has no muse-glimmer architecture" >&2
    exit 1
fi
echo "llama.cpp $(git -C "$DEST" rev-parse --short HEAD) at $DEST"
