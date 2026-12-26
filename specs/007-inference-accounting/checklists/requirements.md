# Specification Quality Checklist: Inference accounting and credentials

**Purpose**: Validate the completeness and quality of this context's specification before it is
used to plan changes

**Created**: 2026-12-10

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at 25af2f7. CHK005 and CHK011 were reviewed
again on 2026-12-26 against `dev` at `e0e16e4`.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for tenants and billing, not implementation steps
- [x] CHK002 Every user story has a priority, an independent test and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions name the infrastructure and configuration left out (providers, key rotation)

## Requirement completeness

- [ ] CHK005 Every functional requirement names the invariant that makes it testable (FR-022 to FR-035
  name Core unit tests, or no test yet: tasks T034)
- [x] CHK006 Acceptance scenarios state the outcomes the tests assert (conflicts, refusals, no-ops)
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain
- [x] CHK008 Edge cases cover replays, database constraints, recovery proof and lock order

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK010 Every enforced invariant has a required mutant
- [x] CHK011 Open work is in tasks.md: Phase 4 holds what the reading of 2026-12-26 found, not yet
  registered in the catalogue
