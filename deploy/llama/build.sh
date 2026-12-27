#!/bin/sh
# Build llama-server from .vendor/llama.cpp with Metal (Apple Silicon) or CPU/CUDA elsewhere.
#
#   deploy/llama/build.sh
#
# Output: .vendor/llama.cpp/build/bin/llama-server
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SRC="${LLAMA_DIR:-$ROOT/.vendor/llama.cpp}"
BUILD="$SRC/build"

[ -d "$SRC" ] || { echo "run deploy/llama/fetch.sh first" >&2; exit 1; }

flags="-DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF"
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) flags="$flags -DGGML_METAL=ON" ;;
    Linux-*) command -v nvcc >/dev/null 2>&1 && flags="$flags -DGGML_CUDA=ON" ;;
esac

# Prefer the system or Homebrew CMake: the pip-installed one has failed try-compile steps here.
CMAKE="${CMAKE:-}"
if [ -z "$CMAKE" ]; then
    for c in /opt/homebrew/bin/cmake /usr/local/bin/cmake; do
        [ -x "$c" ] && { CMAKE=$c; break; }
    done
fi
CMAKE="${CMAKE:-cmake}"

# shellcheck disable=SC2086
"$CMAKE" -S "$SRC" -B "$BUILD" $flags
"$CMAKE" --build "$BUILD" --config Release -j "$(getconf _NPROCESSORS_ONLN)" --target llama-server llama-cli
"$BUILD/bin/llama-server" --version 2>&1 | tail -2
