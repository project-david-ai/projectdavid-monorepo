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
(001: T043). Phase 4 records what a MySQL server showed on 2026-12-22 (GAP-73 to GAP-75). The same
work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under the id given
as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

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
- [X] T009 [P] [US1] Prove the documented lock orders under MySQL once the concurrency harness exists (part of 001: T043). The orders of a Run's writers were run on a MySQL 8.0 server by hand on 2026-12-22 and hold (T015 to T018); a server in CI, which would run them with every change, is what is left [done 2026-12-22: `tests/invariants/test_mysql_meetings.py`, in a job of `_invariants.yml` with a MySQL server; what it found is T019] (001: T146)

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

## Phase 4: The writers of one Run on MySQL (2026-12-22)

The second reading of the coding agent's code (016 phase 7) ended with Agent Mode on a real MySQL
server, which the suite's SQLite cannot stand in for: it has no row locks. Two parties that met on
one Run went wrong in most of the ways in which they can meet.

- [X] T015 HIGH [US5] GAP-73: take the rows of a Run's record in one order. Every event names its Run by a foreign key, so MySQL locks the Run's row for it; the engine's turns, checkpoints and Actions, a client's answer, the sandbox's reports and a research worker's end took the attempt first, against the order of a cancel and a takeover, and MySQL ended the cancel. Each now takes the Run's row first (`recorder.lock_run`, and `lock_run_for_admission`, the owner's row before the Run's, where a session opens), and the cancel of a research tree takes the workers' Runs before their root's, as a worker's own writes do. Catalogue PI-22 [done 2026-12-22: `recorder.py`, `hooks.py`, `session.py`, `execution_ledger_service.py`, `sandbox_auth_router.py`, `native_execution_service.py`; `test_run_record_locks.py`; M-PI22-05 to M-PI22-07, M-PI22-21, M-PI22-24, M-PI22-26] (001: T142)
- [X] T016 HIGH [US5] GAP-74: decide once the Run's row is taken, from what is committed then. The start of a session, a new Action, an answer and the budget of a research tree rested on what their transaction had read before it waited. They ask for READ COMMITTED (`db/isolation.py`) and look again; the engine begins no Action in a Run that has ended (`HarnessEnded`), and stops as it does at its own check of the Run's status [done 2026-12-22: the same files, `actions_service.py`, `errors.py`; M-PI22-01 to M-PI22-04, M-PI22-08 to M-PI22-11, M-PI22-25, M-PI22-27] (001: T142)
- [X] T017 MEDIUM [US5] GAP-75: let the first writes of different Runs pass each other. At READ COMMITTED a locking read that finds no row locks no gap, so the first attempts, supervisors, delegations and model-call claims of different Runs no longer refuse each other. Every transaction that writes to a Run's record begins with the request, the ones that need it today and the ones that do not, and a scan of the code holds the next one to it [done 2026-12-22: `runs_service.py`, `coding_approval.py`, `agent_run_recovery.py`, `inference_usage_persistence.py`, `execution_lifecycle_reconciler.py`, `native_execution_service.py`; M-PI22-12 to M-PI22-20, M-PI22-22, M-PI22-23, M-PI22-28 to M-PI22-32] (007: T018; 001: T142)
- [X] T018 [US5] Run every meeting of two writers of one Run on a MySQL 8.0 server set up as its official image runs it, before and after the change, then all of them at once, then cancels of busy Runs through the application's own routes [done 2026-12-22 by hand; the numbers are in the [gap report](../001-platform-baseline/gap-report.md) under GAP-73 to GAP-75; nothing in the repository runs them, which is T009] (001: T043)

**Checkpoint (2026-12-22)**: GAP-73 to GAP-75 are closed and the context has no open gap. Its 11
invariants are proved by 35 test functions, and its 71 mutants are killed. No table, column, route or
setting changed.

- [X] T019 MEDIUM [US5] GAP-78 (this context's part): the first run of every writer on a MySQL server in CI (T009) found two places that the runs by hand had not met. A tool's answer that was stored while another worker took the Run over could make MySQL end one of the two, because the check of the attempt and the takeover came to its row from two sides; `assert_current` takes the Run's row first. And a research worker that was handed out while its supervisor's Run was taken over was recorded in the attempt that had ended, without an error; `link_research_delegation` reads the attempt again once the Runs' rows are taken [done 2026-12-22: `hooks.py`, `native_execution_service.py`; 5 test functions of 116 cases in `test_mysql_meetings.py` (each of the 36 writers beside the owner's cancel, another worker and itself; two workers that start two Runs; seven first writes of two Runs); M-PI22-33 to M-PI22-37, of which the first three put GAP-73 to GAP-75 back] (001: T146)

**Checkpoint (2026-12-22, a MySQL server in CI)**: T009 is done. The context's 11 invariants are proved
by 41 test functions, its 76 mutants are killed, and it has no open gap.

## Phase 5: Convergence (2026-12-26)

From dev at e0e16e4. The GAP id is a proposal: the task registers it (`tests/invariants/gaps.yaml`, the
gap report) with its test and required mutant. "Probe" means run here against the code on SQLite.

- [x] T020 MEDIUM [US5] GAP-166: the owner's metadata write of a Run takes no turn. `RunService.update_run`
  (`apps/core/src/api/entities_api/services/runs_service.py:837-861`, behind
  `PUT /v1/runs/{run_id}/metadata`) reads `meta_data`, merges and writes the whole object without
  `read_committed` or the Run's row lock, so a key that the engine wrote in between is lost: the probe lost
  `delegated_model`, without which a research delegation stops. Done when: the write takes the Run's row
  as `update_run_fields` does, the scan of `test_run_record_locks.py` includes it, and a test with a write
  in between keeps both per FR-013, PI-22 (contradicts). Verified: probe (interleaved on SQLite; not run
  on MySQL). [done 2026-12-26: `runs_service.py::update_run` takes the Run's row;
  `test_run_record_locks.py`, `test_mysql_run_claim.py`; M-PI22-60, M-PI22-61; GAP-166 closed]

## Phase 6: Evidence goes after a year (2026-12-31)

The record of what an agent did is kept for 365 days and then deleted, unless an investigation or a legal
duty needs it for longer. Every event carried its date, and no program read it (GAP-261).

- [X] T021 MEDIUM [US6] GAP-261: delete the evidence whose period is over, a ledger as a whole. An hourly
  program of the API image takes the ledger of a root Run with that of everything it delegated, then a Run
  whose conversation is gone, a worker's first, then audit records; one that cannot go stops no other
  [done 2026-12-31: `evidence_retention.py`, `purge_expired_evidence.py`, `supervisord.conf`;
  `test_evidence_retention.py`, two test functions of `test_mysql_meetings.py`; INV-LED-09, M-LED-37 to
  M-LED-73] (001: T234)
- [X] T022 [US6] Keep the anchors as long as the evidence: a sink that writes a file a month, set by the
  platform's compose file on a volume of its own, whose files go after the ledgers that they prove; the
  verifier counts an epoch that went after its period as expired [done 2026-12-31:
  `execution_ledger_integrity.py`, `verify_execution_ledger.py`, both compose files,
  `apps/core/docs/execution-ledger-anchors.md`] (001: T234)
- [X] T023 [US6] Give operators a command for holds: place one on a Run with a case and a reason, list the
  open ones, release one [done 2026-12-31: `evidence_holds.py`, `release_retention_hold`] (001: T234)

- [X] T024 MEDIUM [US6] Hold every shipped stack to T022, also one that was installed before: the generator of
  `apps/core` set no place for the anchors, and `pdavid` told a stack that was there already of the new place
  without mounting the volume, so its API would have kept them in its own container. `pdavid` mounts a named
  volume that a release brings, and tells an API of an earlier release nothing of it, whose anchor program
  would stop at a sink that it does not know [done 2026-12-31: `generate_docker_compose.py`,
  `runtime_reconcile.py`; `test_log_retention.py`, `packages/platform/tests/test_runtime_reconcile.py`;
  INV-LED-05 restated, M-LED-75 to M-LED-77] (001: T234)
- [X] T025 MEDIUM [US6] Judge what is gone by when it was last alive, which an anchor says now, and not by when
  its last anchor was published; delete what only the ledger of a Run without an end leads to before the
  ledger; leave such a Run to its conversation; and keep the anchors in the volume because it is there,
  without a setting that an earlier API would stop at [done 2026-12-31: `execution_ledger_integrity.py`,
  `evidence_retention.py`, `research_cleanup.py`, `purge_expired_runs.py`, both compose files;
  `test_evidence_retention.py`, `test_execution_ledger.py`, M-LED-78 to M-LED-87] (001: T240)

**Checkpoint (2026-12-31)**: INV-LED-09 is new, INV-LED-05 and INV-LED-06 are restated and GAP-261 is closed; the
context has no open gap. Its 12 invariants are proved by 68 test functions, and its 127 mutants are killed.
No table changed: the holds had one, which nothing had used.
