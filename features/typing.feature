Feature: BloodTyping scans a C file and decides what can be ported
  BloodTyping reads the clang AST, resolves every type to a fixed-width Blood type,
  and states, per function, whether it can be ported and why not.

  Background:
    Given the C fixture "arith.c"
    When I scan it

  Scenario Outline: Scalar functions that only use their inputs are portable
    Then function "<name>" is portable
    And its Blood signature is "<signature>"

    Examples:
      | name        | signature                           |
      | add32       | fn add32(a: i32, b: i32) -> i32     |
      | addu32      | fn addu32(a: u32, b: u32) -> u32    |
      | is_even     | fn is_even(n: u32) -> bool          |
      | low_byte    | fn low_byte(x: u32) -> u8           |
      | madd        | fn madd(a: f64, b: f64) -> f64      |
      | below_limit | fn below_limit(x: i32) -> i32       |

  Scenario Outline: Memory, globals and I/O get shapes instead of blockers (ADR 0005)
    Then function "<name>" is portable
    And its Blood signature is "<signature>"

    Examples:
      | name       | signature                                       |
      | first_byte | fn first_byte(p: [u8]) -> i32                   |
      | bump       | fn bump(mut g: Globals) -> i32                  |
      | twice_bump | fn twice_bump(mut g: Globals) -> i32            |
      | say        | fn say(x: i32) -> i32 needs { CIo }             |

  Scenario Outline: Hidden state is still blocked, with the reason
    Then function "<name>" is blocked because "<code>"

    Examples:
      | name    | code         |
      | next_id | static-local |

  Scenario: The behavior graph orders ports so callees come first
    Then "add32" is ported before "dist32"
    And "abs32" is ported before "dist32"
    And "dist32" calls "add32" and "abs32"
    And "fib" is recursive

  Scenario: Static functions are scanned and marked internal
    Then function "helper_sq" is internal
    And function "sq_plus_one" is not internal

  Scenario: Functions from included headers are not reported
    Then no function named "uint32_t" or "printf" is reported
