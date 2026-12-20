# Tasks: Execution ledger

**Input**: Design documents from `/specs/006-execution-ledger/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The baseline planned the fix for a
legacy repository, because AGENTS.md forbade edits under `apps/` until the cutover. The cutover
is done and the legacy repositories are archived, so GAP-17 (T008) was fixed in this monorepo on
2026-12-12, with its regression tests, required mutants and a closed entry in
`tests/invariants/invariants.yaml`; T009 stays open until the MySQL concurrency harness exists
(001: T043). The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-LED-01 to INV-LED-08, PI-05 and PI-07 under context `ledger` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove epoch numbering, write-once outcomes, actor slots and snapshots (INV-LED-01 to INV-LED-04) in `tests/invariants/test_execution_ledger.py`
- [X] T003 [P] [US2] Prove the per-epoch hash chain and evidence hygiene (INV-LED-05, INV-LED-06) in `tests/invariants/test_execution_ledger.py`
- [X] T004 [P] [US3] Prove delegation and lineage privacy (INV-LED-01, INV-LED-07, PI-07) in `tests/invariants/test_execution_ledger.py`
- [X] T005 [P] [US4] Prove the erasure fence and conservative reconciliation (INV-LED-08, PI-05) in `tests/invariants/test_execution_ledger.py`
- [X] T006 Required mutants M-LED-01 to M-LED-13, M-PI05-01, M-PI05-02 and M-PI07-01 in `tests/invariants/mutation/kill_list.yaml`
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 13 test functions, 16 of 16 mutants killed; GAP-17
documented.

## Phase 2: Convergence (remediation of registered gaps)

- [X] T008 [US2] GAP-17 (medium): anchor the latest digest of each epoch outside the database and ship a chain verifier; then encode the verifier in a test that proves INV-LED-05 against the anchor, and drop GAP-17's `doc_only` entry [done in `apps/core`, 2026-12-12: `execution_ledger_integrity.py`, the anchor daemon (a supervisord program) and the verify command, ten proofs and M-LED-14 to M-LED-36] (001: T041)
- [ ] T009 [P] [US1] Prove the documented lock orders under MySQL once the concurrency harness exists (part of 001: T043)

**Checkpoint (2026-12-12)**: GAP-17 is closed with its regression tests (INV-LED-05 now also
covers the anchors and the verifier): 23 test functions prove the context and 39 of 39 mutants
are killed (the 23 new ones, M-LED-14 to M-LED-36, guard the pinned digest text, the verifier,
the anchoring window, the sinks, the daemon's settings and the verify command). T009 stays open.

## Dependencies and execution order

- Phase 1 and T008 are complete.
- T009 depends on the MySQL concurrency harness of 001 T043.

## Phase 3: The coding agent's events (spec 016)

- [X] T010 Record the coding agent's use of the ledger: its event types (`coding_call_finished`, `coding_session_opened`, `coding_session_closed` and, since phase 2c, `coding_push_finished`) and the detail keys that the allow-list gained for a call, a session, its network and its git, which hold facts, commit ids and sizes and never a name, a command, a path, content or a token (016: INV-COD-10, INV-COD-17, INV-COD-24; T069) [done 2026-12-19]
- [X] T011 Record the condensation events of a coding Run (`context_masked`, `context_truncated`, `context_summarised`) and the five detail keys that the allow-list gained for them (`boundary_message_id`, `summary_message_id`, `tokens_before`, `tokens_after`, `usage_attempt_id`), which hold message ids, token counts and an attempt id and never a text; a summary's digest is the event's evidence digest (016: INV-COD-12, INV-COD-13; T040) [done 2026-12-19]
- [X] T012 Record the owner's decision on an approve-mode coding call (`coding_call_decided`), written with the call's Action in the decision's transaction, whose details (`tool_name`, `outcome`, `operation`) are keys the allow-list already holds and never the call's content (016: INV-COD-27; T045) [done 2026-12-20]
- [X] T013 Record the owner's messages that a coding Run took in at a turn boundary (`coding_steering_taken`), written with the messages in one transaction by the attempt that holds the Run, whose details are the turn and the key that the allow-list gained, `steering_messages` (how many), and never their text (016: PI-20; T079) [done 2026-12-20]
- [X] T014 Record the end of a coding Run's explore call (`coding_explore_finished`), written with the call's Action when the engine ends it, whose details are the turn, the outcome (`ok`, `refused` or `failed`), the duration and the keys that the allow-list gained, `explorers` and `explorers_completed`, and never a task or a report (016: INV-COD-28; T081) [done 2026-12-20]
