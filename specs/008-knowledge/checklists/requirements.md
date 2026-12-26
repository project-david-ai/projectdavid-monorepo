# Specification Quality Checklist: Knowledge (files, vector stores, ingestion)

**Purpose**: Validate the completeness and quality of this context's specification before it is
used to plan remediation

**Created**: 2026-12-10

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at 25af2f7, and again on 2026-12-26 against
e0e16e4, when FR-008 to FR-019 were added.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for tenants, not implementation steps
- [ ] CHK002 Every user story has a priority, an independent test and acceptance scenarios (US6 has
  no test that CI runs: T034)
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions name the infrastructure replaced by stand-ins (Samba, Qdrant)

## Requirement completeness

- [ ] CHK005 Every functional requirement names the invariant that makes it testable (FR-001 to FR-007
  do; FR-008 to FR-019 have none yet: Phase 6 of tasks.md)
- [x] CHK006 Every acceptance scenario that fails today names its gap
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain (the link lifetime bound is left to its remediation task)
- [x] CHK008 Edge cases cover erasure drain, foreign store references, latent signers and layered guards

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test (`test_registry.py`)
- [x] CHK010 Every enforced invariant has a required mutant
- [x] CHK011 Every gap of the context has a Convergence task in tasks.md (`test_registry.py`)
