# Specification Quality Checklist: Execution authority

**Purpose**: Validate the completeness and quality of this context's specification before it is
used to plan further work

**Created**: 2026-12-16

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at 6943406 and this change. The
investigation that came first is [research.md](../research.md).

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for owners, operators and deployers (a model that cannot grant itself a tool, a Run whose identity cannot be forged, a route list that cannot grow silently, a key that can be made to read and nothing else), not implementation steps
- [x] CHK002 Every user story has a priority, an independent test that selects its tests, and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions say what was not verified: the reach of GAP-33 in a given deployment, rows written before the change, the private portal beyond its calls into Core, production, and the lack of any live probe

## Requirement completeness

- [x] CHK005 Every functional requirement names the invariant that makes it testable, or says why none does (FR-024)
- [x] CHK006 Every acceptance scenario that failed before this change names the gap it closed
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain; what is left is the maintainer's operations (T039 to T044, from section 8 of research.md; the confirmations T035 to T037 were given on 2026-12-17 and T038, M10, is done), none of which blocks the context
- [x] CHK008 The eight deliverables of the request are answered, each control is classified (verified, verified with proof added, gap fixed, decision built, left to the maintainer, by design) with the state of the code at the base, what this change does and a command that reproduces it
- [x] CHK009 The existing controls were distinguished from the genuine gaps before anything was changed: each of the twenty-six rows of research.md says which of the six it is, the first six gaps are the edges of rows 5, 6, 8, 9 and 13 and the next eight those of rows 17 to 23
- [x] CHK010 No parallel authentication or authorisation system was built: the declaration is the Assistant's `tools` array, the identity is the Run row, the open-route list is the route table, the kind of a key is the prefix the key service already stored, the rule for a message's Assistant is the one Run admission already applied; the new modules are a registry, two lists and two rules
- [x] CHK011 The product decisions with no single right answer (M1, M2, M3) are built in the safest form that keeps existing behaviour, and each names the alternative; the maintainer accepted all three as built on 2026-12-17; the fourth (M10, the instruction files) was decided by the maintainer and is done (research.md, section 8)

## Testability and traceability

- [x] CHK012 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK013 Every enforced invariant has a required mutant, and the kill list passes as an unprivileged user
- [x] CHK014 Every gap of the context has a Convergence task in tasks.md (`test_registry.py`) and a resolution, regression tests and a required mutant in the catalogue
- [x] CHK015 The tests run the real dispatcher, the real consumer handover, the real Run, Assistant, message and key services, the real route table, the training application's dependency and the production source, not a copy of their logic; expectation tables are written out by hand and do not read the code they judge
- [x] CHK016 Ordinary chat is proved unchanged by the rest of the suite, by Core's unit tests (the same result on the base and on this change) and by a count of the SQL statements of the operations the change touches (quickstart.md, section 5)

## Safety of the text

- [x] CHK017 No real credential, personal name or exploit-level recipe appears in the specification, the tests or the documents; the tests use canary values and the findings are stated at the level of the control, with no step-by-step use of a gap; the scan for a credential in source and every command that finds one print file names and never the value
- [x] CHK018 The change adds no table, column, status, route, process, queue or dependency; what a caller or an operator can newly see is listed in FR-024 (a 422 for a reserved Run metadata key, the turn counter and a reserved function name, a 404 for a message that names an Assistant its writer may not use, the optional `read_only` parameter and the 403 of a read-only key, fixed words for a removed tool, one cache miss per page)
