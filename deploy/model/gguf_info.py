#!/usr/bin/env python3
"""Print the metadata of a GGUF file without numpy or gguf-py.

    python3 deploy/model/gguf_info.py MODEL.gguf [--json]

Used by the deployment scripts to confirm which architecture a model needs before
starting a server.
"""

from __future__ import annotations

import json
import struct
import sys

_SIZE = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_FMT = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_SHOWN_TOKENIZER_KEYS = ("tokenizer.ggml.model", "tokenizer.ggml.pre")


def read_metadata(path: str, max_array: int = 8) -> dict:
    with open(path, "rb") as f:
        def u32() -> int:
            return struct.unpack("<I", f.read(4))[0]

        def u64() -> int:
            return struct.unpack("<Q", f.read(8))[0]

        def string() -> str:
            return f.read(u64()).decode("utf-8", "replace")

        def value(t: int):
            if t == 8:
                return string()
            if t == 9:
                et, n = u32(), u64()
                if et == 8:
                    items = [string() for _ in range(n)]
                else:
                    items = [struct.unpack("<" + _FMT[et], f.read(_SIZE[et]))[0] for _ in range(n)]
                return {"array_len": n, "head": items[:max_array]}
            return struct.unpack("<" + _FMT[t], f.read(_SIZE[t]))[0]

        if f.read(4) != b"GGUF":
            raise ValueError(f"{path} is not a GGUF file")
        version, n_tensors, n_kv = u32(), u64(), u64()
        meta = {"gguf.version": version, "gguf.tensor_count": n_tensors}
        for _ in range(n_kv):
            key = string()
            meta[key] = value(u32())
        return meta


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    meta = read_metadata(argv[1])
    if "--json" in argv:
        print(json.dumps(meta, indent=2, default=str))
        return 0
    for k, v in meta.items():
        if k.startswith("tokenizer.ggml.") and k not in _SHOWN_TOKENIZER_KEYS:
            continue
        text = str(v)
        if k == "tokenizer.chat_template":
            text = text[:300].replace("\n", "\\n") + ("..." if len(str(v)) > 300 else "")
        print(f"{k} = {text[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
