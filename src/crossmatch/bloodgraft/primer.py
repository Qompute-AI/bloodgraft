"""The language-aware primer: what a model must know to write Blood that replaces C.

Every rule here was checked against the Blood 0.0.25 compiler (`blood guide`, and programs
built and run while writing Crossmatch). The primer is shipped in every corpus and prompt so
that a small model does not have to have seen Blood before.
"""

from __future__ import annotations

PRIMER_VERSION = "blood-0.0.25/1"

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

## What is not allowed
- Pointers, global state, I/O and calls to functions that are not ported yet. If the C needs
  them, say so instead of guessing.
- Changing the signature. You only write the body.

## Output format
Reply with only the body of the function, in a single ```blood code block.
"""


def type_rows() -> list[dict[str, str]]:
    return [{"c": c, "blood": b} for c, b in TYPE_TABLE]
