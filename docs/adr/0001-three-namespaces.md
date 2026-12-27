# ADR 0001: Three namespaces named for the stages of a transfusion

Status: accepted

## Context

Porting C to Blood has three separable jobs: deciding what can be ported, writing the Blood
side, and proving and installing it. Mixing them makes it hard to test each in isolation and
hard for an agent to call one stage alone.

## Decision

Crossmatch is one Python package with three namespaces:

| Namespace | Transfusion step | Job |
|---|---|---|
| `crossmatch.bloodtyping` | blood typing | Read the clang AST, map C types to Blood types, decide portability, build the behavior graph |
| `crossmatch.bloodgraft` | the graft | Write Blood bodies by rule or by model, inside a port package |
| `crossmatch.bloodtransplant` | the transplant | Prove the graft against a sanitized C oracle, then route callers to it |

Data passes between them as plain frozen dataclasses with `to_dict()`, so every stage can be
serialized, cached and handed to a model.

## Consequences

Each namespace has its own Gherkin feature file and can be used without the others. The CLI
is a thin layer over them.
