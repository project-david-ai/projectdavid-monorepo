# Specification Quality Checklist: Platform domain invariant baseline

**Purpose**: Validate the completeness and quality of the baseline specification before it is
used to plan remediation

**Created**: 2026-12-10

**Feature**: [spec.md](../spec.md)

**Note**: Generated for the reverse-engineered baseline; reviewed by the author against the
code on `dev` at 25af2f7, FR-021 to FR-024 on 2026-12-26 at e0e16e4, and the whole specification
with FR-025 to FR-031 on 2026-12-30 at 4607329, FR-033 and FR-034 on 2026-12-31 with the change
that adds them.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for tenants and operators, not implementation steps
- [x] CHK002 Every user story has a priority, an independent test and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions name what was not verified (infrastructure, locks, private repositories)

## Requirement completeness

- [x] CHK005 Every functional requirement names the invariants that make it testable. FR-024 is
  covered for the inference image alone (INV-ARC-08), and says so; the other images are T221
- [x] CHK006 Every invariant has an id, a context, a kind, a rule, a status and a code location
- [x] CHK007 Every registered gap names its invariant, severity, location, impact and remediation
- [x] CHK008 No `[NEEDS CLARIFICATION]` markers remain (the one judgement call, 404 for foreign ids, is recorded as research decision D5)
- [x] CHK009 Edge cases cover concurrency, replays, layered guards and missing configuration

## Testability and traceability

- [x] CHK010 Success criteria are measurable and checked by the suite (`test_registry.py`, `test_kill_list.py`)
- [x] CHK011 Every invariant is proved by at least one test; gaps are strict expected failures
- [x] CHK012 Every enforced invariant has at least one required mutant, or a recorded exemption
- [x] CHK013 Generated contracts are checked for staleness

## Notes

- No invariant is exempt from mutation today (the baseline exempted INV-CNV-02, whose read-side
  check did not exist, and INV-ARC-01, a static property of the source tree).
- At the baseline six invariants were fully violated (INV-IAM-08, INV-IAM-09, INV-CNV-07,
  INV-DST-02, PI-06, PI-11); all are enforced today. Two invariants are partial: PI-19 (GAP-53) and
  INV-IAM-17 (GAP-223).
