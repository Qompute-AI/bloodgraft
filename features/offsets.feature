Feature: Pointers into the middle of a buffer
  C passes `p + off`, `&p[k]` and array fields of structs where a callee wants a pointer.
  The rules pass a subslice (`p[off..]`) or the field, and index the base buffer with the
  offset added where Blood cannot assign through a subslice.

  Background:
    Given the C fixture "offsets.c"
    When I scan it

  Scenario Outline: The rules translate pointers into a buffer
    Then function "<name>" is drafted by rule
    Examples:
      | name        |
      | fill_pairs  |
      | second_half |
      | tail_sum    |
      | quad_fill   |
      | copy_mid    |
      | shift_right |
      | shift_left  |
      | same_halves |
      | rest_len    |

  Scenario: Arithmetic on a cast pointer is left to a model
    Then function "cast_bytes" is not drafted because of "cast pointer"

  @blood
  Scenario: Every drafted function is verified against C
    Given I prime a port package
    When I graft every function by rule and verify against C
    Then every function drafted by rule is "verified"
