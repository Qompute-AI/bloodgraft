Feature: Side effects in expressions and locals of file-only types
  `out[o++] = v` is the statement with `o`'s old value, followed by `o = o + 1`, when `o`
  appears once in the statement. A variable used twice with `++` is left to a model, since
  the order would matter. Locals may use structs and enums that no signature mentions.

  Background:
    Given the C fixture "effects.c"
    When I scan it

  Scenario Outline: The rules draft these functions
    Then the rules draft "<name>"

    Examples:
      | name        |
      | run_lengths |
      | reverse     |
      | widest      |
      | count_modes |
      | split_sum   |
      | fill3_sum   |
      | bool_count  |

  Scenario: Two references to an incremented variable are left to a model
    Then the rules leave "twice" because "uses again"

  @blood
  Scenario: The drafts are verified against C
    Given I prime a port package
    When I graft every function by rule and verify against C
    Then "run_lengths", "reverse", "widest" and "count_modes" are verified
    And "split_sum", "fill3_sum", "bool_count" and "split" are verified
