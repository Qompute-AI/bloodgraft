# ADR 0005: Pointers, structs, globals and I/O

Status: accepted

## Context

Real C passes buffers and structs through pointers, keeps state in globals and prints. Each
needs a Blood shape with a known C ABI, a way for the oracle to set and observe it, and a
proxy that keeps C callers unchanged. Every row below was checked against Blood 0.0.25
(`blood build --emit-header`, then a C driver). The spikes are reproduced in `tests/`.

| C | Blood port | Blood export ABI |
|---|---|---|
| `T x` (scalar) | `x: T` | `T x` |
| `struct S s` (by value) | `s: S` | `move s: S`, so `S s` |
| `const struct S *p` | `p: S` | `const S *p` |
| `struct S *p` | `mut p: S` | `S *p` |
| `const T *p` with a length | `p: [T]` | `const T *p_ptr, size_t p_len` |
| `T *p` with a length | `mut p: [T]` | `T *p_ptr, size_t p_len` |
| `const char *s` (no length) | `s: [u8]` or `[i8]`, **including the NUL** | `(ptr, strlen(s) + 1)` |
| `T *p` used only as `*p` / `p[0]` | `mut p: [T]` of length 1 | `(ptr, 1)` |
| mutable globals | `mut g: Globals`, the first parameter | `Globals *g` |
| `static const T tab[N] = {...}` | `const TAB: [T; N] = [...]` | none |
| `printf`, `puts`, `putchar`, `getchar`, ... | `needs { CIo }` | through `extern service CIo` |
| `struct S f(...)` | `-> S` | returns `S` by value |
| `void f(...)` with effects | no return type | `void` |

## Decisions

**Struct types.** clang `RecordDecl`s with scalar, nested-struct and fixed-array fields
become `@repr(C) @derive(Copy)` Blood structs. Unions, bit-fields, flexible arrays and
pointer fields are blockers. After every build the judge compiles a C file that includes the
original source and the header Blood emitted, and `_Static_assert`s `sizeof` and every
`offsetof`. A layout mismatch rejects the build before any input runs.

**Buffer lengths.** For `T *p` the scanner looks, in order, for: an override
(`--shape FN.P=len:N|fixed:K|cstring|single`); single-element use (only `*p`, `p[0]`, `p->f`);
an integer parameter named like a length (`n`, `len`, `size`, `count`, `p_len`, ...), the
adjacent one preferred; and, for `const char *`, a NUL-terminated string. Otherwise the
function is blocked with `pointer-length-unknown` and the override is suggested. The port
keeps the C length parameter, so translated code can use `n` exactly as C does.

**Strings include their NUL.** C code reads `s[i]` until `'\0'`, and reading the terminator
is defined. With the NUL in the slice, the same loop reads the same bytes in Blood.

**Globals are explicit state.** Mutable globals read or written by a function, directly or
through a ported callee, are fields of one per-file `Globals` struct passed as `mut g`. The
oracle sets every global to a generated value in the forked child before the call, then
reads them all back. The first case uses the C initializers. The proxy copies the real
globals into the struct, calls Blood, and copies them back. `static` locals stay blocked,
because the oracle cannot reach them from outside the function.

**I/O is a service.** Ports use `extern service CIo { write, read_byte }`, backed by
`crossmatch_io.c`, which is compiled into the port package (`Ffi.common.c_sources`). In
production it writes through `stdio`, so output from Blood and C stays in order. In checking
it captures. The oracle redirects the child's stdin, stdout and stderr to per-case files and
moves sanitizer reports to per-process logs (`log_path`), so program output and sanitizer
output never mix. Supported calls: `printf`, `fprintf`, `puts`, `fputs`, `putchar`, `fputc`,
`putc` and `fwrite` on `stdout`/`stderr`, and `getchar` and `getc`/`fgetc` on `stdin`. Other
streams and files are blocked as `file-io`.

**Plain `char`** uses the platform's signedness (signed on Apple arm64), recorded in the
manifest. A port verified on one platform is verified for that platform's `char`.

**Observations.** A case's observation is the return value's leaves, then each mutable
parameter's leaves after the call, then each global, then stdout and stderr bytes. Each part
has a label (`ret.x`, `out[3]`, `g.counter`, `stdout`) and is compared under the float rules.
The first differing label is reported.

**Inputs.** Buffers are allocated with exactly their length, so ASan reports reads past the
end as undefined behavior and skips them. Lengths favor 0, 1, 2, 3, 7, 8 and 16, plus random
values up to 64 (`--domain FN.n=LO:HI` narrows them). Byte buffers and strings are half
printable text (digits, signs, letters, whitespace, punctuation), because parsers branch on
text. Inputs never pass `NULL`, and functions that compare a pointer with `NULL` say so in
their features.

**Enums** are their integer type: `unsigned int` when no enumerator is negative, `int`
otherwise, 64 bits when a value needs it, or the fixed underlying type. The scanner writes
that type into every enum-typed AST node, and enum constants are inlined like `const`s.

**NULL.** A port never sees a NULL pointer: inputs never contain one and the proxy sends
NULL calls to C. So the rules translate `p == NULL` to `false` and `p != NULL`, `!p` and
`if (p)` accordingly, and the primer tells models to drop NULL checks. The NULL branch
keeps running, in C.

**Bounds in the oracle.** Every buffer and string gets one guard element past its end,
poisoned with `ASAN_POISON_MEMORY_REGION`. ASan allocates at least one byte for
`malloc(0)`, so without the guard a read of element 0 of an empty buffer looked defined.

**Other files.** A file whose other functions use symbols from other files still links:
the oracle adds trapping stubs for symbols the linker cannot resolve. The function under
test never calls them, because calls outside the file are blockers. If one were reached,
the case would count as a crash.

**Proxy safety.** Before calling Blood, the proxy falls back to the C original when any
pointer is `NULL`, a signed length is negative, or a mutable buffer overlaps another pointer
argument. Blood traps on all three, and all three are defined, or at least possible, in C.

**Declared extents.** A parameter written `T name[N]` with a constant `N` is a buffer of
length N. A caller that passes `&local` for a one-element out-parameter gets the local boxed
in a `[T; 1]` temporary and copied back after the call. A boxed call inside a condition or
`return` is refused, because there is nowhere to copy back.

**Pointers into a buffer.** `p + off`, `off + p` and `&p[k]`, over a buffer parameter, a
local or global array, or an array field, pass the subslice `p[off..]`; an array field
`q->lane` passes `q.lane`. Blood cannot assign through a subslice, so libc loops index the
base buffer, `out[off + k]`. A `memmove` within one buffer copies forward or backward,
whichever way leaves the overlap intact. Arithmetic on a cast pointer (`(uint8_t *)w + 1`)
is left to a model, because its offset counts different elements. Taking `&p[k]` of a
parameter lets the pointer escape, so `k` no longer bounds the parameter's length. Where the
callee takes one element, `&p[k]` is still boxed, because two mutable subslices of one array
in one call are refused by Blood.

**libc and libm.** `memset`, `memcpy`, `memmove`, `memcmp`, `strlen`, `strcmp` and `strncmp`
become loops and helpers in `crossmatch_libc.blood`. The oracle compares their results with
`cm_strcmp`/`cm_strncmp`, which keep the sign and magnitude of the shipped library, because
ASan's interceptors return only -1, 0 or 1. `fabs`, `sqrt`, `floor`, `ceil` and `trunc` and
their `f` variants are exact in IEEE 754, so Blood's versions give the same bits.
`isfinite`, `isnan` and `isinf` are matched in both macOS's form (`__inline_isfinited` and
friends) and glibc's (`__builtin_isfinite`, `__builtin_isinf_sign`). Other libm functions
differ in the last bit between libraries and stay blocked.

**Evidence.** A function with no inputs is checked by its one possible call. A function whose
results are all equal still counts as checked when the calls changed its buffers or globals.

## Consequences

The number of portable functions grows from pure scalar code to typical parsing, encoding and
reporting code. What is still blocked: pointer returns, pointers inside structs, pointer
arithmetic the rules cannot rewrite (the model may), function pointers, unions, bit-fields,
`static` locals, `goto`, `setjmp`, allocation and file I/O.
