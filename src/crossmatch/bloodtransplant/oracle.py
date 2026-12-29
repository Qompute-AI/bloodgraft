"""The C oracle: compile the original function with sanitizers and run it on generated cases.

Design (ADR 0002, ADR 0005):

* A generated harness `#include`s the original source, so `static` functions and globals are
  reachable and the code under test is exactly the code that ships. `main` is renamed.
* It is built with AddressSanitizer and UndefinedBehaviorSanitizer, recovery off, and run
  as a separate process under a macOS sandbox profile (no network, no writes outside its
  work directory).
* The harness reads all cases from a file, then forks one child per case. The parent
  allocates every buffer at exactly its length, so ASan reports a read past the end. It
  also sets the globals. The child gets its own stdin (a pipe holding the case's input)
  and its own stdout and stderr files. Sanitizer reports go to per-process log files
  (`log_path`), so they never mix with the program's output and are attributed to the
  exact case.
* The child writes the observation (return value, mutable parameters and globals after
  the call) to a pipe. The parent waits for it with a timeout and prints one line per case.
"""

from __future__ import annotations

import dataclasses as dc
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model import CFunction, CType
from ..vtypes import VT, StructT, c_leaf_exprs, leaves
from .codec import Case, FnSpec, Leaf, decode_observation, encode_case

_SANITIZERS = "-fsanitize=address,undefined,float-cast-overflow"
_FLAGS = [
    "-O1", "-g", "-fno-omit-frame-pointer", _SANITIZERS, "-fno-sanitize-recover=all",
    "-ffp-contract=off", "-w",
]
_SANDBOX_PROFILE = """(version 1)
(allow default)
(deny network*)
(deny file-write* (require-all (require-not (subpath "{work}")) (require-not (subpath "/dev"))))
"""


class OracleError(RuntimeError):
    pass


@dc.dataclass(frozen=True)
class OracleResult:
    status: str  # ok | ub | crash | hang
    value: Any = None  # the return value (scalar or struct value), for convenience
    detail: str = ""
    observation: tuple[Leaf, ...] = ()


# -- C generation --------------------------------------------------------------------------


def _parse_expr(t: CType) -> str:
    if t.kind == "bool":
        return "cm_b(&cm_c)"
    if t.kind == "float":
        return "cm_f(&cm_c)" if t.bits == 32 else "cm_d(&cm_c)"
    return "cm_i(&cm_c)" if t.signed else "cm_u(&cm_c)"


def _print_stmt(t: CType, expr: str) -> str:
    if t.kind == "bool":
        return f'fprintf(cm_rp, " %d", (int)({expr}));'
    if t.kind == "float":
        if t.bits == 32:
            return f'fprintf(cm_rp, " %08x", cm_bits32({expr}));'
        return f'fprintf(cm_rp, " %016llx", (unsigned long long)cm_bits64({expr}));'
    if t.signed:
        return f'fprintf(cm_rp, " %lld", (long long)({expr}));'
    return f'fprintf(cm_rp, " %llu", (unsigned long long)({expr}));'


def _assign_leaves(t: VT, expr: str) -> list[str]:
    return [f"{e} = ({lt.c_name}){_parse_expr(lt)};" for e, lt in c_leaf_exprs(t, expr)]


def _skip_leaves(t: VT) -> list[str]:
    return [f"(void){_parse_expr(lt)};" for _, lt in leaves(t, "")]


def _print_leaves(t: VT, expr: str) -> list[str]:
    return [_print_stmt(lt, e) for e, lt in c_leaf_exprs(t, expr)]


def _pointee_text(c_text: str) -> str:
    """`const uint8_t *` -> `uint8_t`: the element type to allocate."""
    t = re.sub(r"\*\s*(restrict|__restrict)?\s*$", "", c_text.strip()).strip()
    t = re.sub(r"\b(const|volatile|restrict|__restrict)\b", " ", t)
    return " ".join(t.split())


def harness_source(fn: CFunction, source: Path, spec: FnSpec | None = None) -> str:
    spec = spec or FnSpec.of(fn)
    parse: list[str] = []
    after: list[str] = []
    frees: list[str] = []
    args: list[str] = []
    for i, (p, ps) in enumerate(zip(fn.params, spec.params, strict=True)):
        s, a = ps.shape, f"cm_a{i}"
        if s.kind == "scalar":
            parse.append(f"{s.vt.c_name} {a} = ({s.vt.c_name}){_parse_expr(s.vt)};")
            args.append(a)
        elif s.kind == "struct":
            st: StructT = s.vt
            parse.append(f"{st.c_spelling} {a}; memset(&{a}, 0, sizeof {a});")
            parse += _assign_leaves(st, a)
            args.append(a if s.mode == "value" else f"&{a}")
            if s.mutable:
                after += _print_leaves(st, a)
        elif s.kind == "buffer":
            elem = _pointee_text(p.ctype.text)
            parse.append(f"size_t cm_n{i} = (size_t)cm_u(&cm_c);")
            # One poisoned guard element past the end: ASan allocates at least one byte for
            # malloc(0), so without it a read of element 0 of an empty buffer goes unseen.
            parse.append(f"{elem} *{a} = malloc((cm_n{i} + 1) * sizeof *{a}); "
                         f"ASAN_POISON_MEMORY_REGION({a} + cm_n{i}, sizeof *{a});")
            body = _assign_leaves(s.vt, f"{a}[cm_k]")
            parse.append(f"for (size_t cm_k = 0; cm_k < cm_n{i}; cm_k++) {{ {' '.join(body)} }}")
            args.append(a)
            frees.append(f"free({a});")
            if s.mutable:
                body = _print_leaves(s.vt, f"{a}[cm_k]")
                after.append(f"for (size_t cm_k = 0; cm_k < cm_n{i}; cm_k++) {{ {' '.join(body)} }}")
        else:  # cstring
            elem = _pointee_text(p.ctype.text)
            parse.append(f"size_t cm_n{i}; uint8_t *cm_raw{i} = cm_hex(&cm_c, &cm_n{i});")
            parse.append(f"{elem} *{a} = malloc(cm_n{i} + 2); "
                         f"if (cm_n{i}) memcpy({a}, cm_raw{i}, cm_n{i}); {a}[cm_n{i}] = 0; free(cm_raw{i}); "
                         f"ASAN_POISON_MEMORY_REGION({a} + cm_n{i} + 1, 1);")
            args.append(a)
            frees.append(f"free({a});")
    if spec.globals_t is not None:
        for f in spec.globals_t.fields:
            if f.name in spec.const_globals:
                parse += _skip_leaves(f.type)
            else:
                parse += _assign_leaves(f.type, f.name)
            after += _print_leaves(f.type, f.name)
    if spec.needs_io:
        parse.append("size_t cm_in_n; uint8_t *cm_in_b = cm_hex(&cm_c, &cm_in_n);")
        frees.append("free(cm_in_b);")
    call = f"{fn.name}({', '.join(args)})"
    if fn.ret_vt is None:
        invoke = f"{call};"
        ret_print: list[str] = []
    else:
        ret_c = fn.ret.text if isinstance(fn.ret_vt, StructT) else fn.ret_vt.c_name
        invoke = f"{ret_c} cm_r = {call};"
        ret_print = _print_leaves(fn.ret_vt, "cm_r")
    io_setup = ""
    if spec.needs_io:
        io_setup = """
      int cm_ip[2];
      if (pipe(cm_ip) == 0) {
        if (cm_in_n) (void)!write(cm_ip[1], cm_in_b, cm_in_n);
        close(cm_ip[1]); dup2(cm_ip[0], 0); close(cm_ip[0]);
      }
      char cm_path[4096];
      snprintf(cm_path, sizeof cm_path, "%s/o.%zu", cm_work, cm_idx);
      int cm_fo = open(cm_path, O_WRONLY | O_CREAT | O_TRUNC, 0600); dup2(cm_fo, 1); close(cm_fo);
      snprintf(cm_path, sizeof cm_path, "%s/e.%zu", cm_work, cm_idx);
      int cm_fe = open(cm_path, O_WRONLY | O_CREAT | O_TRUNC, 0600); dup2(cm_fe, 2); close(cm_fe);"""
    nl = "\n      "
    return f"""/* generated by crossmatch: oracle harness for {fn.name} */
#include <stddef.h>
/* The sanitizer's strcmp and strncmp return -1 or 1. The C library that ships returns the
   difference of the first differing bytes (as unsigned char). These do the same, and being
   compiled here they are instrumented, so reading past a buffer is still caught. */
int cm_strcmp(const char *a, const char *b) {{
  const unsigned char *x = (const unsigned char *)a, *y = (const unsigned char *)b;
  while (*x && *x == *y) {{ x++; y++; }}
  return (int)*x - (int)*y;
}}
int cm_strncmp(const char *a, const char *b, size_t n) {{
  const unsigned char *x = (const unsigned char *)a, *y = (const unsigned char *)b;
  while (n && *x && *x == *y) {{ x++; y++; n--; }}
  return n ? (int)*x - (int)*y : 0;
}}
#define strcmp cm_strcmp
#define strncmp cm_strncmp
#define main crossmatch_user_main
#include "{source}"
#undef main
#undef strcmp
#undef strncmp
#include <fcntl.h>
#include <poll.h>
#include <sanitizer/asan_interface.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

static char *cm_next(char **c) {{
  while (**c == ' ') (*c)++;
  if (**c == 0 || **c == '\\n') {{ fprintf(stderr, "crossmatch: case ended early\\n"); _exit(2); }}
  char *t = *c;
  while (**c && **c != ' ' && **c != '\\n') (*c)++;
  if (**c) {{ **c = 0; (*c)++; }}
  return t;
}}
static long long cm_i(char **c) {{ return strtoll(cm_next(c), NULL, 10); }}
static unsigned long long cm_u(char **c) {{ return strtoull(cm_next(c), NULL, 10); }}
static bool cm_b(char **c) {{ return atoi(cm_next(c)) != 0; }}
static float cm_f(char **c) {{ uint32_t u = (uint32_t)strtoul(cm_next(c), NULL, 16); float f; memcpy(&f, &u, 4); return f; }}
static double cm_d(char **c) {{ uint64_t u = strtoull(cm_next(c), NULL, 16); double d; memcpy(&d, &u, 8); return d; }}
static uint32_t cm_bits32(float f) {{ uint32_t u; memcpy(&u, &f, 4); return u; }}
static uint64_t cm_bits64(double d) {{ uint64_t u; memcpy(&u, &d, 8); return u; }}
static uint8_t *cm_hex(char **c, size_t *n) {{
  char *t = cm_next(c);
  if (t[0] == '-' && t[1] == 0) {{ *n = 0; return malloc(1); }}
  size_t len = strlen(t) / 2;
  uint8_t *b = malloc(len ? len : 1);
  for (size_t k = 0; k < len; k++) {{ unsigned v; sscanf(t + 2 * k, "%2x", &v); b[k] = (uint8_t)v; }}
  *n = len;
  return b;
}}

int main(int cm_argc, char **cm_argv) {{
  if (cm_argc < 3) return 2;
  const char *cm_work = cm_argv[2];
  FILE *cm_cf = fopen(cm_argv[1], "r");
  if (!cm_cf) return 2;
  size_t cm_nl = 0, cm_cap = 256;
  char **cm_lines = malloc(cm_cap * sizeof *cm_lines);
  char *cm_bl = NULL; size_t cm_bc = 0;
  while (getline(&cm_bl, &cm_bc, cm_cf) > 0) {{
    if (cm_nl == cm_cap) {{ cm_cap *= 2; cm_lines = realloc(cm_lines, cm_cap * sizeof *cm_lines); }}
    cm_lines[cm_nl++] = strdup(cm_bl);
  }}
  fclose(cm_cf);
  const char *cm_t = getenv("CM_CASE_TIMEOUT_MS");
  int cm_to = cm_t ? atoi(cm_t) : 2000;
  int cm_hangs = 0;
  for (size_t cm_idx = 0; cm_idx < cm_nl; cm_idx++) {{
    char *cm_c = cm_lines[cm_idx];
    {nl.join(parse)}
    fflush(stdout);
    fflush(stderr);
    int cm_fd[2];
    if (pipe(cm_fd) != 0) return 3;
    pid_t cm_pid = fork();
    if (cm_pid < 0) return 3;
    if (cm_pid == 0) {{
      close(cm_fd[0]);{io_setup}
      {invoke}
      fflush(stdout);
      fflush(stderr);
      FILE *cm_rp = fdopen(cm_fd[1], "w");
      fputs("=", cm_rp);
      {nl.join(ret_print + after)}
      fclose(cm_rp);
      _exit(0);
    }}
    close(cm_fd[1]);
    size_t cm_have = 0, cm_gcap = 4096; char *cm_got = malloc(cm_gcap); int cm_hung = 0;
    for (;;) {{
      struct pollfd cm_p = {{cm_fd[0], POLLIN, 0}};
      int cm_rc = poll(&cm_p, 1, cm_to);
      if (cm_rc == 0) {{ cm_hung = 1; break; }}
      if (cm_rc < 0) continue;
      if (cm_have + 1024 > cm_gcap) {{ cm_gcap *= 2; cm_got = realloc(cm_got, cm_gcap); }}
      ssize_t cm_k = read(cm_fd[0], cm_got + cm_have, cm_gcap - 1 - cm_have);
      if (cm_k <= 0) break;
      cm_have += (size_t)cm_k;
    }}
    cm_got[cm_have] = 0;
    close(cm_fd[0]);
    if (cm_hung) kill(cm_pid, SIGKILL);
    int cm_st = 0;
    waitpid(cm_pid, &cm_st, 0);
    if (cm_hung) {{ cm_hangs++; if (cm_hangs >= 3 && cm_to > 250) cm_to = 250; }}
    if (cm_hung) printf("%zu hang %d\\n", cm_idx, (int)cm_pid);
    else if (WIFEXITED(cm_st) && WEXITSTATUS(cm_st) == 0 && cm_have > 0 && cm_got[0] == '=')
      printf("%zu ok %d %s\\n", cm_idx, (int)cm_pid, cm_got + 1);
    else printf("%zu fail %d\\n", cm_idx, (int)cm_pid);
    fflush(stdout);
    free(cm_got);
    {nl.join(frees)}
  }}
  return 0;
}}
"""


def _undefined_symbols(stderr: str) -> list[str]:
    """C names the linker could not resolve (ld64 and GNU ld/lld messages)."""
    names = re.findall(r'^\s*"_?([A-Za-z_][A-Za-z0-9_]*)", referenced from', stderr, re.M)
    names += re.findall(r"undefined reference to `([A-Za-z_][A-Za-z0-9_]*)'", stderr)
    names += re.findall(r"undefined symbol: ([A-Za-z_][A-Za-z0-9_]*)", stderr)
    return sorted(set(names))


def _stub_source(names: Sequence[str]) -> str:
    """Trapping definitions for unresolved symbols. A function stub and a data stub look
    the same to the linker; reaching either traps."""
    lines = ["/* generated by crossmatch: stubs for symbols defined in other files */"]
    lines += [f"void {n}(void) {{ __builtin_trap(); }}" for n in names]
    return "\n".join(lines) + "\n"


def link_source(path: Path, index: int) -> str:
    """Another file of the program, built like the file under test: the same strcmp and
    strncmp, and its `main` renamed out of the way."""
    return f"""/* generated by crossmatch: a linked file of the program */
#include <stddef.h>
int cm_strcmp(const char *a, const char *b);
int cm_strncmp(const char *a, const char *b, size_t n);
#define strcmp cm_strcmp
#define strncmp cm_strncmp
#define main crossmatch_link_main_{index}
#include "{path}"
"""


def _cache_root() -> Path:
    return Path(os.environ.get("CROSSMATCH_CACHE", Path.home() / ".cache" / "crossmatch"))


class Oracle:
    def __init__(
        self,
        fn: CFunction,
        source: Path,
        include_dirs: Sequence[Path] = (),
        defines: Sequence[str] = (),
        timeout: float = 2.0,
        sandbox: bool | None = None,
        const_globals: Sequence[str] | None = None,
        links: Sequence[Path] = (),
    ) -> None:
        self.fn = fn
        self.links = [Path(p).resolve() for p in links]
        self.spec = FnSpec.of(fn, const_globals)
        self.source = Path(source).resolve()
        self.include_dirs = [Path(d).resolve() for d in include_dirs]
        self.defines = list(defines)
        self.timeout = timeout
        if sandbox is None:
            sandbox = bool(shutil.which("sandbox-exec"))
        self.sandbox = sandbox
        self._exe: Path | None = None

    # -- build ---------------------------------------------------------------------------
    def build(self) -> Path:
        if self._exe and self._exe.exists():
            return self._exe
        text = harness_source(self.fn, self.source, self.spec)
        key = hashlib.sha256()
        for part in (text, " ".join(_FLAGS), " ".join(self.defines),
                     " ".join(map(str, self.include_dirs))):
            key.update(part.encode())
        key.update(self.source.read_bytes())
        for link in self.links:
            key.update(str(link).encode())
            key.update(link.read_bytes())
        root = _cache_root() / key.hexdigest()[:24]
        exe = root / "harness"
        if not exe.exists():
            root.mkdir(parents=True, exist_ok=True)
            c_file = root / "harness.c"
            c_file.write_text(text)
            linked = []
            for i, link in enumerate(self.links):
                wrapper = root / f"crossmatch_link_{i}.c"
                wrapper.write_text(link_source(link, i))
                linked.append(str(wrapper))
            cmd = ["clang", *_FLAGS, *[f"-I{d}" for d in self.include_dirs],
                   *[f"-D{d}" for d in self.defines], str(c_file), *linked, "-o", str(exe)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=180)
            missing = _undefined_symbols(proc.stderr) if proc.returncode != 0 else []
            if missing:
                # Other functions in the file use symbols defined in other files. The function
                # under test does not (the scanner blocks calls outside the file), so link
                # stubs that trap: if one is ever reached, the case counts as a crash.
                stubs = root / "crossmatch_link_stubs.c"
                stubs.write_text(_stub_source(missing))
                proc = subprocess.run([*cmd[:-2], str(stubs), *cmd[-2:]], capture_output=True,
                                      text=True, check=False, timeout=180)
            if proc.returncode != 0:
                raise OracleError(f"oracle build failed for {self.fn.name}:\n{proc.stderr}")
        self._exe = exe
        return exe

    # -- run -----------------------------------------------------------------------------
    def run(self, cases: Sequence[Any]) -> list[OracleResult]:
        """Run every case. A case is a `codec.Case`, or a tuple of scalars."""
        norm = [c if isinstance(c, Case) else Case(tuple(c)) for c in cases]
        exe = self.build()
        results: list[OracleResult | None] = [None] * len(norm)
        start = 0
        for _ in range(len(norm) + 2):
            if start >= len(norm):
                break
            chunk = norm[start:]
            rows, work_files, rc = self._exec(exe, chunk)
            stalled_at: int | None = None
            for j, case in enumerate(chunk):
                row = rows.get(j)
                if row is None:
                    stalled_at = j
                    break
                results[start + j] = self._result(case, row, work_files.get(j, {}),
                                                  work_files.get(("san", row[1]), ""))
            if stalled_at is None:
                break
            results[start + stalled_at] = OracleResult(
                "hang" if rc is None else "crash", detail="harness stopped")
            start += stalled_at + 1
        return [r if r is not None else OracleResult("crash", detail="not run") for r in results]

    def _result(self, case: Case, row: tuple[str, int, str], files: dict[str, bytes],
                san: str) -> OracleResult:
        kind, _pid, rest = row
        if kind == "hang":
            return OracleResult("hang", detail="timed out")
        if kind == "fail":
            m = re.search(r"runtime error: (.+)", san)
            if m:
                return OracleResult("ub", detail=m.group(1).strip()[:300])
            m = re.search(r"SUMMARY: (.+)", san) or re.search(r"ERROR: (.+)", san)
            return OracleResult("crash", detail=(m.group(1).strip() if m else
                                                 "child exited abnormally")[:300])
        toks = rest.split()
        if self.spec.needs_io:
            toks += [files.get("o", b"").hex() or "-", files.get("e", b"").hex() or "-"]
        obs = decode_observation(self.spec, case, toks)
        value = None
        if self.spec.ret is not None:
            n = len(leaves(self.spec.ret, "return"))
            from ..vtypes import unflatten

            value = unflatten(self.spec.ret, [leaf.value for leaf in obs[:n]])[0]
        return OracleResult("ok", value, observation=tuple(obs))

    def _exec(self, exe: Path, chunk: Sequence[Case]
              ) -> tuple[dict[int, tuple[str, int, str]], dict[Any, Any], int | None]:
        lines = [encode_case(self.spec, c) or "-" for c in chunk]
        overall = 60 + 0.3 * len(chunk)
        with tempfile.TemporaryDirectory(prefix="crossmatch-run-") as tmp:
            work = Path(tmp).resolve()
            (work / "cases").write_text("\n".join(lines) + "\n")
            san = work / "san"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "ASAN_OPTIONS": f"detect_leaks=0:allocator_may_return_null=1:symbolize=0:"
                                f"abort_on_error=0:log_path={san}",
                "UBSAN_OPTIONS": f"print_stacktrace=0:symbolize=0:abort_on_error=0:log_path={san}",
                "CM_CASE_TIMEOUT_MS": str(int(self.timeout * 1000)),
            }
            argv = [str(exe), str(work / "cases"), str(work)]
            if self.sandbox:
                profile = work / "profile.sb"
                profile.write_text(_SANDBOX_PROFILE.format(work=str(work)))
                argv = ["sandbox-exec", "-f", str(profile), *argv]
            with open(work / "out", "w") as fout, open(work / "err", "w") as ferr:
                proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=fout,
                                        stderr=ferr, env=env, cwd=work)
                try:
                    rc: int | None = proc.wait(timeout=overall)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    rc = None
            rows = self._parse_rows((work / "out").read_text(errors="replace"))
            files: dict[Any, Any] = {}
            for j, (kind, pid, _) in rows.items():
                if kind == "fail":
                    files[("san", pid)] = _read_san(san, pid)
                if self.spec.needs_io and kind == "ok":
                    files[j] = {k: _read(work / f"{k}.{j}") for k in ("o", "e")}
            if not rows and (work / "err").exists():
                err = (work / "err").read_text(errors="replace")
                if err.strip():
                    raise OracleError(f"harness failed before running a case:\n{err[-2000:]}")
            return rows, files, rc

    @staticmethod
    def _parse_rows(out: str) -> dict[int, tuple[str, int, str]]:
        rows: dict[int, tuple[str, int, str]] = {}
        for ln in out.splitlines():
            parts = ln.split(" ", 3)
            if len(parts) >= 3 and parts[0].isdigit() and parts[1] in ("ok", "fail", "hang"):
                rows[int(parts[0])] = (parts[1], int(parts[2]), parts[3] if len(parts) > 3 else "")
        return rows


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _read_san(base: Path, pid: int) -> str:
    try:
        return Path(f"{base}.{pid}").read_text(errors="replace")
    except OSError:
        return ""
