# Specification Quality Checklist: Conversation

**Purpose**: Validate the completeness and quality of this context's specification before it is
used to plan remediation

**Created**: 2026-12-10

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at 25af2f7.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for tenants, not implementation steps
- [x] CHK002 Every user story has a priority, an independent test and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions name the boundary with neighbouring contexts and the 404 convention

## Requirement completeness

- [ ] CHK005 Every functional requirement names the invariant that makes it testable (open
  2026-12-26: FR-016 and FR-017 have none, and FR-014 and FR-015 name proposed invariants that
  are not catalogued yet)
- [x] CHK006 Every acceptance scenario that fails today names its gap
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain
- [x] CHK008 Edge cases cover participants, ordering ties, erasure coupling and layered guards

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK010 Every enforced invariant has a required mutant or a recorded exemption (INV-CNV-02)
- [x] CHK011 Every gap of the context has a Convergence task in tasks.md (`test_registry.py`)
