# Specification Quality Checklist: Agent harness

**Purpose**: Validate the completeness and quality of this context's specification before it is
used to plan further work

**Created**: 2026-12-15

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at 78a3ad7 and this change. The
investigation that came first is [research.md](../research.md).

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for owners and operators (a Run that ends, a Run that can be seen, a Run that nobody else can execute), not implementation steps
- [x] CHK002 Every user story has a priority, an independent test that selects its tests, and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions say what was not verified: the stall window against production latencies, locking on MySQL (the suite's database is SQLite), exactly-once recovery of a tool with an external effect

## Requirement completeness

- [x] CHK005 Every functional requirement names the invariant that makes it testable, or says why none does (FR-012)
- [x] CHK006 Every acceptance scenario that failed before this change names the gap it closed
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain; what is left is the maintainer's decisions and operations (T017 to T024, M1 to M10 of research.md), none of which blocks the context
- [x] CHK008 The twelve capabilities that the request asked about are classified, each with the state of the code at the base, the classification, what this change does and a command that reproduces it
- [x] CHK009 The eight acceptance criteria of the request map to tests (research.md, section 2)
- [x] CHK010 Evidence anchoring and the independent security assessment are named as out of scope and nothing here touches them

## Testability and traceability

- [x] CHK011 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK012 Every enforced invariant has a required mutant, and the kill list passes as an unprivileged user
- [x] CHK013 Every gap of the context has a Convergence task in tasks.md (`test_registry.py`) and a resolution, regression tests and a required mutant in the catalogue
- [x] CHK014 The tests run the real engine, not a copy of its logic (a scripted provider and scripted tools)
- [x] CHK015 Ordinary chat is proved unchanged by the tests of INV-HRN-01 and by the rest of the suite and Core's unit tests (four files that copy the engine's loop gained an attribute in their stand-ins, no expectation changed; the one added cost is an indexed read of the Run row per Action write)

## Safety of the text

- [x] CHK016 No real credential, personal name or exploit-level recipe appears in the specification, the tests or the documents; the tests use canary values, and an event of the harness never holds a prompt, a tool argument, a tool output or the text of an error (INV-HRN-10)
- [x] CHK017 The harness adds no table, column, status, process, queue or dependency (INV-HRN-02), and its read route answers a foreign Run like a missing one (INV-HRN-07)
