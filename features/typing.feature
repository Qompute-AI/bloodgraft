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

  Scenario Outline: Functions that depend on state or memory are blocked, with the reason
    Then function "<name>" is blocked because "<code>"

    Examples:
      | name       | code          |
      | first_byte | pointer-param |
      | bump       | global-state  |
      | say        | external-call |
      | next_id    | static-local  |
      | twice_bump | calls-blocked |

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
