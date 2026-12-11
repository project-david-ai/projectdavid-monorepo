# Tasks: Conversation

**Input**: Design documents from `/specs/003-conversation/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. AGENTS.md forbids edits under `apps/`
until the cutover, so each fix was planned for the legacy repository in brackets, to reach this
monorepo through the catch-up import; its gap test then passes unexpectedly and the task ends by
flipping the catalogue entry. Since Core fixes and releases now happen in this repository, the
maintainer had the critical fix (T008) made in `apps/core` here instead. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-CNV-01 to INV-CNV-09 under context `conversation` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove thread read and listing (INV-CNV-02, INV-CNV-03), with GAP-01 and GAP-02 as strict expected failures, in `tests/invariants/test_conversation.py`
- [X] T003 [P] [US2] Prove ownership, owner-only change and delete, persisted updates and the reported owner (INV-CNV-01), with GAP-11 and GAP-12 as strict expected failures, in `tests/invariants/test_conversation.py`
- [X] T004 [P] [US3] Prove message access, attachments, reserved metadata, attribution and order (INV-CNV-04 to INV-CNV-08), with GAP-03 as a strict expected failure, in `tests/invariants/test_conversation.py`
- [X] T005 [P] [US4] Prove the one owner-only scratchpad per thread (INV-CNV-09) in `tests/invariants/test_conversation.py`
- [X] T006 Required mutants M-CNV-01 to M-CNV-11 in `tests/invariants/mutation/kill_list.yaml` (INV-CNV-02 exempt: no read check exists to mutate)
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 9 invariants proved by 14 test functions, 5 gaps encoded, 11 of 11 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

Order: critical, then high, then the rest. Each task ends by setting the invariant's status
and the gap entry in `tests/invariants/invariants.yaml`, adding a required mutant for the new
guard in `mutation/kill_list.yaml`, and re-rendering the contracts.

- [X] T008 [US1] GAP-01 (critical): authorise `GET /v1/threads/{id}` in `ThreadService.get_thread` (owner or participant, else 404); then drop INV-CNV-02's `mutation_exempt` and add a mutant for the new check [done in `apps/core`, 2026-12-11: `_assert_reader`, M-CNV-12 to M-CNV-14] (001: T025)
- [ ] T009 [P] [US1] GAP-02 (high): derive the user from the API key in `list_user_threads` and `list_user_thread_records` instead of the path [legacy: projectdavid-core] (001: T027)
- [ ] T010 [P] [US3] GAP-03 (high): set `sender_id` from the principal for user messages in `MessageService.create_message`, then re-check that erasure's deletion by `sender_id` reaches exactly the erased user's messages [legacy: projectdavid-core] (001: T028)
- [ ] T011 [P] [US2] GAP-11 (medium): assign a new metadata dict (or flag it modified) in `ThreadService.update_thread` [legacy: projectdavid-core] (001: T033)
- [ ] T012 [P] [US2] GAP-12 (low): populate `owner_id` in `_create_thread_read_detailed` [legacy: projectdavid-core] (001: T034)
- [ ] T013 [P] Side finding: make `ThreadService.create_thread` accept `participant_ids=None` [legacy: projectdavid-core] (part of 001: T044)

**Checkpoint (2026-12-11)**: GAP-01 closed. INV-CNV-02 is enforced; its former strict
expected failure is a regression test (also for threads created before `owner_id`), and
M-CNV-12 to M-CNV-14 reopen it and are killed. 14 of 14 conversation mutants killed.

## Dependencies and execution order

- Phase 1 is complete.
- T008 to T013 are independent. T008 must answer 404, not 403, so that it does not widen GAP-10
  (foreign ids answer 403 today; the platform-wide task is in
  [002 tasks](../002-identity-access/tasks.md)).
- T010 should land before any erasure change, because erasure relies on `sender_id`.

## Phase 3: Convergence

- [X] T014 Update the Performance Goals in `plan.md` to the 14 required conversation mutants per plan: performance goals (partial)
- [X] T015 Update the kill-list line of the source tree in `plan.md` to M-CNV-01 to M-CNV-14 per plan: project structure (partial)
- [X] T016 Record the Core unit tests added with T008 (`apps/core/tests/unit/test_thread_read_authorisation.py`) in the source tree of `plan.md`, with the reason they exist, per plan: project structure (unrequested)

## Phase 4: Convergence

- [X] T017 Put the baseline sentence of the Summary in `plan.md` in the past tense (it says four invariants are only partly kept; three are since GAP-01 closed) per plan: summary (contradicts)
