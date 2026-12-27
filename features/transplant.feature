Feature: BloodTransplant proves a port against a sanitized C oracle
  The C function is the specification. It is compiled with AddressSanitizer and
  UndefinedBehaviorSanitizer and run on generated inputs. Inputs that trigger undefined
  behavior in C are skipped and counted, never compared. A port is accepted only if it
  agrees with C on every remaining input.

  Background:
    Given the C fixture "arith.c"

  Scenario Outline: A faithful port matches on every usable input
    Given the port library "good.c"
    When I check "<name>"
    Then the verdict is "matched"
    And at least 16 inputs were usable

    Examples:
      | name     |
      | add32    |
      | addu32   |
      | max32    |
      | abs32    |
      | clamp32  |
      | mix32    |
      | is_even  |
      | madd     |
      | low_byte |
      | gcd      |
      | dist32   |

  Scenario: A port that disagrees is rejected with the smallest counterexample
    Given the port library "bad.c"
    When I check "max32"
    Then the verdict is "differs"
    And the counterexample is "max32(0, 0)"

  Scenario: Inputs that are undefined behavior in C are skipped, not compared
    Given the port library "good.c"
    When I check "shl32"
    Then the verdict is "matched"
    And some inputs were skipped as undefined behavior

  Scenario: Division by zero in C is never held against the port
    Given the port library "good.c"
    When I check "div32"
    Then the verdict is "matched"
    And some inputs were skipped as undefined behavior

  Scenario: A port that traps where C is defined is a difference
    Given the port library "trap.c"
    When I check "addu32"
    Then the verdict is "differs"
    And the reason mentions "trap"

  Scenario: A library that does not export the function is an error, not a pass
    Given the port library "good.c"
    When I check "fib"
    Then the verdict is "error"
    And the reason mentions "cm_fib"

  Scenario: A function whose C answer never varies proves nothing
    Given the C fixture "ub.c"
    And the port library "const.c"
    When I check "always_seven"
    Then the verdict is "unproven"
