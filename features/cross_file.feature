Feature: Calls into other files
  A function that calls a function defined in another file can be ported when that file is
  linked in. The callee is imported into the port package with the functions of its own file
  it calls, and each is checked against C with its own file compiled in.

  Background:
    Given the C fixture "xfile/main.c"

  Scenario: Without the other file, the call is a blocker
    When I scan it
    Then function "scaled_twice" is blocked with "external-call"

  Scenario Outline: With the other file linked, the caller is portable
    When I scan it linked with "xfile/geom.c"
    Then function "<name>" is portable
    Examples:
      | name                 |
      | scaled_twice         |
      | distance_from_origin |
      | total                |

  Scenario: The callee and the helpers it calls come from their own file
    When I scan it linked with "xfile/geom.c"
    Then function "lib_manhattan" is imported from "geom.c"
    And function "lib_abs" is imported from "geom.c"
    And function "lib_count" is not imported

  Scenario Outline: Calls the import cannot carry stay blocked
    When I scan it linked with "xfile/geom.c"
    Then function "<name>" is blocked with "<code>"
    Examples:
      | name      | code         |
      | counted   | cross-file   |
      | clash     | cross-file   |
      | not_found | calls-blocked |
      | main      | entry-point  |

  @blood
  Scenario: Callers and imported callees are verified against C
    When I scan it linked with "xfile/geom.c"
    And I prime a port package
    And I graft every function by rule and verify against C
    Then every portable function is "verified"
