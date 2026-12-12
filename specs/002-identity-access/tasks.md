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

- [X] T008 [P] [US4] GAP-10 (medium): answer 404 for foreign ids in runs, threads, messages, assistants and files (the `_assert_owner` helpers in Core and the services package); in the same change, move the enforced tests that pin 403 for strangers (`test_conversation.py`, `test_assistants.py`, `test_knowledge.py`, `test_runs.py`) to 404 [done in `apps/core` and `packages/services`, 2026-12-12: a caller who cannot see a resource gets the answer for a missing id in the same words (`Run not found`, `Thread not found`, `Message not found`, `Assistant not found`, `File not found`), a thread participant and a user an assistant is shared with, who can see it, are told 403 on a change, the services file service reads through `_owned_by`, the signing route and the inference route follow, the inference route authenticates before it looks a run up, sharing checks the assistant and its owner before the target user, M-IAM-28 to M-IAM-43] (001: T031)
- [X] T009 [P] [US3] GAP-05 (medium): align Core's `UserUpdate` serializer with the editable `User` columns, or answer 422 for fields that do not exist [done in `apps/core`, 2026-12-12: `UserUpdate` has the six profile columns with their widths and refuses anything else with 422, the email address and its verification are an administrator's (403), the service writes profile columns only and answers 409 for a taken address, M-IAM-16 to M-IAM-27] (001: T032)

**Checkpoint (2026-12-12)**: GAP-05 closed. INV-IAM-09 is enforced; its former strict expected
failure is a regression test next to five more proofs (every profile field stored, a field that is
not a column refused, a value longer than its column refused, the service refusing a field that is
not a profile column, an administrator's address change), and M-IAM-16 (rewritten) and M-IAM-17
to M-IAM-27 guard it and INV-IAM-07 and are killed. 29 of 29 identity mutants killed. GAP-10
(T008) is the one gap of this context still open.

## Dependencies and execution order

- Phase 1 is complete.
- T008 touches every context's owner checks; GAP-01 in
  [003 tasks](../003-conversation/tasks.md) (T008 there, done 2026-12-11) already answers 404
  for a stranger's thread read, so T008 had to keep that answer (it does).
- T009 is independent.

**Checkpoint (2026-12-12, non-disclosure)**: GAP-10 closed, so both gaps of this context are
closed. INV-IAM-08 is enforced: its former strict expected failure
(`test_cross_tenant_access_is_indistinguishable_from_a_missing_id`) is a regression test next to
`test_the_inference_route_tells_nobody_whether_a_run_that_is_not_theirs_exists` and nine proofs in
the conversation, run, agent and knowledge files that compare what a stranger is told with what
a missing id is told, word for word (`answer()` in `invariant_support.py`). M-IAM-28 to M-IAM-43
guard it and are killed, and twelve older mutants whose code moved were rewritten. 45 of 45
identity mutants killed; 19 test functions in `test_iam.py`.
