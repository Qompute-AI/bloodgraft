Feature: C enums are integers with the type C gives them
  A C enum is an integer type: `unsigned int` when no enumerator is negative, `int`
  otherwise (as clang and GCC choose). Enum constants are inlined like other constants.

  Background:
    Given the C fixture "enums.c"
    When I scan it

  Scenario Outline: Enums map to the integer type C uses
    Then function "<name>" is portable
    And its Blood signature is "<signature>"

    Examples:
      | name      | signature                               |
      | check_len | fn check_len(n: u64) -> u32             |
      | sign_of   | fn sign_of(x: i32) -> i32               |
      | classify  | fn classify(v: i64) -> ResultT          |
      | is_ok     | fn is_ok(r: ResultT) -> i32             |

  Scenario: Struct fields of enum type have the enum's integer type
    Then the Blood struct "ResultT" has fields "status: u32, sign: i32, value: i64"

  @blood
  Scenario: Enum functions are drafted by rule and verified against C
    Given I prime a port package
    When I graft every function by rule and verify against C
    Then every portable function is "verified"
