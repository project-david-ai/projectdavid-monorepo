# Specification Quality Checklist: Memory across sessions

**Purpose**: Validate the completeness and quality of this specification before it is used to plan
further work

**Created**: 2026-12-30

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author of this list against the code on `dev` at 4607329. The spec was
written with the build on 2026-12-29, without a checklist.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete.

## Content quality

- [x] CHK001 Requirements state outcomes for a tenant's app, its end users and the account's owner (what is remembered, for whom, who reads and deletes it), not implementation steps
- [x] CHK002 Every user story has a priority and an acceptance that can be tried
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 The maintainer's choice (no memory where nobody is named) is recorded with its reason and its alternative (plan.md, design decisions)

## Requirement completeness

- [x] CHK005 Every functional requirement is covered by an invariant: FR-001 and FR-005 by INV-MEM-03, FR-002 by INV-MEM-01, FR-003 and FR-004 by INV-MEM-02, FR-007 by INV-MEM-05, FR-008 and FR-009 by INV-MEM-04; FR-006 by the ledger's rules for an Action and the frames' contract, FR-010 by the SDK's own tests
- [x] CHK006 The bounds are stated as numbers, and what happens at each of them (a refusal that the model reads, a 422 or a 400)
- [x] CHK007 What a missing or unusable name does is stated for every case, and no case falls back to another person's notes or the account's
- [x] CHK008 No `[NEEDS CLARIFICATION]` markers remain

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test and has required mutants (`test_registry.py`; 16 test functions, 38 mutants)
- [x] CHK010 The limits of the proofs are named: the suite runs on SQLite with a scripted model, so what a real model chooses to save is not proved (spec, Assumptions)
- [x] CHK011 An Assistant that declares no memory is shown to behave as before

## Safety of the text

- [x] CHK012 Who can read a note, that erasure removes it, and that the model is told to save sensitive details only when the user asks, is stated
- [x] CHK013 No credential, tenant or deployment is named
