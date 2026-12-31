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
- [x] CHK004 Assumptions name the infrastructure and configuration left out (providers, the billing service,
  when an operator replaces a key)

## Requirement completeness

- [x] CHK005 Every functional requirement names the invariant that makes it testable (FR-022 to FR-034 since
  2026-12-27, tasks T034; FR-035 names INV-RUN-08, which a Kimi Run meets since 2026-12-30, T040)
- [x] CHK006 Acceptance scenarios state the outcomes the tests assert (conflicts, refusals, no-ops)
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain
- [x] CHK008 Edge cases cover replays, database constraints, recovery proof and lock order

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK010 Every enforced invariant has a required mutant
- [x] CHK011 Open work is in tasks.md: of what the reading of 2026-12-26 found, nothing is left since T040 (2026-12-30)
- [x] CHK012 The replacement of the operator's keys is a requirement with a runbook, a way back and a statement
  of what it does not undo (FR-037, checked 2026-12-30 against `dev` at 4607329a)
