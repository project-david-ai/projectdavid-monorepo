# Tasks: Agent harness (Agent Mode execution)

**Input**: Design documents from `/specs/014-agent-harness/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: this context is new: it was not part of the baseline. Phase 1 records what this
change delivered (done). Phase 2 (Convergence) holds one task per gap of this context; all four
are closed. The gaps were registered and closed in the same change: the investigation that the
request asked for found that the loop had no durable record of its steps, no owner for a Run that
was executing, no explicit end for a Run that its engine could not finish and a turn budget that
every call started again, and the request asked for all of it to be built, so none was left open.
The same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under
the id given as "001: Tnnn". The follow-ups at the end are decisions and operations that belong to
the maintainer, listed in [research.md](research.md) as M1 to M10; none of them blocks the context.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Delivered with this change (done)

- [X] T001 Catalogue the context `harness` with INV-HRN-01 to INV-HRN-10 and PI-15 in `tests/invariants/invariants.yaml` (aggregates AgentSession, ExecutionLease, AgentCheckpoint)
- [X] T002 [US2] The investigation that the request asked for: twelve capabilities classified from the source with a command that reproduces each, the acceptance criteria mapped to tests, eleven decisions and ten items for the maintainer, in [research.md](research.md)
- [X] T003 [US1] Activation in `apps/core/src/api/entities_api/harness/activation.py`: the Run's snapshot of `Assistant.agent_mode` is the only input, ordinary chat gets no session, attempt, actor, event or turn number (INV-HRN-01, INV-HRN-02)
- [X] T004 [US3] The record: the vocabulary and the recorder (`vocabulary.py`, `recorder.py`), hooks at the write points of `RunService`, `ActionService` and `NativeExecutionService` (`hooks.py`), `Action.turn_index` written for Agent Mode Runs, two allow-listed detail keys in the ledger service (INV-HRN-03)
- [X] T005 [US3] The checkpoint: one event per turn boundary with an identifier and a SHA-256 over the identities of the thread's rows since the previous checkpoint and the turn's Actions, recomputable (`recorder.record_checkpoint`, `verify_checkpoint`), a known-answer test that pins the canonical form (INV-HRN-04)
- [X] T006 [US4] The explicit end: the engine and the Run service end an Agent Mode Run in a status of the existing lifecycle with a fixed text and a reason code, close its open Actions, end its attempt and retire its actor in the transaction of the transition, whichever process ends it; the cancel is honoured from any process (INV-HRN-05, INV-HRN-06, PI-15)
- [X] T007 [US5] The lease and the fence in `session.py`, `lease.py` and `hooks.assert_current`: one attempt is one epoch and its number is the generation, a heartbeat renews it, a second call is refused while it is held, a stalled one is taken over, every engine write carries its attempt and is refused under the attempt's lock once a newer one exists, an engine that cannot open its session does not execute the Run (INV-HRN-08)
- [X] T008 [US5] Recovery that never replays: the Actions that a lost worker left open are closed as failed with an unknown outcome, the model is told once, the ledger records `agent_action_unresolved`, and an Action that waits for its client is left alone (INV-HRN-09)
- [X] T009 [US5] The recovery program `apps/core/src/api/entities_api/daemons/agent_run_recovery.py`: a dry run by default, `--apply` fails the Runs whose lease stayed stalled (reason code `worker_lost`), rereads the lease under the Run's lock, never touches a held, released or recent Run (INV-HRN-08, INV-HRN-05)
- [X] T010 [US6] The progress read model and `GET /v1/runs/{run_id}/harness` (owner-scoped, no content) in `progress.py` and `routers/runs_router.py` (INV-HRN-07, INV-HRN-10)
- [X] T011 [P] [US1] The proofs in `tests/invariants/test_agent_harness.py`: 55 test functions, 72 cases, none an expected failure; they run the real `OrchestratorCore.process_conversation` over the suite's database with a scripted provider and scripted tools. Four existing unit-test files copy the engine's loop with a stand-in for `self` (`test_research_turn_patch.py`, `test_research_completion_patch.py`, `test_research_worker_budget_path.py`, `test_run_reactivation_quarantine.py`); the engine now reads `assistant_config` once per call, so each stand-in gained `assistant_config = {}` (an Assistant that is not in Agent Mode) and the two that run the loop's source gained the two harness errors the loop's handlers name. No expectation of those tests changed. `apps/core/tests/` then gives 2179 passed and 103 skipped on the base and with this change, in an environment built from the pinned requirements as CI builds it
- [X] T012 Required mutants M-HRN01-01 to M-HRN10-07 and M-PI15-01 to M-PI15-06 (103) in `tests/invariants/mutation/kill_list.yaml`, the fixed texts in `utilities/safe_errors.py`, constitution v1.3.0 (principle X), this specification and its generated [contracts/invariants.md](contracts/invariants.md) (`python tests/invariants/render_contracts.py`)

**Checkpoint**: 11 invariants proved by 55 test functions (72 cases), 4 gaps registered and
closed, 103 of 103 mutants killed, registry green.

## Phase 2: Convergence (remediation of registered gaps)

### Closed

- [X] T013 [US3] GAP-27 (high): record every step of an Agent Mode Run, in order, in the transaction that makes it, and commit to each turn boundary with a checkpoint that can be recomputed [done in `apps/core`, 2026-12-15: a session opens an attempt and a non-ephemeral actor, `hooks.action_created` and `action_status_changed` write the Action's events in the Action's transaction, the engine writes the turn and the boundary, `recorder.record_checkpoint`; M-HRN03-01 to M-HRN03-10, M-HRN04-01 to M-HRN04-12] (INV-HRN-03, INV-HRN-04) (001: T060)
- [X] T014 [US5] GAP-28 (high): give a Run that is executing an owner, notice a lost one and fence it out [done in `apps/core`, 2026-12-15: `open_session`, the heartbeat on the attempt, the takeover, `hooks.assert_current` under the attempt's lock in the three services, no replay of the Actions that were open, the recovery program; M-HRN08-01 to M-HRN08-28, M-HRN09-01 to M-HRN09-11] (INV-HRN-08, INV-HRN-09) (001: T061)
- [X] T015 [US4] GAP-29 (medium): end the Actions and the attempt of a Run that failed or was cancelled, in the transaction that ends the Run [done in `apps/core`, 2026-12-15: `hooks.run_transitioned` is called by `RunService._transition_with_artifact_recovery`, the one place every status change passes; M-HRN05-01 to M-HRN05-04, M-HRN05-07 to M-HRN05-11, M-HRN06-01 to M-HRN06-05, M-PI15-01 to M-PI15-06] (INV-HRN-05, INV-HRN-06, PI-15) (001: T062)
- [X] T016 [US4] GAP-30 (medium): count the turns of a Run, not of a call [done in `apps/core`, 2026-12-15: the session reads the Run's durable `current_turn` and the engine starts its counter from it, because the Run read model that the engine reads has no such field (the first counter of every call was 0); the engine's `max_turns` is now the Run's budget; M-HRN05-05, M-HRN05-06] (INV-HRN-05) (001: T063)

### Follow-ups that are not registered gaps

Each is a decision or an operation for the maintainer; the number is the item in
[research.md](research.md) section 6.

- [X] T017 (M1) Decide whether `Assistant.max_turns` becomes a limit for every Run. Today the engine's default of 200 is the only budget outside research workers, and the harness counts against it. Making the field a limit changes ordinary chat, so it is not done here. For a Run that declares the coding tool it is settled: a value above one is its budget (016: T112, 2026-12-23) [decided 2026-12-26: no. The field stays advisory for every Run but a coding one (research M1); making it a limit would end Runs of Assistants that work today]
- [X] T018 (M4) Publish `current_turn` on the Run read model in `projectdavid-common`, so that ordinary chat counts its turns across calls too. The harness reads the column itself and does not wait for it; the change releases a package [2026-12-26: still needed; the common package's Run schema has no `current_turn`] [done 2026-12-27: `current_turn` is on `Run` and `RunReadDetailed` (INV-RUN-20); it reaches clients of an installation with the next `projectdavid-common` release, which Core then installs]
- [X] T019 (M2) Decide whether the route `deepseek-ai/deepseek-flash` (`stream_flash`, tools disabled, outside the loop) should enter the loop. Until then Agent Mode does not apply to it [done 2026-12-26: it does not, because it is no longer served at all: every request failed (005 T066, GAP-160), so admission and the completions route refuse `deepseek-ai/` models; no Run executes outside the engine's loop. To serve it again, write it as a worker of the engine]
- [X] T020 (M8) Schedule `python /app/src/api/entities_api/daemons/agent_run_recovery.py --apply` where the operator schedules the other daemons (cron, a Kubernetes CronJob or a supervisord program); it is not started by anything today, and a Run that its owner continues is taken over without it [done 2026-12-26: a supervisord program of the API's container, `--apply --serve`, a pass every `AGENT_RUN_RECOVERY_INTERVAL_SECONDS` (300; 0 makes none); INV-HRN-05; M-HRN05-14, -15]
- [X] T021 (M5) An SDK method for `GET /v1/runs/{run_id}/harness`; an SDK change releases a package [done 2026-12-26: `client.runs.get_progress(run_id)`; it reaches users with the next SDK release]
- [X] T022 (M3, M9) Decide the retention of Agent Mode Runs and of the Actions that a completed Run keeps: the purge daemon skips Runs that have ledger events (their structured events are kept 365 days), so an Assistant that already has Agent Mode on now keeps its Runs; and a `completed` Run keeps an Action that still waits for its client [decided 2026-12-26: no change (research M3, M9). Runs with ledger events are kept with their events, 365 days; a completed Run keeps the Action that waits for its client, so that the client can still answer it]
- [X] T023 (M10) Correct the stale rule in the root `AGENTS.md` ("Do not edit anything under `packages/` or `apps/`", the cutover is done and every pull request of this series edits `apps/core`) and the pointers of `apps/core/AGENTS.md` to governance documents in a private repository that this work could not read. Done on 2026-12-16 in the execution-authority change, on the maintainer's decision: the root file, the constitution's workflow section and the four package instruction files now say how the repository works ([015 research.md](../015-execution-authority/research.md), D25 and M10)
- [X] T024 (M6, M7) Run the lease and the fence against MySQL, the engine that Core uses (a concurrency harness; the suite's SQLite has no row locks, so it proves the refusal and the order of the writes but not the locking), and, where a tool has an external effect, agree an idempotency key with it before recovery may repeat a call. The first half is done: by hand on 2026-12-22, which found GAP-73 and GAP-74 (T031), and since then in CI with every change (001: T043), whose first run found GAP-78 (006: T019). The idempotency key is left [done 2026-12-27: the concurrency runs are in CI (001: T043) and no recovery repeats a call (INV-HRN-09), so no idempotency key is needed; a change that lets recovery repeat one agrees the key with the tool first]

**Checkpoint (2026-12-15)**: all eleven invariants are enforced; GAP-27 to GAP-30 are closed and
none is open. Nothing in this context needs a table, a column, a status, a process or a
dependency. The follow-ups T017 to T024 are the maintainer's: three decisions about ordinary chat
(T017 to T019), one scheduling choice (T020), two releases of other packages (T018, T021), one
retention question (T022), one repository clean-up (T023) and the one proof that this suite
cannot give (T024).

## Phase 4: What the coding agent's phase 3 added (spec 016)

- [X] T025 Record two additions of 016's phase 3 to the harness: the actor of an attempt is bound to the Run's accounting when the attempt opens, before any model call (`bind_accounting_harness`), so the usage ledger accounts an Agent Mode Run's calls under it (GAP-54 of 007, INV-INF-02; 007: T012); and `HarnessSession.record_context` writes the condensation's events, with a summary's message in the same transaction, under the attempt's fence, while `context_exhausted` joins the reason codes (016: INV-COD-12, INV-COD-13; T040) [done 2026-12-19; the harness's own invariants are unchanged]

## Phase 5: What the coding agent's steering added (spec 016, T079)

- [X] T026 Record that `HarnessSession.take_in` writes the owner's messages that a turn boundary of a coding Run took in, as `user` messages of its thread, with a `coding_steering_taken` event in one transaction under the attempt's fence, so a superseded attempt writes none; the waiting messages are the coding tool's own queue, so the harness adds none (016: PI-20; T079) [done 2026-12-20; the harness's own invariants are unchanged]

## Phase 6: What the coding agent's Runs that keep running changed (spec 016, T080)

- [X] T027 Record that INV-HRN-06 is restated for 016's coding Runs that keep running when their stream closes: a client that goes away no longer cancels a coding Run that its owner streamed with `keep_running`, whose attempt runs in a task of the API's process until the Run ends, its owner cancels it (honoured at the engine's next check from any process) or the process stops; every other Run is cancelled when its client goes away, as before, and the harness package is unchanged (016: PI-21; T080) [done 2026-12-20; the harness's own invariants are unchanged but for INV-HRN-06's wording, proved by PI-21's tests and their mutants]

## Phase 7: What the coding agent's explorer sub-runs added (spec 016, T081)

- [X] T028 Record that an explorer of a coding Run is an Agent Mode Run with an attempt and a lease of its own, since a delegation's child has none (016 E60), and that the harness's Action hook writes `coding_explore_finished` when the engine ends a declaring Run's explore call, in the same transaction, with counts and the outcome and never a task or a report (016: INV-COD-28; T081) [done 2026-12-20; the harness's own invariants are unchanged]

## Phase 8: What a second reading of the coding agent's code found (spec 016, T096)

- [X] T029 HIGH [US1] GAP-65: open the attempt of an Agent Mode Run that is asked for at the completions route. The engine reads from its Assistant's settings whether to open one, and did so before it had taken its Assistant from the call; the arbiter that builds the worker of every such Run gives it none, so no Run that a deployment executed was ever in the harness: it had no attempt, lease, checkpoint or record of its actions, and ran as ordinary chat. The harness's own proofs built the worker with its Assistant and never saw it. `process_conversation` now takes the Assistant from the call before it reads any setting. INV-HRN-01 is restated. From the first Core release that holds this, what this spec describes applies to every Agent Mode Run of a deployment for the first time, its turn budget over all its calls (INV-HRN-05) and the record that keeps it from the purge (T022) included [done 2026-12-21: `orchestrator_core.py`; `test_agent_harness.py::test_the_worker_core_builds_for_each_provider_runs_an_agent_mode_run_in_the_harness` (10 cases), `test_coding_agent.py::test_a_coding_run_asked_for_at_the_route_reaches_its_model_and_its_sandbox` and `test_coding_condensation.py::test_an_agent_mode_run_asked_for_at_the_route_is_accounted_on_every_managed_family` (4 cases, with the managed transport, the usage ledger and the billing service's protocol); M-HRN01-07] (016: T096; 001: T140)
- [X] T030 MEDIUM [US5] GAP-71: fence the messages that the engine writes into the thread. The writes to the Run and to its Actions carry their attempt and are refused once a newer one exists (T007), but a tool's answer, the model's reply, a refused call's text and an error's did not, so a worker that was only slow and was taken over still wrote them beside the new attempt's: a second answer to a call that recovery had closed, which providers refuse. `MessageService.submit_tool_output_internal` and `save_assistant_message_chunk` take the engine's attempt and check it in the message's own transaction, after its Run's lock where they take one, and the refusal reaches the engine, which stops with its fixed text. A message that an owner or a client writes names no attempt and is never refused. INV-HRN-08 is restated [done 2026-12-21: `message_service.py`, `native_execution_service.py`, `consumer_tool_handlers_mixin.py`; `test_agent_harness.py::test_a_worker_that_was_taken_over_can_no_longer_write_the_thread`; M-HRN08-29 to M-HRN08-34] (001: T140)

**Checkpoint (2026-12-21, the second reading)**: the harness runs for the Runs that a deployment is
asked for, and nothing of an attempt that was taken over reaches the Run, its Actions or its thread;
GAP-65 and GAP-71 are closed and the context has no open gap. Its 11 invariants are proved by 61 test
functions, and its 110 mutants are killed.

## Phase 9: What a MySQL server showed (2026-12-22)

- [X] T031 HIGH [US3] [US5] GAP-73 and GAP-74: make true what T007 and T010 said about the locks. The engine's turns, checkpoints and new Actions took the attempt before the Run, whose row the foreign key of their event locks, so MySQL ended the owner's cancel that met one; and the start of a session, a new Action and a client's answer rested on what their transaction had read before it waited, so that two workers could execute one Run, a Run that had just been cancelled got an attempt that nothing ended, and one answer was recorded twice. Every hook and every write of the session now takes the Run's row first (`recorder.lock_run`), asks for what is committed before that (`db/isolation.py`) and decides afterwards; `HarnessEnded` tells the engine that its Run ended while a new Action waited, and the engine stops as it does at its own check. The rule is PI-22, owned by the ledger, where the work is recorded (006: T015 to T018) [done 2026-12-22: `recorder.py`, `hooks.py`, `session.py`, `errors.py`; `test_run_record_locks.py`; M-PI22-01 to M-PI22-08, M-PI22-10, M-PI22-11] (001: T142)

**Checkpoint (2026-12-22, a MySQL server)**: GAP-73 and GAP-74 are closed and the context has no open
gap. Its 11 invariants are proved by 70 test functions (the last one came with GAP-76, 005 T056), and
its 110 mutants are killed; the mutants of PI-22 are counted in the ledger. What this spec says of
two workers on one Run and of a cancel from another process holds on MySQL too.

**Checkpoint (2026-12-22, a MySQL server in CI)**: the first half of T024 runs with every change. The 11
invariants are proved by 73 test functions (3 of them on MySQL, where each of the 36 writers of a Run
meets the owner's cancel and another worker), the 110 mutants are killed, and no gap is open.

## Phase 10: What the end of a coding Run's reply added (spec 016, T116)

- [X] T032 LOW: record that `reply_cut_off` joins the reason codes: a coding Run whose model reached its limit of output tokens four times in a row, without a whole reply or a tool call, fails with that code and the fixed text `REPLY_CUT_OFF`, which names what its owner can change. INV-HRN-05 names the code [done 2026-12-23: `harness/vocabulary.py`, `harness/recorder.py`; no event type, detail key or status is added, and no other Run gets the code] (016: T116; 001: T154)
- [X] T033 MEDIUM Stop renewing the lease of a Run whose client went away (GAP-121; INV-HRN-08 restated): the request of such a client is cancelled again at every wait, so the engine's last steps, the closing of the session among them, were cut short, and the heartbeat went on until the process ended. These steps are shielded from the cancel of the request [done 2026-12-23: `orchestration/engine/orchestrator_core.py`; the test and the mutants are the coding agent's, M-HRN08-35 among them] (016: T147; 001: T164)
- [X] T034 LOW Record that `reply_broken` joins the reason codes, and that a coding Run gets it or `reply_cut_off` at the second reply in a row that is of no use, no longer at the fourth. INV-HRN-05 names the code, and `unverified` with it [done 2026-12-23: `harness/vocabulary.py`, `harness/recorder.py`; no event type, detail key or status is added, and no other Run gets the code] (016: T149; 001: T170)
- [X] T035 LOW Record that `reply_withheld`, `model_away` and `billing_away` join the reason codes: a coding Run that has no try left says what its last call met, also at the last step of its budget, where it was `max_turns` before. An agent Run whose last turn is empty ends with `empty_reply` there too. INV-HRN-05 names the codes [done 2026-12-23: `harness/vocabulary.py`, `harness/recorder.py`; no event type, detail key or status is added] (016: T164; 001: T185)

## Dependencies and execution order

- Phase 1 is complete. T001 comes first: the catalogue names the invariants that every other task
  refers to; T003 before T004 to T010 (nothing runs without activation); T004 before T005 (a
  checkpoint is an event of the record); T007 before T008 and T009 (recovery needs the lease).
- Phase 2 is complete, and its tasks are the same work as Phase 1 seen from the gap: each gap was
  registered, then closed with its resolution, its regression tests and its required mutants in
  the same change.
- T017 to T024 are independent of each other. T018 and T021 release other packages (`projectdavid-common`,
  the SDK) and follow their release flow; T020 needs infrastructure that this repository does not
  hold. T024 was closed on 2026-12-27: its MySQL runs are in CI, and nothing repeats a tool call.

## Phase 11: Convergence (2026-12-26)

The code of `dev` at e0e16e4 read against the spec, the plan and constitution 8.0.0. Paths are under
`apps/core/src/api/entities_api/`. "Probe" means that the behaviour was run; "read" means that the
whole path was read and not run.

- [X] T036 MEDIUM [US5] Answer every call of a lost worker. `harness/session.py:302-337` answers only through Actions that `_open_actions` (`:409-433`) finds still open, so three kinds of call stay without a tool message: one of the same reply for which no Action was made yet (the worker was lost while an earlier call ran), one whose Action was terminal before its message was stored (file search and the native failure path write the status first), and one for which an earlier takeover stopped between `update_action_status` and `submit_tool_output` (three probes). `_has_tool_message` (`:339-354`) also takes an earlier answer of the thread that carries the same provider call id for this one (read). Providers refuse the history, and an ordinary Run's context does not repair it (GAP-53). At a takeover, answer every call of the Run's assistant messages that no later tool message answers, leaving the calls that wait for their client, and safely when the takeover runs twice. Done when each of the four cases ends with exactly one answer per call, with tests and required mutants (FR-009; INV-HRN-09; constitution X) [done 2026-12-26: a takeover answers every unanswered call of the Run's replies, after the last reply that used the id (GAP-208; INV-HRN-09; M-HRN09-04, -05, -12 to -15)]
- [X] T037 MEDIUM [US5] Find lost workers behind waiting Runs. `daemons/agent_run_recovery.py:82-93` cuts the running attempts to `limit` (500), oldest heartbeat first, before it keeps the stalled ones; released attempts, which wait for their clients with no time limit, are the oldest and fill the window (probe: three released Runs and `limit=3` hid a stalled one). Filter before the limit, or page until `limit` stalled Runs are found. Done when a stalled Run behind more than `limit` released ones is listed and closed, with a test (US5 scenario 5; INV-HRN-05) [done 2026-12-26: the query leaves out what is handed back or recently renewed and the limit counts stalled Runs only (GAP-209; INV-HRN-05; M-HRN05-12, -13)]

**Checkpoint (2026-12-26)**: the eleven invariants hold as their tests state them and no registered
gap is open (77 test functions, 185 cases, 73 of them on MySQL; 111 required mutants, whose kill run
was not repeated). T036 and T037 were faults that no test covered; they are closed (GAP-208, GAP-209).
