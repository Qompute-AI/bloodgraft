Feature: BloodTransplant routes callers to verified ports through a proxy
  The transplanted source keeps every original symbol and signature. A verified function's
  name now belongs to a proxy that calls the Blood export, and the original stays in the
  binary under another name, so `CROSSMATCH_TRANSPLANT=off` switches back without a rebuild.

  Background:
    Given the C fixture "arith.c"
    And I scan it
    And I prime a port package

  Scenario: Only verified functions are routed
    Given "max32" and "dist32" are marked verified
    When I plan the transplant
    Then "max32" and "dist32" are routed
    And "add32" stays in C because "status stub"
    And "next_id" stays in C because "status blocked"
    And the plan records the behavior graph

  Scenario: Callers reach the port through the original name, and the switch restores C
    Given "max32" is marked verified
    And the port library "bad.c" stands in for Blood
    When I plan the transplant
    And I build "app_main.c" against the transplanted source
    Then with the transplant on the program prints "10 10 1 50"
    And with the transplant off the program prints "9 10 1 50"

  @blood
  Scenario: A program using pointers, structs, globals and I/O runs on Blood unchanged
    Given the C fixture "mem.c"
    And I scan it
    And I prime a port package
    When I graft every function by rule and verify against C
    And I plan the transplant
    And I build "mem_main.c" against the transplanted source and the Blood library
    Then the program prints the same with the transplant on and off
    And every portable function is routed

  @blood
  Scenario: A program runs on real Blood ports with unchanged output
    When I graft every function by rule and verify against C
    And I plan the transplant
    And I build "app_main.c" against the transplanted source and the Blood library
    Then with the transplant on the program prints "9 10 1 50"
    And with the transplant off the program prints "9 10 1 50"
    And "max32", "dist32", "addu32" and "sq_plus_one" are routed
