# ADR 0003: The compiler and the oracle decide; models only propose

Status: accepted

## Context

Small models write plausible code that is wrong at the edges: unsigned wrap, integer
promotion, division semantics, the last bit of a float. A port pipeline that trusts a model's
answer, or a model's own claim that its answer is right, ships those bugs.

## Decision

* A drafter (rules, a scripted stand-in, a command, or an OpenAI-compatible server) returns
  text. Crossmatch extracts a body, writes it, and asks two judges in order: `blood check` and
  `blood build`, then the differential check against the sanitized C oracle.
* Feedback is the judge's own message: the compiler diagnostic, or the smallest failing input
  with both answers. It goes back to the drafter for the next attempt.
* After the last failed attempt the function returns to its previous body, or to a trapping
  stub, so the package always builds and never contains an unverified replacement.
* A function is only drafted after all of its in-file callees are verified, so its check
  judges the function, not a callee's stub.
* Model servers must be on loopback unless `--allow-remote` is given, because the prompt
  contains the source being ported.

## Consequences

Every corpus record is backed by a judgement, and failed attempts become repair examples with
the real feedback. A model with no prior Blood knowledge can be used, because the primer and
the judges carry the language rules.
