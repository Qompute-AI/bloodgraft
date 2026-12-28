Feature: BloodGraft writes the Blood side of a port
  Mechanical functions are drafted by rule. Everything else goes to a model through a
  loop whose judges are the Blood compiler and the sanitized C oracle. Nothing is accepted
  because a model said so.

  Background:
    Given the C fixture "arith.c"
    And I scan it

  Scenario Outline: Mechanical functions are drafted by rule
    When I draft "<name>" by rule
    Then the draft succeeds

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
      | fib      |
      | dist32   |
      | shl32    |

  Scenario: Loops are drafted by the statement rules, copying assigned parameters
    When I draft "gcd" by rule
    Then the draft succeeds
    And the draft contains "let a_v = a"

  Scenario: Hidden state is left as a stub, with the reason
    When I draft "next_id" by rule
    Then the draft fails because "static-local"

  Scenario: Priming writes a trapping stub for every portable function
    When I prime a port package
    Then the package has a file for "add32"
    And the status of "add32" is "stub"
    And the file for "add32" contains "assert false"
    And the package has no file for "next_id"
    And the status of "next_id" is "blocked"
    And the manifest records the source hash

  Scenario: Priming again never overwrites a body
    When I prime a port package
    And I write the body "(a + b)" for "add32" as "drafted"
    And I prime the same package again
    Then the status of "add32" is "drafted"
    And the body of "add32" is "(a + b)"

  Scenario: Unsigned arithmetic gets the wrapping annotation
    When I prime a port package
    Then the file for "addu32" contains "@overflow(wrap)"
    And the file for "add32" does not contain "@overflow(wrap)"

  @blood
  Scenario: Rule drafts are kept only when the compiler and the oracle agree
    When I prime a port package
    And I graft every function by rule and verify against C
    Then the status of "add32" is "verified"
    And the file for "add32" contains "status=verified"
    And the status of "abs32" is "verified"
    And the status of "dist32" is "verified"
    And the status of "fib" is "verified"
    And the status of "below_limit" is "verified"
    And the status of "gcd" is "verified"

  @blood
  Scenario: A model loop repairs a wrong body using the counterexample
    When I prime a port package
    And I run the loop for "max32" with these answers
      | answer                                  |
      | if a > b { b } else { a }               |
      | if a > b { a } else { b }               |
    Then the loop ends "verified" after 2 attempts
    And the second request mentions "max32("

  @blood
  Scenario: A model loop repairs a body that does not compile
    When I prime a port package
    And I run the loop for "max32" with these answers
      | answer                                  |
      | if a > b { a } else { nonsense_name }   |
      | if a > b { a } else { b }               |
    Then the loop ends "verified" after 2 attempts
    And the second request mentions "unbound_name"

  @blood
  Scenario: The loop gives up and leaves a trapping stub, never a wrong port
    When I prime a port package
    And I run the loop for "max32" with these answers
      | answer                                  |
      | a                                       |
      | b                                       |
    Then the loop ends "exhausted" after 2 attempts
    And the status of "max32" is "differs"
    And the file for "max32" contains "assert false"
