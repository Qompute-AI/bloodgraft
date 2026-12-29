"""The language-aware primer: what a model must know to write Blood that replaces C.

Every rule here was checked against the Blood 0.0.25 compiler (`blood guide`, and programs
built and run while writing Crossmatch). The primer is shipped in every corpus and prompt so
that a small model does not have to have seen Blood before.
"""

from __future__ import annotations

PRIMER_VERSION = "blood-0.0.25/4"

TYPE_TABLE = (
    ("int8_t / signed char", "i8"),
    ("uint8_t / unsigned char", "u8"),
    ("int16_t / short", "i16"),
    ("uint16_t / unsigned short", "u16"),
    ("int32_t / int", "i32"),
    ("uint32_t / unsigned int", "u32"),
    ("int64_t / long / long long", "i64"),
    ("uint64_t / unsigned long / size_t", "u64"),
    ("float", "f32"),
    ("double", "f64"),
    ("bool / _Bool", "bool"),
)

PRIMER = f"""\
# Porting C functions to Blood ({PRIMER_VERSION})

You write the body of one Blood function that must behave exactly like a C function, on every
input for which the C function is defined. A sanitized C oracle and the Blood compiler judge
the result; you get their messages back if you are wrong.

## Types
{chr(10).join(f"- C `{c}` is Blood `{b}`" for c, b in TYPE_TABLE)}

## Syntax
- No semicolons. `let` declares a mutable variable: `let t = a % b`. There is no `mut` on locals.
- To change a variable, assign without `let`: `n = n + 1i32`. Writing `let n = n + 1i32`
  inside a block makes a NEW `n` that disappears at the end of the block, so a loop that
  counts that way never ends.
- `if` and `match` are expressions: `if a > b {{ a }} else {{ b }}`. The last expression of a
  block is its value, so there is usually no `return`. Use `return x` only for early exit.
- Integer literals need a type suffix: `0u32`, `1i64`, `255u8`. Floats too: `1.5f64`.
- There is no `as`. Convert with methods: `x.to_u8()`, `x.to_i64()`, `x.to_f64()`.
- Operators `+ - * / % & | ^ << >> ~ !` and comparisons need operands of the same type.
- `&&` and `||` work on `bool`. A comparison is a `bool`, not an `int`: where C returns an
  `int` from a comparison, write `if a < b {{ 1i32 }} else {{ 0i32 }}`.
- Loops: `while cond {{ ... }}` with `let` variables, or
  `loop (i: u64 = 0u64, acc: u64 = 0u64) {{ if i > n {{ break acc }}
  continue(i + 1u64, acc + i) }}`.
  A `loop` needs `break` or `return`. There is no `for (;;)` and no `goto`.
- Call another ported function by its plain name, for example `abs32(x)`.

## Arithmetic semantics (this is where ports go wrong)
- By default `+ - *` and unary `-` TRAP on overflow. Signed overflow is undefined in C, so those
  inputs are not tested and the default is right for signed types.
- Unsigned arithmetic wraps in C. Put `@overflow(wrap)` on the line above the function when the
  C function does unsigned `+`, `-`, `*`, unary `-` or `<<`. The wrapper is already written for
  you if the function needs it.
- Division and remainder by zero trap in Blood and are undefined in C, so they are not tested.
- Integer conversions never trap; they wrap like C: `(-4i64).to_u64()` is 18446744073709551612.
- A float converted to an integer stops at the type's limits; NaN becomes 0. C is undefined for
  those inputs, so they are not tested.
- Floating point is compared bit for bit, except that every NaN equals every NaN. Do not
  reorder additions or multiplications; `a * b + c` and `c + a * b` can differ in the last bit.

## Memory, structs, globals and I/O (the signature tells you which apply)
- A C buffer `T *p` with a length arrives as a slice: `p: [T]` (read-only) or `mut p: [T]`.
  Index it with a `u64`: `p[i]`, and `p.len()` is its element count. The C length parameter
  is still there, so loops over `n` work as in C.
- A C string `const char *s` arrives as `s: [i8]` (or `[u8]`) that INCLUDES the terminating
  0, so `while s[i] != 0i8 {{ ... }}` reads the same bytes as C.
- A pointer used as one value (`*q = ...`) arrives as a slice of length 1: write `q[0u64]`.
- Pointer parameters are never NULL in the port, because NULL calls stay in C. Drop C's NULL
  checks: `if (p == NULL) return ERR;` has no Blood counterpart, and `p != NULL` is `true`.
- Structs keep their C fields: `p.x`, `b.lo.x`, `b.tag[0u64]`. `const S *b` is `b: S`,
  `S *b` is `mut b: S`, and a struct passed by value is `a: S`. Copy before changing a
  by-value struct: `let c = a`. Build one with `Point {{ x: 1i32, y: 2i32 }}`.
- Mutable C globals are fields of the first parameter `mut g: Globals`: read and write
  `g.counter`, `g.hist[i]`. Pass it on to ports that need it: `other(mut g, x)`.
- Constant tables keep their C names: `HEX[(b & 15u8).to_u64()]`.
- Fixed arrays are `[T; N]`: `let buf: [u8; 4] = [0u8; 4]`.
- Pass slices and structs on to other ports by name: `count(p, n)`, `fill(mut out, n, v)`.
  C's `p + off` and `&p[off]` are the subslice `p[off..]` (`fill(mut out[off..], n, v)`),
  and an array field `q->lane` is `q.lane`. Blood cannot assign through a subslice, so
  write `out[off + i] = v`, not `out[off..][i] = v`.
- A function without a return type ends without a value. Use `return` to leave early.
- Output and input go only through these helpers; `fd` is `1i32` for stdout, `2i32` for stderr:
  `io_put_str(fd, "text")`  `io_put_bytes(fd, bytes)`  `io_put_char(fd, c) -> i32`
  `io_put_i64(fd, v, width, zero, left)` for `%d`  `io_put_u64(...)` for `%u`
  `io_put_hex(fd, v, width, zero, left, upper)` for `%x`/`%X`  `io_put_oct(...)` for `%o`
  `io_put_c(fd, c, width, left)` for `%c`  `io_put_s(fd, s, width, left)` for `%s`
  `io_get_char() -> i32` for `getchar()` (`-1` at the end of input).
  `printf("x=%5d\n", v)` is `io_put_str(1i32, "x=")`,
  `io_put_i64(1i32, v.to_i64(), 5u64, false, false)`, `io_put_str(1i32, "\n")`.
  `%d` takes the value as `i64` and `%u`/`%x` as `u64`: convert through the C argument's
  width first, so `%u` of an `int` -1 is `(v.to_u32()).to_u64()`. In Blood strings, write
  `$` as `$$`.

## What is not allowed
- Calls to functions that are not ported yet, and any I/O except the helpers above.
- Changing the signature. You only write the body.

## Output format
Reply with only the body of the function, in a single ```blood code block.
"""


def type_rows() -> list[dict[str, str]]:
    return [{"c": c, "blood": b} for c, b in TYPE_TABLE]
