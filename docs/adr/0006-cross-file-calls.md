# ADR 0006: Calls into other files

## Context

Crossmatch scans one translation unit at a time. A call to a function defined in another file
of the same program was an `external-call` blocker, so the caller, and every function that
calls it, stayed in C. In sentientNS most calls between files go to a function defined in
exactly one other `.c` file.

## Decisions

**Linking is explicit.** `scan_file(path, link=[...])` and `--link FILE` on every command
that takes a source name the other files of the program. Crossmatch does not search for them,
because two programs in one repository often define the same name (`usage`, `check`).

**Imports.** A call to a non-static function of a linked file imports that function, and
every function of its own file it reaches, into the caller's report and port package. Each
keeps its own `file`. Static functions of a linked file are never called directly, only
reached through an imported function.

**Refusals.** An import is refused, and the caller gets a blocker, when:

* the callee, or a function it reaches, is blocked in its own file (`calls-blocked`, with the
  callee's codes in the detail);
* one of them uses its own file's globals (`cross-file`): that state lives in the other
  file's `Globals`, which this port package does not have;
* one of them has the same name as a function here, or as a function imported from a
  different file (`cross-file`);
* it reads a constant table, or uses a struct, that differs from the one here (`cross-file`).
  Structs must be visible here with the same layout, normally through a shared header, so
  that the layout check after every build covers them.

Imports go one level: a linked file is scanned without links of its own, so its calls into a
third file stay blocked.

**Checking.** The oracle includes the file that defines the function under test, so its
static helpers are visible, and links every other file of the program as a separate object
built with the same sanitizers, the same `cm_strcmp`/`cm_strncmp`, and its `main` renamed.
An imported function is checked against its own file's C, and a caller against its own file
with the callee's file linked.

**`main`** is an `entry-point` blocker. It is the program's entry point, the harness renames
it, and a port of it would never be called.

**Transplant.** The transplanted source routes only the functions defined in that file.
Imported functions are listed as `defined in <file>`, and are routed when that file is
transplanted.

## Consequences

Callers of small helpers in other files become portable when the helpers are. On sentientNS
the linked scan finds 371 portable functions, against 353 with each file alone. The gain is
smaller than the number of callers blocked only by an external call, because most of those
callees are blocked in their own files (pointer parameters, global state, I/O). Two-level
imports and the other file's globals are not handled yet.
