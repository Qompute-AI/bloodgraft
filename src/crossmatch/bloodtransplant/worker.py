"""Out-of-process caller for a candidate library.

A port can crash (stack overflow, a Blood runtime fault) or never return. Calling it inside
the Crossmatch process would take Crossmatch with it, so every candidate call happens here,
in a child that the parent can time out and replace.

Protocol, one line each way, flushed:
    parent -> worker   space-separated encoded arguments
    worker -> parent   `ready` | `error <text>` once at start, then per case
                       `ok <encoded>` | `trap <text>`
"""

from __future__ import annotations

import ctypes
import json
import sys

from ..model import CType
from .values import decode, encode


def _ctype(d: dict) -> CType:
    return CType(d["kind"], d["bits"], d["signed"], d["text"])


def main(argv: list[str]) -> int:
    lib_path, symbol, spec_json = argv[1], argv[2], argv[3]
    spec = json.loads(spec_json)
    params = [_ctype(p) for p in spec["params"]]
    ret = _ctype(spec["ret"])
    try:
        lib = ctypes.CDLL(lib_path)
    except OSError as exc:
        print(f"error cannot load {lib_path}: {exc}", flush=True)
        return 1
    try:
        f = getattr(lib, symbol)
    except AttributeError:
        print(f"error missing export {symbol}", flush=True)
        return 1
    f.argtypes = [p.ctypes_type for p in params]
    f.restype = ret.ctypes_type
    code_fn = getattr(lib, "blood_last_trap_code", None)
    msg_fn = getattr(lib, "blood_last_trap_msg", None)
    if code_fn is not None:
        code_fn.restype = ctypes.c_int32
        code_fn.argtypes = []
    if msg_fn is not None:
        msg_fn.restype = ctypes.c_char_p
        msg_fn.argtypes = []
    print("ready", flush=True)
    for line in sys.stdin:
        toks = line.split()
        args = [decode(t, tok) for t, tok in zip(params, toks, strict=True)]
        value = f(*args)
        code = code_fn() if code_fn else 0
        if code:
            msg = msg_fn() if msg_fn else None
            text = msg.decode("utf-8", "replace") if msg else f"code {code}"
            print(f"trap {code}: {text}", flush=True)
        else:
            print(f"ok {encode(ret, value)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
