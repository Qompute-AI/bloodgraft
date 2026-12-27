# ADR 0002: The oracle is a sanitized, forked C harness

Status: accepted

## Context

The oracle must say what the original C function returns, and must say "undefined" where C
gives no answer, because comparing a port against undefined behavior proves nothing.

## Decision

* Generate a harness that `#include`s the original source (so `static` functions are
  reachable and the code under test is exactly the shipped code) and renames any `main`.
* Compile it with `-fsanitize=address,undefined,float-cast-overflow`,
  `-fno-sanitize-recover=all` and `-ffp-contract=off`.
* Read all inputs first, then fork one child per input. In a fresh child every undefined
  input aborts and is reported, which recover mode does not do: UBSan in recover mode reports
  each source location once, so a second overflow on the same line passed silently.
* Mark each case on stderr before running it, so every sanitizer report is attributed to the
  input that caused it. A per-case `poll` timeout turns a hang into a `hang` result.
* Run the harness under a `sandbox-exec` profile that denies the network and writes outside
  its work directory.

## Consequences

* An input is `ok` (compared), `ub` (skipped and counted), `crash` or `hang` (skipped and
  counted). A port that disagrees only where C is undefined is accepted.
* Reading the inputs before forking matters: a child leaving through `exit()` rewinds the
  shared stdin offset, and the parent then re-read cases and attributed answers to the wrong
  inputs. A regression test covers this.
* Agreement is evidence over sampled inputs, not a proof.
