@blood
Feature: Ports of pointer, struct, global and I/O functions are verified like any other
  The Blood port receives slices, structs, the Globals state and the I/O service. The
  oracle observes the return value, every mutable parameter, every global and both output
  streams. A port is verified only if all of them agree with C on every defined input.

  Background:
    Given the C fixture "mem.c"
    And I scan it
    And I prime a port package

  Scenario Outline: Correct hand-written ports are verified
    When I graft the hand-written body of "<name>"
    Then the loop ends "verified"

    Examples:
      | name        |
      | count_byte  |
      | fill        |
      | add_into    |
      | my_strlen   |
      | parse_uint  |
      | manhattan   |
      | midpoint    |
      | box_area    |
      | divmod      |
      | tick        |
      | record      |
      | to_hex      |
      | print_point |
      | report      |
      | warn        |
      | echo_upper  |

  Scenario: The rules draft every portable function, and each one is verified against C
    When I graft every function by rule and verify against C
    Then every portable function is "verified"

  Scenario: A port that calls another verified port is verified after it
    When I graft the hand-written body of "box_area"
    And I graft the hand-written body of "box_grow"
    Then the loop ends "verified"

  Scenario Outline: A wrong port is rejected, naming what differs
    When I graft the wrong body of "<name>"
    Then the loop ends "exhausted"
    And the rejection points at "<part>"

    Examples:
      | name        | part      |
      | fill        | out[0]    |
      | tick        | g.counter |
      | print_point | stdout    |
      | my_strlen   | return    |

  Scenario: A wrong struct update is rejected at the field
    When I graft the hand-written body of "box_area"
    And I graft the wrong body of "box_grow"
    Then the loop ends "exhausted"
    And the rejection points at "b.tag[0]"
