"""Out-of-process caller for a candidate library.

A port can crash or never return. Calling it inside the Crossmatch process would take
Crossmatch with it, so every candidate call happens here, in a child that the parent can
time out and replace.

Protocol, one line each way, flushed:
    parent -> worker   an encoded case (`codec.encode_case`)
    worker -> parent   `ready` | `error <text>` once at start, then per case
                       `ok <observation tokens>` | `trap <text>`

The worker calls the export through the C ABI that `blood build --emit-header` produces
(ADR 0005): slices as `(ptr, len)`, strings with their NUL, structs by value or by
pointer, `Globals` by pointer, I/O through the shim's capture mode (`cm__io_*`).
"""

from __future__ import annotations

import ctypes
import json
import sys
from typing import Any

from ..model import CType
from ..vtypes import ctypes_get, ctypes_make, ctypes_type, flatten, leaves
from .codec import FnSpec, decode_case
from .values import encode


class _Caller:
    def __init__(self, lib: ctypes.CDLL, spec: FnSpec) -> None:
        self.spec = spec
        self.cache: dict[str, Any] = {}
        f = getattr(lib, spec.symbol)
        argtypes: list[Any] = []
        if spec.globals_t is not None:
            argtypes.append(ctypes.POINTER(ctypes_type(spec.globals_t, self.cache)))
        for p in spec.params:
            s = p.shape
            ct = ctypes_type(s.vt, self.cache)
            if s.kind == "scalar" or (s.kind == "struct" and s.mode == "value"):
                argtypes.append(ct)
            elif s.kind == "struct":
                argtypes.append(ctypes.POINTER(ct))
            else:
                argtypes += [ctypes.POINTER(ct), ctypes.c_size_t]
        f.argtypes = argtypes
        f.restype = ctypes_type(spec.ret, self.cache) if spec.ret is not None else None
        self.f = f
        self.io = None
        if spec.needs_io:
            self.io = (lib.cm__io_begin, lib.cm__io_len, lib.cm__io_take, lib.cm__io_end)
            self.io[0].argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
            self.io[1].argtypes = [ctypes.c_int32]
            self.io[1].restype = ctypes.c_uint64
            self.io[2].argtypes = [ctypes.c_int32, ctypes.POINTER(ctypes.c_uint8),
                                   ctypes.c_size_t]
            self.io[2].restype = ctypes.c_uint64
            self.io[3].argtypes = []

    def call(self, line: str) -> list[str]:
        spec = self.spec
        case = decode_case(spec, line)
        args: list[Any] = []
        keep: list[tuple[int, Any, Any, int]] = []  # (param index, ctypes object, vt, count)
        gobj = None
        if spec.globals_t is not None:
            gobj = ctypes_make(spec.globals_t, case.globals, self.cache)
            args.append(ctypes.byref(gobj))
        for i, (p, v) in enumerate(zip(spec.params, case.args, strict=True)):
            s = p.shape
            if s.kind == "scalar":
                args.append(v)
            elif s.kind == "struct":
                obj = ctypes_make(s.vt, v, self.cache)
                args.append(obj if s.mode == "value" else ctypes.byref(obj))
                keep.append((i, obj, s.vt, -1))
            elif s.kind == "buffer":
                ct = ctypes_type(s.vt, self.cache)
                arr = (ct * max(len(v), 1))()
                for k, item in enumerate(v):
                    if isinstance(s.vt, CType):
                        arr[k] = item
                    else:
                        arr[k] = ctypes_make(s.vt, item, self.cache)
                args += [ctypes.cast(arr, ctypes.POINTER(ct)), len(v)]
                keep.append((i, arr, s.vt, len(v)))
            else:  # cstring, passed with its NUL (ADR 0005)
                ct = ctypes_type(s.vt, self.cache)
                arr = (ct * (len(v) + 1))(*v, 0)
                args += [ctypes.cast(arr, ctypes.POINTER(ct)), len(v) + 1]
                keep.append((i, arr, s.vt, len(v)))
        if self.io is not None:
            buf = (ctypes.c_uint8 * max(len(case.stdin), 1))(*case.stdin)
            self.io[0](buf, len(case.stdin))
        result = self.f(*args)
        toks: list[str] = []
        if spec.ret is not None:
            toks += _tokens(spec.ret, ctypes_get(spec.ret, result) if not isinstance(
                spec.ret, CType) else (result.value if hasattr(result, "value") else result))
        for i, obj, vt, count in keep:
            if not spec.params[i].shape.mutable:
                continue
            if count < 0:
                toks += _tokens(vt, ctypes_get(vt, obj))
            else:
                for k in range(count):
                    toks += _tokens(vt, ctypes_get(vt, obj[k]) if not isinstance(vt, CType)
                                    else obj[k])
        if gobj is not None:
            toks += _tokens(spec.globals_t, ctypes_get(spec.globals_t, gobj))
        if self.io is not None:
            for fd in (1, 2):
                n = self.io[1](fd)
                out = (ctypes.c_uint8 * max(n, 1))()
                got = self.io[2](fd, out, n)
                toks.append(bytes(out[:got]).hex() or "-")
            self.io[3]()
        return toks


def _tokens(vt: Any, value: Any) -> list[str]:
    if isinstance(vt, CType) and vt.kind == "bool":
        value = bool(value)
    return [encode(lt, lv) for (_, lt), lv in zip(leaves(vt, ""), flatten(vt, value),
                                                  strict=True)]


def main(argv: list[str]) -> int:
    lib_path, spec_json = argv[1], argv[2]
    spec = FnSpec.from_dict(json.loads(spec_json))
    try:
        lib = ctypes.CDLL(lib_path)
    except OSError as exc:
        print(f"error cannot load {lib_path}: {exc}", flush=True)
        return 1
    try:
        caller = _Caller(lib, spec)
    except AttributeError as exc:
        print(f"error missing export {spec.symbol}: {exc}", flush=True)
        return 1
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
        toks = caller.call(line)
        code = code_fn() if code_fn else 0
        if code:
            if caller.io is not None:
                caller.io[3]()
            msg = msg_fn() if msg_fn else None
            text = msg.decode("utf-8", "replace") if msg else f"code {code}"
            print(f"trap {code}: {text}", flush=True)
        else:
            print("ok " + " ".join(toks), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
