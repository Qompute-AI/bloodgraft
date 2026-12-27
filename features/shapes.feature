Feature: BloodTyping gives pointers, structs, globals and I/O a Blood shape
  Every supported C shape maps to a Blood parameter whose C ABI is known (ADR 0005).
  Anything without a faithful shape is blocked with a reason and, where possible, a fix.

  Background:
    Given the C fixture "mem.c"
    When I scan it

  Scenario Outline: Supported shapes have exact Blood signatures
    Then function "<name>" is portable
    And its Blood signature is "<signature>"

    Examples:
      | name        | signature                                                         |
      | count_byte  | fn count_byte(buf: [u8], len: u64, c: u8) -> u64                  |
      | fill        | fn fill(mut out: [u8], n: u64, v: u8)                             |
      | add_into    | fn add_into(mut dst: [i32], src: [i32], n: u64)                   |
      | my_strlen   | fn my_strlen(s: [i8]) -> u64                                      |
      | manhattan   | fn manhattan(a: Point, b: Point) -> i32                           |
      | midpoint    | fn midpoint(a: Point, b: Point) -> Point                          |
      | box_area    | fn box_area(b: BoxT) -> i64                                       |
      | box_grow    | fn box_grow(mut b: BoxT, d: i32)                                  |
      | divmod      | fn divmod(a: i32, b: i32, mut q: [i32], mut r: [i32])             |
      | tick        | fn tick(mut g: Globals) -> i32                                    |
      | record      | fn record(mut g: Globals, v: u32)                                 |
      | to_hex      | fn to_hex(b: u8, mut out: [i8])                                   |
      | print_point | fn print_point(p: Point) needs { CIo }                            |
      | report      | fn report(name: [i8], v: i32) needs { CIo }                       |
      | echo_upper  | fn echo_upper() -> i32 needs { CIo }                              |

  Scenario: Buffer lengths are tied to their length parameter
    Then parameter "buf" of "count_byte" is a buffer of length "len"
    And parameter "dst" of "add_into" is a buffer of length "n"
    And parameter "src" of "add_into" is a buffer of length "n"
    And parameter "q" of "divmod" is a buffer of fixed length 1
    And parameter "out" of "to_hex" is a buffer of fixed length 2
    And parameter "s" of "my_strlen" is a NUL-terminated string

  Scenario: Structs become C-layout Blood structs
    Then the Blood struct "Point" has fields "x: i32, y: i32"
    And the Blood struct "BoxT" has fields "lo: Point, hi: Point, tag: [u8; 4], area: i64"

  Scenario: Mutable globals become one state struct, constant tables become constants
    Then the Blood struct "Globals" has fields "counter: i32, hist: [u32; 8]"
    And "HEX" is a Blood constant of type "[u8; 16]"
    And function "to_hex" reads the constant "HEX"

  Scenario Outline: What still has no faithful shape is blocked, with the reason
    Then function "<name>" is blocked because "<code>"

    Examples:
      | name         | code                   |
      | identity_ptr | pointer-return         |
      | read_file    | file-io                |
      | sum_unknown  | pointer-length-unknown |

  Scenario: A shape override unblocks a pointer of unknown length
    When I scan it with the shape "sum_unknown.p=fixed:8"
    Then function "sum_unknown" is portable
    And parameter "p" of "sum_unknown" is a buffer of fixed length 8
