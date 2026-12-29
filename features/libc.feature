Feature: libc memory, string and exact libm calls are ported
  memset, memcpy, memmove, memcmp, strlen, strcmp and strncmp become loops and helpers
  with the C results. fabs, sqrt, floor, ceil, trunc, isfinite, isnan and isinf map to
  Blood's exact IEEE operations. sin, pow and the like are not exact across libraries, so
  functions that call them are not portable.

  Background:
    Given the C fixture "libc.c"
    When I scan it

  Scenario Outline: Calls to supported libc functions are not blockers
    Then function "<name>" is portable

    Examples:
      | name          |
      | clear_to      |
      | zero_words    |
      | copy_words    |
      | reset_pair    |
      | copy_pair     |
      | same_bytes    |
      | raw_memcmp    |
      | order         |
      | length        |
      | same_prefix   |
      | through_local |
      | hypot2        |
      | is_fin        |
      | fin_builtin   |
      | nan_builtin   |
      | inf_sign      |
      | inf_sign_f    |

  @blood
  Scenario: Every function is drafted by rule and verified against C
    Given I prime a port package
    When I graft every function by rule and verify against C
    Then every portable function is "verified"
