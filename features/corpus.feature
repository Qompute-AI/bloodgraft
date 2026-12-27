Feature: Crossmatch writes language-aware SLM corpora from verified work only
  A corpus record exists only for a body the compiler and the oracle accepted, or for a
  rejected attempt paired with the exact reason and the accepted fix. Each record carries the
  Blood primer, so a model that has never seen Blood can learn from it directly.

  Background:
    Given the C fixture "arith.c"
    And I scan it
    And I prime a port package

  Scenario: Only verified functions become training pairs
    Given "max32" has the verified body "if a > b { a } else { b }"
    And "add32" has the unverified body "(a + b)"
    When I write the corpus
    Then "chat.jsonl" has 1 record
    And the chat record for "max32" has a system, a user and an assistant message
    And the system message is the Blood primer
    And the assistant message contains the verified body
    And "pairs.jsonl" has 1 record

  Scenario: The behavior graph is exported for planning agents
    When I write the corpus
    Then "graph.jsonl" has one record per scanned function
    And the graph record for "dist32" lists callees "abs32" and "add32"
    And the graph record for "next_id" has the blocker "static-local"

  Scenario: A prompt pack is ready for any chat-format SLM
    When I export the prompt for "gcd"
    Then the prompt has a system and a user message
    And the user message contains the C source of "gcd"
    And the user message contains "fn gcd(a: u32, b: u32) -> u32"

  @blood
  Scenario: A repaired loop becomes a multi-turn repair record
    When I run the loop for "max32" with these answers
      | answer                    |
      | if a > b { b } else { a } |
      | if a > b { a } else { b } |
    And I write the corpus with the loop outcomes
    Then "repairs.jsonl" has 1 record
    And the repair record shows the counterexample before the fix
