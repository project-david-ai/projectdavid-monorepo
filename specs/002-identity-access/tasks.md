# Tasks: Identity and access

**Input**: Design documents from `/specs/002-identity-access/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. AGENTS.md forbids edits under `apps/` and
`packages/` until the cutover, so each fix lands in the legacy repository in brackets and
reaches this monorepo through the catch-up import; its gap test then passes unexpectedly and the
task ends by flipping the catalogue entry. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-IAM-01 to INV-IAM-09 and PI-02 under context `identity` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove hash-only storage, admission and protected keys (INV-IAM-01 to INV-IAM-03) in `tests/invariants/test_iam.py`
- [X] T003 [P] [US2] Prove the quarantine process, the mutation fence and the receipt key (PI-02, INV-IAM-04, INV-IAM-05) in `tests/invariants/test_iam.py`
- [X] T004 [P] [US3] Prove external identity uniqueness and profile authority (INV-IAM-06, INV-IAM-07), with GAP-05 as a strict expected failure (INV-IAM-09), in `tests/invariants/test_iam.py`
- [X] T005 [P] [US4] Encode GAP-10 as a strict expected failure (INV-IAM-08) in `tests/invariants/test_iam.py`
- [X] T006 Required mutants M-IAM-01 to M-IAM-16, M-PI02-01 and M-PI02-02 in `tests/invariants/mutation/kill_list.yaml`
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 13 test functions, 2 gaps encoded, 18 of 18 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

Each task ends by setting the invariant's status and the gap entry in
`tests/invariants/invariants.yaml`, adding a required mutant for the new guard in
`mutation/kill_list.yaml`, and re-rendering the contracts.

- [ ] T008 [P] [US4] GAP-10 (medium): answer 404 for foreign ids in runs, threads, messages, assistants and files (the `_assert_owner` helpers in Core and the services package) [legacy: projectdavid-core, projectdavid-services]; in the same change, move the enforced tests that pin 403 for strangers (`test_conversation.py`, `test_assistants.py`, `test_knowledge.py`, `test_runs.py`) to 404 (001: T031)
- [ ] T009 [P] [US3] GAP-05 (medium): align Core's `UserUpdate` serializer with the editable `User` columns, or answer 422 for fields that do not exist [legacy: projectdavid-core] (001: T032)

## Dependencies and execution order

- Phase 1 is complete.
- T008 touches every context's owner checks; GAP-01 in
  [003 tasks](../003-conversation/tasks.md) (T008 there, done 2026-12-11) already answers 404
  for a stranger's thread read, so T008 must keep that answer.
- T009 is independent.
