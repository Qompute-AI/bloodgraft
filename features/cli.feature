Feature: The crossmatch command line
  Every stage is a command with human output and `--json` for agents and CI.

  Scenario: scan explains what can be ported
    When I run "crossmatch scan tests/fixtures/c/arith.c"
    Then the exit code is 0
    And the output contains "portable  add32"
    And the output contains "blocked   next_id"
    And the output contains "can be ported"

  Scenario: scan --link imports calls into another file
    When I run "crossmatch scan tests/fixtures/c/xfile/main.c --link tests/fixtures/c/xfile/geom.c"
    Then the exit code is 0
    And the output contains "portable  scaled_twice"
    And the output contains "(from geom.c)"
    And the output contains "functions are imported from linked files"

  Scenario: scan --json is a stable, parseable report
    When I run "crossmatch scan tests/fixtures/c/arith.c --json"
    Then the output is JSON with "schema" equal to "crossmatch.scan/2"

  Scenario: graph prints porting layers and Mermaid
    When I run "crossmatch graph tests/fixtures/c/arith.c"
    Then the output contains "layer 0:"
    And the output contains "fib (recursive)"
    When I run "crossmatch graph tests/fixtures/c/arith.c --format mermaid"
    Then the output contains "dist32 --> abs32"

  Scenario: prompt prints chat messages for one function
    When I run "crossmatch prompt tests/fixtures/c/arith.c gcd"
    Then the output is JSON with "function" equal to "gcd"

  Scenario: an unknown function is a clear error
    When I run "crossmatch prompt tests/fixtures/c/arith.c nope"
    Then the exit code is 2
    And the error output contains "no function named"

  Scenario: doctor reports the toolchain
    When I run "crossmatch doctor --json"
    Then the output is JSON with "sanitizers" equal to "ok"
