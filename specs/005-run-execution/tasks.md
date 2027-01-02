# Tasks: Run execution

**Input**: Design documents from `/specs/005-run-execution/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The fix landed in this monorepo (the
cutover is done and the legacy repositories are archived), with a regression test in
`tests/invariants/test_runs.py` and unit tests in Core, required mutants in
`mutation/kill_list.yaml` and a closed entry for its gap in `tests/invariants/invariants.yaml`.
Phase 3 holds what the first convergence pass after that fix found: proofs that let faults
live, a Constitution V finding registered under GAP-18 and text that no longer matched the code.
The same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under
the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US8)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-RUN-01 to INV-RUN-07, PI-01 and PI-12 under context `runs` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove one active run per thread, admission authority, server-assigned identity, model resolution and the quarantine fence (INV-RUN-01 to INV-RUN-03, PI-01) in `tests/invariants/test_runs.py`
- [X] T003 [P] [US2] Prove status and timestamps together and irreversible cancellation (INV-RUN-04, INV-RUN-05), with GAP-13 as a strict expected failure, in `tests/invariants/test_runs.py`
- [X] T004 [P] [US3] Prove owner-only access, lifecycle-only patches, read-only usage and admin-only status writes (INV-RUN-06, INV-RUN-07) in `tests/invariants/test_runs.py`
- [X] T005 [P] [US4] Prove the evidence-preserving purge (PI-12) in `tests/invariants/test_runs.py`
- [X] T006 Required mutants M-RUN-01 to M-RUN-14, M-PI01-01 and M-PI12-01 to M-PI12-03 in `tests/invariants/mutation/kill_list.yaml`
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 9 invariants proved by 14 test functions, 1 gap encoded, 18 of 18 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

The task ends by setting the invariant's status and the gap entry in
`tests/invariants/invariants.yaml`, adding a required mutant for the new guard in
`mutation/kill_list.yaml`, and re-rendering the contracts.

- [X] T008 [US2] GAP-13 (medium): drop `completed_at` and `failed_at` from `MUTABLE_RUN_FIELDS` in `runs_service.py` so that only status transitions write terminal timestamps [done in `apps/core`, 2026-12-12: both left `MUTABLE_RUN_FIELDS` and a patch that still carries one answers 422 as one that carries `usage` does, M-RUN-15 to M-RUN-17] (001: T035)
- [X] T009 [P] [US1] Prove the admission race under MySQL (two admissions on one thread, erasure during admission) once the concurrency harness exists (part of 001: T043) [done 2026-12-22: `test_two_that_start_work_on_a_thread_meet` (an admission and a resume, each beside itself and the other) and the cases of `test_a_deletion_begins_while_its_owner_works` in which a run is asked for or goes back to work, in `tests/invariants/test_mysql_meetings.py`, with the required mutant M-RUN-45; nothing had to change] (001: T146)

**Checkpoint (2026-12-12)**: GAP-13 closed. INV-RUN-04 is enforced; its former strict expected
failure is a regression test (for each of the two clocks), and M-RUN-15 to M-RUN-17 reopen it and
are killed. 21 of 21 run mutants killed. T009 (the MySQL admission race) waits for the
concurrency harness of 001 T043 and is not buildable offline.

## Dependencies and execution order

- Phase 1 is complete.
- T008 is independent and done. T009 depends on the MySQL concurrency harness of 001 T043.
- Phase 3 came from the first convergence pass after T008. T012 to T015 are independent proofs
  with their mutants, T016 to T018 record them in the documents, T010 registers the finding that
  T011 fixes. T011 landed with GAP-18 (001: T046).
- Phase 4 came from the second convergence pass. T019 to T022 are independent proofs with their
  mutants, T023 is a hardening of one proof, T024 and T025 correct and complete the documents and
  T026 brings the counts in line.
- Phases 5 and 6 came from the third and fourth passes: T027 to T029 correct wording, T030 is the
  resume rule with its proofs and T031 corrects what a requirement said about cancellation.
- Phase 7 came from the fifth pass, after GAP-18 (T011) was closed. T032 to T034 are independent
  proofs of the engine's failure paths with their mutants (INV-ARC-03's), T035 corrects the texts
  and T036 brings the counts in line.
- Phase 8 came from a fix, not from a pass: a run that completed with `<think></think>` as the
  agent's message showed that no invariant said when a model turn finishes a run. T037 is the fix
  (GAP-19, 001: T050), T038 and T039 are its proofs and mutants (PI-13) and T040 brings the counts
  in line.
- Phase 9 came from another feature: checking the local source of the OpenAI-compatible route
  ([016](../016-coding-agent/tasks.md)) showed that the prompts Core writes as text itself lost the
  tool exchanges of a run. T041 and T042 are the fixes (GAP-46, GAP-47; 001: T086), T043 their
  proofs and mutants (PI-17) and T044 brings the counts in line.
- The GAP-10 fix ([002 tasks](../002-identity-access/tasks.md), T008, done 2026-12-12) moved
  this context's 403 assertions for strangers in `test_runs.py` to 404.

## Phase 3: Convergence

- [X] T010 CRITICAL (Constitution V): register the run engine's raw exception text under GAP-18 and INV-ARC-03 (the catalogue entry, the gap report and 001: T046) and correct row V of this plan's Constitution Check, which says "no finding in this context": `OrchestratorCore` stores `str(exception)` in `Run.last_error` (two sites in `orchestration/engine/orchestrator_core.py`), a field every reader of the run sees, and the engine and its workers stream the same text in their error frames, per Constitution V and INV-ARC-03 (contradicts) [done 2026-12-12: GAP-18's entry lists the run engine, its workers and the tool handler, INV-ARC-03 lists `orchestrator_core.py`, the gap report and 001: T046 say what exactly, and row V of the plan reads Partial]
- [X] T011 CRITICAL (Constitution V): replace the exception text in those sites with fixed messages together with GAP-18 (001: T046), so that `last_error` fits its 256-character column and the transition to `failed` no longer depends on writing it (on MySQL an exception text of more than 256 characters fails the write that precedes the transition and the run stays `in_progress`), with regression tests and required mutants; the error frames wait for the product decision on provider errors that GAP-18 asks for, per Constitution V and INV-RUN-04 (contradicts) [done 2026-12-12 with GAP-18: `last_error` holds `RUN_FAILED`, or the words of a `SafeError` cut to the 256 characters of the column, and the error frames of its nine workers say `STREAM_FAILED`, as do the engine's unless the failure was raised for the caller, whose words they carry (after `Stream failure: ` at the handler of the provider's stream), which is the recommended answer to the product decision on the provider's own text (listed in the pull request for the maintainer to overrule); the exception goes to the server log with its traceback and the run id; `fail_run` in `utilities/safe_errors.py` writes the reason and then moves the run to `failed` in two independent steps, so a reason that cannot be stored no longer leaves the run `in_progress`; proofs in `test_error_text.py` (INV-ARC-03), mutants M-ARC03-11 to M-ARC03-16]
- [X] T012 HIGH: prove every status change of `RunService._apply_status_transition` in `tests/invariants/test_runs.py` with `test_a_status_change_leaves_exactly_the_terminal_time_of_its_status` (a run in each of `queued`, `in_progress`, `completed`, `failed`, `cancelled` and `expired`, seeded with its terminal time, `last_error` and `incomplete_details`, moved to each status the writer accepts: exactly the terminal time of the new status afterwards, the old time when that status is written again, the failure text kept by `failed` and cleared by `completed`, `cancelled`, `expired` and by leaving a terminal status) and require mutants M-RUN-19 to M-RUN-29 in `mutation/kill_list.yaml` for the faults that scratch mutants showed the current proof lets live (a status that keeps another status's time or the failure text, `failed` that clears the text, a repeated write that moves the time), per FR-004 and INV-RUN-04 (partial) [done 2026-12-12: 41 cases, one for each status change the writer accepts; M-RUN-19 to M-RUN-29 are killed]
- [X] T013 HIGH: prove in `tests/invariants/test_runs.py` that the run lists (all, by thread, by assistant, with a status filter) hold only the caller's own runs, also on an assistant shared with another user (`test_a_run_list_holds_only_the_callers_own_runs`), and that a field patch without a writable field does not read another user's run (extend `test_only_the_owner_reads_patches_or_cancels_a_run`), and require mutants M-RUN-30 to M-RUN-32 (a patch without a writable field reads without the owner check, either list without its owner filter), per FR-006 and INV-RUN-06 (partial) [done 2026-12-12: M-RUN-30 to M-RUN-32 are killed]
- [X] T014 MEDIUM: extend `test_run_identity_owner_status_and_clock_are_server_assigned` so that a forged `expires_at` is ignored like the forged `created_at`, and require mutant M-RUN-18 (a run takes its deadline from the request), per FR-002 and Constitution III (partial) [done 2026-12-12: M-RUN-18 is killed]
- [X] T015 MEDIUM: extend the PI-12 proof so that each of the four guards of the purge holds on its own (a run that only originates an event of another run's epoch, a run that only owns the parent action of a delegation between other runs' epochs) and require mutants M-PI12-04 and M-PI12-05, per FR-009 and PI-12 (partial) [done 2026-12-12: M-PI12-04 and M-PI12-05 are killed]
- [X] T016 MEDIUM: say in `spec.md` (FR-004 and US2/AC1) and `data-model.md` what T012 proves and the code already does: writing the status a run already has leaves its terminal time as it was, `completed`, `cancelled`, `expired` and the return to an active status clear `last_error` and `incomplete_details`, and `failed` keeps them, per FR-004 (unrequested) [done 2026-12-12: FR-004, US2/AC1 and the edge case of `spec.md`, the `last_error` and `_apply_status_transition` entries of `data-model.md`]
- [X] T017 LOW: correct the `expires_at` row of `data-model.md` (nothing in Core reads it: it is the deadline stamped at admission, one hour after `created_at`, and the purge daemon looks at the status and at `created_at`), reword US2/AC4 so that "cancelling again is idempotent" names the status writer (the cancel route answers 400 for a cancelled run, as AC3 says), and record in the "Other observations" of the 001 gap report that `RunCreate` carries `max_completion_tokens`, `max_prompt_tokens` and `tool_choice`, which `create_run` neither stores nor reads, per data-model: Run and US2/AC3 and AC4 (partial) [done 2026-12-12]
- [X] T018 LOW: bring `plan.md` (Constraints, Scale/Scope, Performance Goals, Constitution Check rows III and V, the structure tree), `tasks.md` (the Phase 2 introduction and the checkpoints) and the counts in `spec.md`, `plan.md`, `data-model.md` and the 001 documents in line with T010 to T017, per plan: technical context and development workflow (partial) [done 2026-12-12]

**Checkpoint (2026-12-12)**: T010 and T012 to T018 done. The proofs now cover each of the 41
status changes the writer accepts, the two run lists and the empty patch as owner-checked reads,
the server's own deadline and each of the purge's four guards on its own; 17 required mutants
were added (M-RUN-18 to M-RUN-32, M-PI12-04, M-PI12-05) for faults that scratch mutants had shown
the earlier proofs let live. 9 invariants proved by 16 test functions, 38 of 38 run mutants
killed. T009 (the MySQL admission race) and T011 (fixed messages instead of exception text, with
GAP-18) stay open on purpose.

## Phase 4: Convergence

- [X] T019 HIGH: prove at the HTTP routes that each run route acts for the caller it authenticated, in `tests/invariants/test_runs.py` (`test_every_run_route_acts_for_the_caller_it_authenticated`: a stranger's key on `GET /runs/{id}`, `PATCH /runs/{id}/fields` with and without a writable key, `PUT /runs/{id}/metadata`, `POST /runs/{id}/cancel` and `GET /runs/{id}/events` is refused with 403 and changes nothing, the owner's key is served), add `routers/runs_router.py` to the code list of INV-RUN-06, and require mutants M-RUN-33 to M-RUN-36 in `mutation/kill_list.yaml` (the retrieve, field patch, metadata and event stream routes stop handing the caller's id to the service, where it is optional for the engine's own calls; scratch mutants of these four lines survive the current proofs, which call `RunService` only), per FR-006, INV-RUN-06 and Constitution I (partial) [done 2026-12-12: `test_every_run_route_acts_for_the_caller_it_authenticated`; INV-RUN-06 lists `routers/runs_router.py`; M-RUN-33 to M-RUN-36 are killed]
- [X] T020 MEDIUM: prove at the create route that the kind of key decides access to a protected assistant (`test_the_create_route_hands_the_key_kind_to_admission`: the owner's ordinary key answers 404 for a protected assistant and stores nothing, the protected key is admitted, a stranger's key is refused on the owner's thread), add the route to the code list of INV-RUN-02, and require mutant M-RUN-37 (the route always claims the protected key; it survives the current proofs), per US1/AC2 and INV-RUN-02 (partial) [done 2026-12-12: `test_the_create_route_hands_the_key_kind_to_admission`; INV-RUN-02 lists the create route; M-RUN-37 is killed]
- [X] T021 MEDIUM: make the PI-01 proof tell the quarantine fence from the refusals of the thread checks: a quarantined account that asks for a run on another user's thread and on a missing thread must still answer 409 (the thread checks would answer 403 and 404), and require mutant M-PI01-02 (admission checks the thread before the fence; it survives the current proof, which compares 409 with 409), per FR-008 and PI-01 (partial) [done 2026-12-12: the quarantined account asks on another user's thread and on a missing one; M-PI01-02 is killed]
- [X] T022 MEDIUM: prove in `test_a_status_change_leaves_exactly_the_terminal_time_of_its_status` that no status change touches the deadline (`expires_at` seeded and unchanged after each of the 41 changes) and require mutant M-RUN-38 (a run that expires gets the time of its expiry as its deadline; it survives the current proof), per the edge case "`expires_at` is the run's deadline, not a terminal timestamp" and INV-RUN-04 (partial) [done 2026-12-12: the deadline is seeded and checked in each of the 41 cases; M-RUN-38 is killed]
- [X] T023 LOW: widen the upper bound of the deadline assertion in `test_run_identity_owner_status_and_clock_are_server_assigned` from one second to a few seconds, so that a stalled clock read between the two reads in `create_run` cannot fail the proof, per Constitution VIII (partial) [done 2026-12-12: the bound is five seconds]
- [X] T024 LOW: correct the statements that the code does not bear out: `data-model.md` calls `update_run_status` "the one status writer" (`cancel_run`, the reconciler and the engine write through the same `_apply_status_transition`), says nothing in Core reads `expires_at` (the run's read model returns it to clients, no code decides on it) and says "the last two" purge guards are proved with rows the ledger service never writes (they are the event guard and the delegation guard, the second and the fourth); `spec.md` (FR-004, US2/AC1), `data-model.md` and the comment of the proof must say that a change between two active statuses leaves the failure text alone, which the proof pins; the comment of the PI-12 proof counts `plain`, which no guard protects, among the runs that one guard protects, per data-model: status machine, Run and Purge, and FR-004 (partial) [done 2026-12-12: `data-model.md` (status writers, `expires_at`, purge guards), FR-004 and US2/AC1 of `spec.md`, the comments of the proofs]
- [X] T025 LOW: record the purge daemon's other two passes, which hard-delete a `queued` and a `pending_action` run once it is older than `STUCK_RUN_MAX_AGE_HOURS` (24 hours by default) behind the same guard, in US4, FR-009 and the Purge section of `data-model.md`, and add to the "Other observations" of the 001 gap report that a run that waits more than a day for a client's tool result is deleted and that no invariant or test covers the age rule, per US4 and FR-009 (unrequested) [done 2026-12-12: US4, FR-009 and the Purge section, and a new observation in the 001 gap report]
- [X] T026 LOW: bring `plan.md` (Summary, Performance Goals, Scale/Scope, Constitution Check rows I and VIII, the structure tree), `tasks.md` (the checkpoints) and the counts in `spec.md`, the contracts, the README and the 001 documents in line with T019 to T025, per plan: technical context (partial) [done 2026-12-12]

**Checkpoint (2026-12-12, second pass)**: T019 to T026 done. The proofs now drive the run routes
with a stranger's key (read, patch with and without a writable field, metadata, cancel and the
event stream), the create route with an ordinary and a protected key, the quarantine fence
against the thread's own refusals and the deadline through all 41 status changes; 7 required
mutants were added (M-RUN-33 to M-RUN-38, M-PI01-02) for faults that scratch mutants had shown
the earlier proofs let live. 9 invariants proved by 18 test functions, 45 of 45 run mutants
killed. T009 (the MySQL admission race) and T011 (fixed messages instead of exception text, with
GAP-18) stay open on purpose.

## Phase 5: Convergence

- [X] T027 LOW: correct the age rule of the purge daemon's passes 2 and 3 in the US4 introduction, the Purge section of `data-model.md` and the observation in the 001 gap report: the daemon counts the age from the run's creation (`created_at`), so a `pending_action` run is deleted once it is a day old, however recently it began to wait, and a `queued` run once it has stood for a day; the texts say "stuck" and "waits more than a day", per US4 and data-model: Purge (partial) [done 2026-12-12: US4, the Purge section of `data-model.md` and the 001 gap report now count the age from `created_at`]
- [X] T028 LOW: drop "(a retry)" from US2/AC1 and from the comment of the status-change proof: `retrying` is in the vocabulary but no Core code writes it, and each of the three places where the engine writes the failure text goes on to `failed`; say only what the proof pins (a change between two active statuses leaves the text alone), per FR-004 (partial) [done 2026-12-12: US2/AC1 and the comment of the proof]
- [X] T029 LOW: make the `find` string of M-RUN-33 independent of the `# ← FIXED` comment beside the line it mutates, so that tidying the comment cannot break the kill list, and reword the comment of the PI-12 proof, whose "each run below `plain`" also covers `active`, which the status condition of the pass protects and no guard clause, per Constitution VIII (partial) [done 2026-12-12: M-RUN-33 mutates `run_service.retrieve_run(run_id, user_id=auth_key.user_id)` alone; the comment names the five runs one guard protects]

**Checkpoint (2026-12-12, third pass)**: T027 to T029 done; they correct wording only (the age
rule of the purge's other passes, an unused "(a retry)", two comments and the find string of
M-RUN-33). Nothing changed in the counts: 9 invariants proved by 18 test functions, 45 of 45
run mutants killed. T009 and T011 stay open on purpose.

## Phase 6: Convergence

- [X] T030 HIGH: stop the status write from letting a finished run resume beside an active run of its thread. `update_run_status` accepted any target for a completed, failed or expired run, so a status write that reached a finished run (the administrator's route, or a write that arrives after its run has finished; the engine's own turn start cannot, because `assert_execution_active` refuses a finished run first) made a second run of the thread active, and nothing refused it the way admission does; lock the Thread row after the user and the erasure receipt and before the Run, as admission does, and answer 409 "Thread already has a non-terminal run." when another run of the thread is active (read in a session of its own, begun after the lock, because a REPEATABLE READ snapshot of the locking session predates it); prove it with two test functions in `test_runs.py` (a finished run cannot resume beside an active run of any kind, and resumes once the thread's others are finished or elsewhere), required mutants M-RUN-39 to M-RUN-42 and a Core unit test that pins the order of the locking statements and the session of the check; extend INV-RUN-01's rule and code list, FR-001, US1 and the edge cases, the status machine and the Locks section of `data-model.md`, the plan and the 001 gap report, per FR-001, INV-RUN-01, Constitution III (contradicts) [done 2026-12-12: `_lock_thread_for_status_write` and `_refuse_a_second_active_run` in `runs_service.py`; 19 new cases fail on the previous code and pass now; the four mutants are killed; `apps/core/tests/unit/test_run_resume_beside_active_run.py` has 12 cases; the lock order stays reviewed, not proved (001 T043)]
- [X] T031 LOW: say what refuses a finished run's cancellation: FR-005, US2/AC3 and the rule of INV-RUN-05 claimed that a finished run cannot be cancelled by any path, but the owner's cancel route refuses it (400) while the status write (the administrator's route, the engine) moves a finished run to `cancelled` like any other status, as the status-change proof pins, and only a cancelled run is final, per FR-005 (partial) [done 2026-12-12: FR-005, US2/AC3, the rule of INV-RUN-05 and the status machine of `data-model.md` name the owner's cancellation as the refusal and the status write as the trusted path]

**Checkpoint (2026-12-12, fourth pass)**: T030 and T031 done. The context now has 9 invariants
proved by 20 test functions and 49 required mutants (M-RUN-39 to M-RUN-42 are new), all killed.
T009 and T011 stay open on purpose.

**Checkpoint (2026-12-12, GAP-10)**: the run proofs for strangers now pin the answer for a
missing id (`test_only_the_owner_reads_patches_or_cancels_a_run`, the route test and the
admission test carry INV-IAM-08 too) and the identity mutants M-IAM-28, M-IAM-29, M-IAM-37, M-IAM-38,
M-IAM-42 and M-IAM-43 guard the run checks, the assistant checks at admission and the inference
route. The counts of this context are unchanged: 9 invariants proved by 20 test functions and 49
required mutants. T009 and T011 stay open on purpose.

**Checkpoint (2026-12-12, GAP-18)**: T011 is done with GAP-18 (001: T046). The run engine's sites
(the two `last_error` stores, the stream failure and outer guard frames, the nine workers'
frames, the turn limit and the research failures) say fixed words or the words of a `SafeError`,
the reason is cut to the width of the column, and the `failed` transition no longer waits for
it. The proofs and mutants are INV-ARC-03's (`test_error_text.py`, M-ARC03-08 to M-ARC03-41), so
the counts of this context are unchanged: 9 invariants proved by 20 test functions and 49
required mutants, all killed. T009 (the MySQL admission race) stays open on purpose.

## Phase 7: Convergence

- [X] T032 HIGH: prove that the engine's outer guard keeps the words of a failure raised for the caller and logs the exception with the run id, as the proofs of the stream failure handler already do: extend `test_a_failure_planned_for_the_caller_keeps_its_own_words` (a `SafeError` that arrives after the stream, in the outer guard: stored reason and frame are the words alone, without the `Stream failure: ` prefix of the stream handler) and `test_an_unexpected_failure_of_the_engine_reaches_the_run_and_its_stream_as_fixed_words` (the log holds the text of the exception and the run id) in `tests/invariants/test_error_text.py`, and require mutants M-ARC03-42 to M-ARC03-44 in `mutation/kill_list.yaml` (the outer guard stores only the fixed text; its frame always says the fixed text; it no longer logs the exception; scratch mutants of these three survive the current proofs, and the outer guard is where eight of the ten research failures arrive), per US2/AC5, FR-004 and INV-ARC-03 (partial) [done 2026-12-12: `test_a_failure_planned_for_the_caller_keeps_its_own_words` drives the stream handler (label `Stream failure: `) and the guard around the conversation (the words alone), also for words cut to the column and for an HTTP error that carries more than words, and `test_an_unexpected_failure_of_the_engine_reaches_the_run_and_its_stream_as_fixed_words` reads the log; M-ARC03-42 to M-ARC03-44 are killed]
- [X] T033 MEDIUM: prove the engine's turn limit, which no test drives, with a new `test_a_run_that_reaches_its_turn_limit_fails_with_its_fixed_words` in `tests/invariants/test_error_text.py` (the engine called with `max_turns=0`: the run is `failed`, `last_error` is "Maximum conversation turns exceeded", `incomplete_details` carries the limit and the size of the last tool batch, the one error frame says the same fixed words, and the run still fails when the reason cannot be stored), and require mutants M-ARC03-45 (the turn limit writes its reason and never fails the run) and M-ARC03-46 (`fail_run` drops `incomplete_details`; scratch mutants of both, and of a frame that appends the details, survive the current proofs), per FR-004 and INV-ARC-03 (partial) [done 2026-12-12: `test_a_run_that_reaches_its_turn_limit_fails_with_its_fixed_words` (the engine called with `max_turns=0`); M-ARC03-45 and M-ARC03-46 are killed, and a scratch mutant that appends the details to the frame is killed by the same proof; the proof also passes on the code before GAP-18, because it pins what the fix kept]
- [X] T034 MEDIUM: prove that a failure whose transition is refused (the run was cancelled meanwhile, the database refuses the write) still reaches the stream as its error frame and does not escape the engine, for each of the three ways the engine fails a run (provider stream, outer guard, turn limit), with a new `test_an_engine_failure_that_cannot_be_recorded_still_reaches_the_stream`, drive the proof that a run fails though its reason cannot be stored through the same three ways instead of the stream alone, and require mutant M-ARC03-47 (`fail_run` raises when the transition is refused; a scratch mutant survives the current proofs), per US2/AC5 and INV-ARC-03 (partial) [done 2026-12-12: `test_an_engine_failure_that_cannot_be_recorded_still_reaches_the_stream`, and `test_a_run_fails_even_when_the_reason_it_failed_cannot_be_stored` now runs through the three ways (`WAYS_A_RUN_FAILS`); M-ARC03-47 is killed, and scratch mutants that put the old two-step block back at each of the three sites are killed]
- [X] T035 LOW: bring the texts in line with what T032 to T034 prove and with the code: row V of the Constitution Check and the Summary of `plan.md` say "a fixed text" and "a fixed error frame" without the words of a failure raised for the caller; the done note of T011 says that the frames of the engine say `STREAM_FAILED` where the stream failure handler's frame carries `Stream failure: ` and those words, the outer guard's the words alone and the turn limit its own fixed words; the structure tree of `plan.md` names none of the engine's failure paths (`orchestrator_core.py`, `utilities/safe_errors.py`, `test_error_text.py`); the `last_error` row of `data-model.md` does not say what the turn limit writes in `incomplete_details`; the Independent Test of US2 in `spec.md` selects three of the proofs of scenario 5, per plan: touch-points and data-model: Run (partial) [done 2026-12-12: the Summary, row V and the structure tree of `plan.md`, the done note of T011, the `last_error` row of `data-model.md`, and scenario 5 and the Independent Test of US2 in `spec.md`]
- [X] T036 LOW: bring the counts (INV-ARC-03 and GAP-18 in `tests/invariants/invariants.yaml`, the 001 documents, `tests/invariants/README.md`, the contracts) and the checkpoints of this file in line with T032 to T035 (two test functions and six required mutants more for INV-ARC-03; the counts of this context do not change), per plan: technical context (partial) [done 2026-12-12: INV-ARC-03's regression tests and resolution in the catalogue, the contracts, the 001 plan, spec, research, tasks and gap report, the README and the quickstart: 374 invariant test cases, 609 without the mutants, 924 collected, 315 mutants]

**Checkpoint (2026-12-12, fifth pass)**: T032 to T036 done. The proofs of the engine's failure
paths now cover each of its three ways of failing a run (a failed provider stream, the guard
around the conversation, the turn limit): the words of a failure raised for the caller at the
guard (stored reason and frame), its log with the run id, the turn limit's reason and details, a
reason that cannot be stored and a transition that is refused. Six required mutants were added
(M-ARC03-42 to M-ARC03-47) for faults that scratch mutants had shown the earlier proofs let live.
The proofs and mutants are INV-ARC-03's, so the counts of this context do not change: 9
invariants proved by 20 test functions and 49 required mutants, all killed. T009 (the MySQL
admission race) stays open on purpose.

## Phase 8: Convergence (a fix that found a rule the catalogue lacked)

- [X] T037 MEDIUM: GAP-19: save nothing and complete nothing when a model turn ends with no reply and no tool call, ask once more, then fail the run in fixed words, in the DeepSeek, Qwen and default workers and the engine (`_flag_empty_turn`, `EMPTY_TURN_RETRIES`, `EMPTY_REPLY` in `safe_errors.py`), with Core unit tests over the real workers and the real engine, per US5 and FR-010 [done in `apps/core`, 2026-12-13: the three workers ask `_flag_empty_turn` after their stream and skip the save, the status write and the `complete` frame for an empty turn; `process_conversation` asks the turn once more and then raises `SafeError(EMPTY_REPLY)` into the guard around the conversation; `tests/unit/test_empty_turn.py`, 27 cases; the stand-in worker of `test_bonsai_native_tools.py` gets the new method] (001: T050)
- [X] T038 MEDIUM: catalogue PI-13 (process invariant, spans runs and conversation) and GAP-19 (closed) in `tests/invariants/invariants.yaml` and prove them in the new `tests/invariants/test_run_completion.py`: the three real workers over a turn of reasoning only, one with nothing in it, one of white space and one of a plan (nothing saved, no status written, no `complete` frame), a turn with a reply or a tool call that ends as before, a research role left to the engine, and the engine over the real database (asked once more, failed in fixed words, completed by a second try that answers, a second try for each turn, the second empty turn in a row after a tool round), per US5 and PI-13 [done 2026-12-13: eight test functions, 24 test cases; the suite builds no Rust extension, so the proofs read the one `<fc>` block of their transcripts themselves]
- [X] T039 MEDIUM: require mutants M-PI13-01 to M-PI13-21 in `mutation/kill_list.yaml`: the three questions the helper answers (white space is a reply, a tool call is empty, the research exemption), the flag that the engine never receives, the number of second tries (none, two), the second empty turn that completes the run, the second try that is spent once per run, the flag that outlives its turn, and for each of the three workers the save, the status write and the `complete` frame of an empty turn and the text that is taken for a reply (the saved wrapper), per FR-010 and PI-13 [done 2026-12-13: all 21 are killed]
- [X] T040 LOW: bring the counts (PI-13 and GAP-19 in `tests/invariants/invariants.yaml`, the 001 documents, `tests/invariants/README.md`, the contracts) and the checkpoint of this file in line with T037 to T039, per plan: technical context (partial) [done 2026-12-13: 74 invariants, 19 gaps (0 open), 398 invariant test cases, 640 without the mutants, 976 collected, 336 mutants; this context has 10 invariants, 28 test functions and 70 required mutants]

**Checkpoint (2026-12-13, run completion)**: T037 to T040 done. A model turn that ends with no reply
and no tool call now saves nothing, completes no run and is asked once more; a second empty turn
fails the run in the fixed words of `EMPTY_REPLY`. PI-13 is enforced and GAP-19 is closed with 8
test functions and 21 required mutants. The Llama, Hermes, GPT-OSS, Ollama and vLLM workers, which
save only the visible reply, and the legacy NVIDIA and ServiceNow workers keep their behaviour (a
turn with nothing in it still completes the run there); extending the three guards to them is the
same change and was not asked for. T009 (the MySQL admission race) stays open on purpose.

## Phase 9: Convergence (a fault that another feature found)

- [X] T041 MEDIUM [US6]: GAP-46: write every tool exchange as text before any family template runs: each call as the `<fc>` block of Core's tool protocol in its assistant turn and each run of results as one user turn named after its tool (`text_protocol_history` in `clients/renderers/tool_history.py`, applied by `render_prompt` in `clients/vllm_raw_stream.py`), per US6 and FR-011 [done in `apps/core`, 2026-12-18: the Run path's vLLM worker, the Sovereign Forge deployments and the route's local source send each call and each result for every family; `tests/unit/test_vllm_tool_history.py`, 14 tests] (001: T086)
- [X] T042 MEDIUM [US6]: GAP-47: close a call's block when the stream normaliser reports the call, in both accumulations of the engine (`_handle_chunk_accumulation`, `_update_stream_state`), so that two calls written back to back are two calls, per US6 and FR-011 [done in `apps/core`, 2026-12-18] (001: T086)
- [X] T043 MEDIUM: catalogue PI-17 (process invariant; spans runs, conversation and accounting) and GAP-46 and GAP-47 (closed) in `tests/invariants/invariants.yaml`, prove them in the new `tests/invariants/test_tool_history.py` (every family over a run's exchange, a client's exchange on the route's local source, two calls back to back) and require mutants M-PI17-01 to M-PI17-06 in `mutation/kill_list.yaml`, per FR-011 and PI-17 [done 2026-12-18: 3 test functions, 13 cases; the 6 mutants are killed]
- [X] T044 LOW: bring the counts (spec.md, plan.md, this file, the 001 documents, the contracts) in line with T041 to T043 [done 2026-12-18: this context has 11 invariants, 31 test functions and 76 required mutants]

**Checkpoint (2026-12-18, tool history)**: T041 to T044 done. Every prompt that Core writes as text
itself carries each tool call and each result of the run, for every model family, and two calls
written back to back are two calls. PI-17 is enforced and GAP-46 and GAP-47 are closed with 3 test
functions and 6 required mutants. T009 (the MySQL admission race) stays open on purpose.

## Phase 10: Convergence (a fault that running OpenHands against the route found)

- [X] T045 MEDIUM [US6]: GAP-51: send a history to Ollama's chat API in its own shape before any request (`ollama_chat_history` in `clients/ollama_client.py`, which the Run path's Ollama worker and the route's local source share): each call with its id, its name and its arguments as the JSON object they encode, each result with the `tool_name` of the call it answers, as Ollama's own OpenAI-compatible endpoint sends them; arguments that encode no JSON object raise `OllamaHistoryError` before any request (016 research O23 and D43; 001: T096) [done 2026-12-19]
- [X] T046 MEDIUM: restate PI-17 for Ollama's chat API and register GAP-51 (closed) in `tests/invariants/invariants.yaml`; prove it in `tests/invariants/test_tool_history.py` (the route's request and the Run path's saved history through the real client, with only its HTTP request captured, and arguments that are never sent) with the required mutants M-PI17-07 to M-PI17-10, all killed [done 2026-12-19]
- [X] T047 LOW: bring the counts (spec.md, plan.md, this file, the 001 documents, the contracts) in line with T045 and T046 [done 2026-12-19: this context has 11 invariants, 33 test functions and 80 required mutants]
- [X] T048 MEDIUM [US6]: the Run path's Ollama worker passes an Assistant's `top_p` (1.0 unless set otherwise) to `OllamaNativeStream._stream_ollama_raw`, which took no such parameter, so every Run on a model that Ollama serves failed with `STREAM_FAILED` before Ollama was called; send `top_p` among Ollama's options instead, and nothing when the Assistant sets none, with Core unit tests that run the worker's own stream through the real client (`apps/core/tests/unit/test_ollama_run_sampling.py`); no invariant covers sampling settings, so no gap is registered (001 gap report, other observations) [done 2026-12-19]

**Checkpoint (2026-12-19, Ollama's chat API)**: T045 to T048 done. A history that reaches a model
that Ollama serves carries each call with its arguments as an object and each result named after
its tool, on the Run path and on the route, and a call whose arguments encode no object is never
sent. GAP-51 is closed with 2 test functions and 4 required mutants. T048: a Run whose Assistant
sets `top_p` reaches Ollama with it instead of failing. T009 (the MySQL admission race) stays open
on purpose.

## Phase 11: A long run keeps its task (a process invariant that the coding agent's phase 3 found)

- [X] T049 MEDIUM [US7]: catalogue PI-19 (process invariant; spans runs, conversation and coding; partial) and GAP-53 (medium, open) in `tests/invariants/invariants.yaml`: every context that a run sends its model keeps the task, the request and whole tool exchanges, the newest one among them, within the window; coding runs keep it by the condensation of 016 (INV-COD-12), and ordinary runs, still cut by the legacy truncation, do not (it leaves out the oldest messages first, counts message text only, may cut through an exchange and, for a worker given no settings, truncates at 128,000 tokens times 0.8 whatever the model's window); prove it in `tests/invariants/test_coding_condensation.py`, with the ordinary run's proof as GAP-53's strict expected failure, and require the mutant M-PI19-01, per FR-012 and PI-19 [done 2026-12-19; GAP-53 stays open by decision until the maintainers decide 016 research M11] (016: T041; 001: T102)
- [X] T050 LOW: bring the counts (spec.md, plan.md, this file, the 001 documents, the contracts) in line with T049 [done 2026-12-19: this context has 12 invariants, 35 test functions and 81 required mutants, and one open gap]

**Checkpoint (2026-12-19, a long run's context)**: T049 and T050 done. PI-19 is partial: a coding
run keeps its task, its request and whole exchanges, and an ordinary run's proof is GAP-53's strict
expected failure, which turns into an unexpected pass, and fails the suite, when the legacy
truncation is fixed or replaced. T009 (the MySQL admission race) stays open on purpose.

## Phase 12: Coding calls on the Action routes (the coding agent's approve mode)

- [X] T051 LOW: record what 016's approve mode (T045) changes on this context's Action routes, for coding calls only (Actions named `terminal` or `file_editor`): a Run's pending list (`GET /v1/actions/pending/{run_id}`, which the SDK's tool runners read) leaves them out, so a call that waits for its owner's decision is never handed to a client's own function runner, and an owner's `PUT` or `DELETE` of one through `/v1/actions/{action_id}` is refused with 409 and a fixed text that names the decision route (`POST /v1/actions/{action_id}/decision`), since a coding call's Action is the engine's to write (016 research E56, D85). The rule is INV-COD-27 of the context `coding`; this context gains no invariant, test function or mutant, and other Actions are unchanged [done 2026-12-20] (016: T045)

## Phase 13: The owner's messages to a working coding Run (the coding agent's steering)

- [X] T052 LOW: record 016's steering route on this context's Runs (T079): `POST /v1/runs/{run_id}/steering` queues a message of the Run's owner for a coding Run that has not ended (202), under the User's and the Run's row locks; another tenant and a missing Run get the same 404, a Run that does not declare the coding tool or that has ended gets 409, as does a ninth waiting message, and a read-only key is refused like every write. The engine takes the waiting messages in at a turn boundary of the Run, and a Run that ends names on its stream those it did not take in; no Run status is added or changed (016 research D86, E57). The rule is PI-20 of the context `coding`, which spans this context; this context gains no invariant, test function or mutant [done 2026-12-20] (016: T079)

## Phase 14: Coding Runs that keep running when their stream closes (the coding agent's T080)

- [X] T053 LOW: record 016's Runs that keep running on this context's Runs (T080): the stream request (`POST /v1/completions`) takes `keep_running` for a streamed coding Run only (422 otherwise, 409 while a worker executes the Run, 503 when its buffer cannot be opened), and such a Run goes on when its stream closes until it ends or its owner cancels it (`POST /v1/runs/{run_id}/cancel`, honoured from any process); `GET /v1/runs/{run_id}/stream` follows its frames again for its owner only, after `after` or `Last-Event-ID`, another tenant and a missing Run getting the same 404 and a Run with no buffer 404 with its own text; every other Run is still cancelled when its stream closes, and no Run status is added or changed (016 research D88, E59). The rule is PI-21 of the context `coding`, which spans this context; this context gains no invariant, test function or mutant [done 2026-12-20] (016: T080)

## Phase 15: Explorer sub-runs (the coding agent's T081)

- [X] T054 LOW: record what 016's explorer sub-runs (T081) mean for this context's Runs and Actions: an explorer is a Run of the parent's owner, created by the engine through its trusted entry point (`NativeExecutionService.create_run(..., trusted_metadata=True)`) with the reserved key `coding_explorer` in its metadata and the request's model, streamed through `POST /v1/completions` with the owner's key like any Run, and cancelled through the Run service when the explore call ends or the parent's stream closes; a declaring Run's explore call is an Action that only the engine writes: the pending list (`GET /v1/actions/pending/{run_id}`) leaves it out and its owner's `PUT` or `DELETE` through `/v1/actions/{action_id}` gets 409 with a fixed text, while another Run's function named `explore` is its Assistant's own as before (016 research D89, E60). No Run status is added or changed. The rule is INV-COD-28 of the context `coding`; this context gains no invariant, test function or mutant [done 2026-12-20] (016: T081)

## Phase 16: The writers of one Run on MySQL (the ledger's T015 to T018)

- [X] T055 LOW: record what PI-22 (owned by the ledger, 006) means for this context's Runs and Actions. A status write, a cancel, a new Action and an answer to one ask MySQL for what is committed before their first statement and take the Run's row before its Actions and its attempt, so a cancel lands while the Run's worker writes (GAP-73). For an Agent Mode Run an answer reads its Action again once the Run's row is its own: the same answer from two callers is recorded once, and one that waited for the Run's end is stored on the Action as before and recorded no more; and the engine begins no Action in a Run that ended while it waited (GAP-74). No status, route or field is added or changed, and an ordinary Run's Actions are written as before. This context gains no invariant, test function or mutant [done 2026-12-22] (006: T015, T016; 001: T142)

## Phase 17: A cancel that the engine meets at its own write

- [X] T056 LOW [US2] GAP-76: a run that its owner cancelled no longer carries the text of a failure. The engine checks that nobody cancelled its run and then writes the start of a turn, a wait or the end; a cancel between the two refused that write, and `fail_run` stored the refusal as `last_error` after the cancel had cleared it, for an ordinary run and in Agent Mode. `RunService.update_run_fields` takes the run's row for every caller, no longer only for an attempt of the agent harness, and refuses the engine once the run is cancelled (409, the words of the status write). INV-RUN-04 says so; proofs: `test_a_cancel_that_the_engine_meets_at_its_own_write_is_no_failure_of_the_run` in `test_agent_harness.py`, which drives the real engine, and `test_a_failure_that_waited_for_the_cancel_is_not_written` in `test_run_record_locks.py`, both for the two kinds of run; required mutants M-RUN-43 and M-RUN-44, and the find of M-HRN08-19 follows the code. Found with 120 busy runs that were cancelled through the application's own route on a MySQL server, of which 48 ended so and none after it. The owner's patch, the statuses and the routes are unchanged [done 2026-12-22: this context has 12 invariants, 37 test functions and 83 required mutants, and one open gap] (001: T144)

**Checkpoint (2026-12-22, a MySQL server in CI)**: T009 is done, which the checkpoints above left open
on purpose. This context has 12 invariants, 39 test functions and 84 required mutants, and one open gap
(GAP-53).

## Phase 18: What a run sends its model grows at its end (the coding agent's T114)

- [X] T057 MEDIUM [US8] GAP-87: a prompt cache could serve no run but the first half of a coding run, because each call began with another time, a full history began at another message at every call and a coding run took its line of steps left back. The engine sets one clock for all the calls of a run (its start, or the present when it is taken up again an hour or more later); where the managed model's host may serve a prompt again the clock names the hour alone and a history is cut by quarters of its budget; the history in Redis loses fifty messages at a time (003: T030); the line of steps left stays where it was (016: T114, INV-COD-38). Catalogue INV-RUN-08, prove it in `tests/invariants/test_prompt_cache.py` (8 test functions) and `test_coding_model_calls.py` (2), against the real engine, workers and transport, and require M-RUN08-01 to M-RUN08-20, per FR-013 [done 2026-12-23: `orchestration/engine/orchestrator_core.py`, `orchestration/mixins/context_mixin.py`, `utilities/conversation_truncator.py`, `cache/message_cache.py`; no status, route, field or setting is added or changed, and what a run on another host is sent changes only in that its clock stands still] (016: T114; 001: T152)

**Checkpoint (2026-12-23, prompt caching)**: this context has 13 invariants, 49 test functions and 104
required mutants, and one open gap (GAP-53).

## Phase 19: A model is asked for its calls in the form that is read

- [X] T058 MEDIUM [US9] [US5] GAP-91: a run on Ergo could be completed with nothing done. Five tasks of a public benchmark were run on it, and one was over after the first call: Ergo's worker takes calls as data alone, but its model was told to write them as text in `<fc>` tags, with a plan and a decision record before them, did so, and the run took that text for the answer. Ergo's worker asks for the message of the other managed models, `ContextMixin._operational_protocols` keeps the text protocol from every worker that takes calls as data alone, in whatever role (it also reached the other managed models where an Assistant records decisions or has an engineer's role), and Ergo's worker flags an empty turn as Qwen's does: a turn that held the model's reasoning alone had completed the run, and the list of PI-13 did not name it among the workers that do not flag one. Catalogue INV-RUN-09, restate PI-13, prove both in `tests/invariants/test_run_completion.py` (6 test functions of 19 cases, of which 14 fail on the code before the change) against the real engine, workers and transport, and require M-RUN09-01 to M-RUN09-19 and M-PI13-22 to M-PI13-25, per FR-010 and FR-014 [done 2026-12-23: `orchestration/mixins/context_mixin.py`, `orchestration/instructions/include_lists.py`, `orchestration/workers/base_workers/ergo_base.py`; no status, route, field or setting is added or changed, and the workers that read calls from the text say what they said] (001: T153)

**Checkpoint (2026-12-23, calls in the form that is read)**: this context has 14 invariants, 55 test
functions and 127 required mutants, and one open gap (GAP-53).

## Phase 20: A call to the model that failed finishes no run

- [X] T059 MEDIUM [US5] GAP-93: a run whose call to its model failed could be completed. While [016](../016-coding-agent/tasks.md)'s T116 drove each of the engine's eleven workers through every end that a reply can have, six of them (vLLM, Ollama, Hermes, Llama, and the text protocols of DeepSeek and the default worker) told the client of a failure themselves and returned, and the engine took the turn for a finished one: a server that was away (503), one that refused (400), a time-out and a connection that broke off all ended as `completed`, on vLLM with `[vLLM error 503]` as the stored reply; on eight a provider's key that was missing did. Five kinds (vLLM, Ollama, Hermes, Llama and GPT-OSS) completed a run with nothing in its reply, which PI-13 had listed as its limit. Every worker raises what fails now, and asks `_judge_turn` what a turn was before it saves anything; the engine alone ends the run. Catalogue INV-RUN-10, restate PI-13 for every worker, prove both in `tests/invariants/test_coding_reply_ends.py` (7 test functions of this context, against the real engine, workers and clients with a scripted server), and require M-RUN10-01 to M-RUN10-24 and M-PI13-26 to M-PI13-46, per FR-010 and FR-015 [done 2026-12-23: `orchestration/engine/orchestrator_core.py`, the eleven base workers, `clients/` (`call_faults.py`, `vllm_raw_stream.py`, `ollama_client.py`, `delta_normalizer.py`); no route, field or setting is added or changed. What a client sees changes: a run, a chat's too, whose model server failed on these workers is `failed` with an error frame, where it was `completed` with one] (016: T116; 001: T154)

**Checkpoint (2026-12-23, how a turn ended)**: this context has 15 invariants, 62 test functions and 172
required mutants, and one open gap (GAP-53). DeepSeek Flash, a model for chats alone, reads its stream
beside the engine and keeps neither rule yet.

## Phase 21: Calls are read in the form in which the tools were offered

- [X] T061 HIGH [US9] GAP-117: on the Llama models that Together and Hyperbolic serve no call that came as data was carried out. The whole stack ran one coding task on every kind of model, with a scripted model behind each protocol, and on this one the run was completed after its first reply: Llama's worker takes the tools out of the system message and offers them to the provider as data, as Qwen's, Kimi's and GPT-OSS's do, but read its calls from the text alone, and a provider answers in kind. The proofs of T059 had played these workers with calls written as text, the form that their instructions ask for. The worker takes the calls that come as data, reads the text where none did, and hands a coding run's cut-off call to the engine, which answers it (INV-COD-11). Restate INV-RUN-09, prove it in `tests/invariants/test_run_completion.py` (1 new test function of 3 cases, one for each worker that offers its tools as data, and 6 more cases of a call written as text, whose last tag may be missing) and play the coding runs of `test_coding_reply_ends.py` on these four kinds with calls as data too (8 more cases); the 3 on Llama fail on the code before the change. Require M-RUN09-20 to M-RUN09-24 and M-COD11-11, per FR-014 [done 2026-12-23: `orchestration/workers/base_workers/llama_base.py`; no route, field or setting is added or changed] (001: T164)

**Checkpoint (2026-12-23, calls as data)**: this context has 15 invariants, 63 test functions and 177
required mutants, and one open gap (GAP-53).

## Phase 22: What is said in a run is not in the log

- [X] T062 MEDIUM [US10] GAP-122: Core's log held what was said in a run. After the whole stack had run one task on every kind of model its log was read, as for GAP-118 of [009](../009-tool-integration/tasks.md): the workers for Ollama and for ServiceNow's models wrote the whole conversation into it at every call to their model, a chat's as well. A search through every log call of Core then found a call whose JSON was broken (`delta_normalizer.py`), a line of Ollama's stream that was no JSON, the start of a decision record (Ollama and vLLM), the commands of the computer tool, what they print, the names of the files that they made and the address of its room with the ticket, and what the interpreter's code printed as an error or the sandbox quotes of a code that it refuses. The lines name the run, the number of messages and sizes now. Catalogue INV-RUN-11, prove it in `tests/invariants/test_coding_reply_ends.py` and `test_tooling.py` (5 test functions of 27 cases: one run on each of 16 kinds of worker with a thought, a reply, a call, its result, a decision record that is none and two calls that cannot be read; a chat on the two workers; and the two tools with the sandbox's end played, their clients alone and from the engine to the socket), of which 22 fail on the lines as they were; let Core's own test of the workers' log calls read every worker, where it had a list of six; and require M-RUN11-01 to M-RUN11-20, per FR-016 [done 2026-12-23: the two workers and `vllm_raw_worker.py`, `clients/` (`delta_normalizer.py`, `ollama_client.py`), `orchestration/mixins/` (`code_interpreter_mixin.py`, `shell_execution_mixin.py`) and the clients of the computer and the interpreter under `platform_tools/handlers/`; no route, field or setting is added or changed] (001: T169)

**Checkpoint (2026-12-23, what the log holds)**: this context has 16 invariants, 68 test functions and 197
required mutants, and one open gap (GAP-53).

## Phase 23: An empty turn is one of the replies that are of no use

- [X] T063 LOW [US5] Let an empty turn of a coding run share its second try with a reply that broke off or was cut off, so that whoever pays for the run pays for one further reply in a row and no more (PI-13 restated; FR-065 of [016](../016-coding-agent/tasks.md)). The engine's constant is `LOST_REPLY_RETRIES` now. Every other run keeps what it had [done 2026-12-23: `orchestration/engine/orchestrator_core.py`; the tests are the coding agent's; M-PI13-05, M-PI13-06 and M-PI13-08 follow the new lines] (016: T149; 001: T170)

## Phase 24: What an independent reading of the whole change found

- [X] T064 MEDIUM [US10] Quote every model's server by one function, and let no error carry its answer (GAP-122; INV-RUN-11 restated; FR-016): the client of the cloud's providers put the whole answer to a refused request into the error that it raised, and the engine writes that error into the log. The workers of a deployment's own servers wrote 300 characters of such an answer, but looked for no secrets in it [done 2026-12-23: `clients/call_faults.py` (`server_words`), `clients/unified_async_client.py`, `clients/vllm_raw_stream.py`, `clients/ollama_client.py`, `clients/delta_normalizer.py`; one new test function of 12 cases in `tests/invariants/test_coding_reply_ends.py`; M-RUN11-21 to M-RUN11-27] (001: T178)

- [X] T065 HIGH [US2] GAP-132: end every run that the API serves before it stops. A stop at a release killed the process in the middle of each reply that took more than ten seconds, because the server waited for open requests without a limit and ran Core's shutdown handler only behind them; the runs stayed `in_progress`, and their threads refused every later run with 409. The server has a limit now, and the handler, which cancelled the coding runs that keep running, waits for the last steps of every open request too: without that wait the end of the process would cut them short. Catalogue INV-RUN-12, prove it in `tests/invariants/test_coding_agent.py` (3 test functions of 5 cases), require M-RUN12-01 to M-RUN12-05, per FR-017, and play a stop on the whole stack: before, 10.2 seconds and a chat that stayed `in_progress`; after, 6.5 seconds, 6 of 6 kinds of reply `cancelled`, and each thread took its next run [done 2026-12-23: `docker/api/supervisord.conf`, `services/coding_frames.py`, `services/request_activity.py`; no route, field or setting is added or changed] (001: T181)

**Checkpoint (2026-12-23, what an independent reading found)**: this context has 17 invariants, 72 test functions and
209 required mutants, and one open gap (GAP-53).

## Phase 25: Convergence (2026-12-26)

From dev at e0e16e4. The GAP ids and `INV-RUN-13` to `INV-RUN-16` are proposals: the task that names
one also registers it (`tests/invariants/gaps.yaml`, `invariants.yaml`, the gap report), with its test
and required mutant. "Probe" means run here against the code on SQLite with a scripted provider (the
research deadline and slow reader: the production handler and wrapper with stand-ins); "read" means the
path was read. Paths are under `apps/core/src/api/entities_api/` unless they say otherwise. The metadata
write that loses the engine's keys is T020 of [006](../006-execution-ledger/tasks.md) (PI-22).

- [X] T066 HIGH [US2] GAP-160: DeepSeek Flash (`deepseek-ai/deepseek-flash`) cannot be served at all.
  `orchestration/workers/deepseek/deepseek_chat_inference.py:54` leaves `_execute_stream_request` and
  `_get_client_instance` unimplemented, so the handler fails with "Handler resolution failed": the client
  gets an error frame, the run stays `queued`, nothing is saved and the thread refuses the next run until
  the run is cancelled or purged. Behind it: `start_cancellation_listener` (:331) does not exist,
  `finalize_conversation` (:434) is not awaited, the run's instructions are not passed and completion goes
  through an HTTP client that the class cannot make (:442). Done when: the model is served by a path of the
  engine (or refused at admission and before the stream), and a test runs it to `completed` and to `failed`
  per FR-015, US5/AC6 (contradicts). Verified: probe (route and class). [done 2026-12-26: refused (the maintainer allowed it) at admission, at the completions route and by the selector; the DeepSeek handler is no longer routed and its worker is left unused; M-RUN10-60; GAP-160 closed]
- [X] T067 HIGH [US1] GAP-161: two inference requests for one run both execute. Outside Agent Mode
  `routers/inference_router.py` checks no status and takes no claim, and the engine claims a lease only for
  Agent Mode (`orchestration/engine/orchestrator_core.py:1035-1048`): two concurrent requests made two
  billed model calls and two replies, and with a tool call two `tool_call_manifest` frames and two pending
  Actions for one call id, so the client (or Core, for an MCP tool) does the side effect twice. Done when:
  every run is claimed by one worker at a time (the harness's lease or a claim like it, taken under the
  Run's row), the second request answers 409 before a model call, a killed worker's claim expires, and a
  test with two requests proves it on SQLite and MySQL per FR-019, proposed INV-RUN-13 (missing). Verified:
  probe (two requests, with and without a tool call). [done 2026-12-26: `services/run_claim.py`, the completions route; `test_run_execution.py`, `test_mysql_run_claim.py`; M-RUN13-01 to M-RUN13-10; GAP-161 closed]
- [x] T068 HIGH [US11] GAP-162: a tool call can stay in a thread without a result, and every later request
  sends it alone. (a) The owner cancels, or the purge removes, a run that waits for a client's result: the
  next run of the thread sent `assistant` with `tool_calls` and no `tool` message. (b) The research tool
  deadline cancels a delegation: `orchestration/mixins/delegation_mixin.py:1014-1022` cancels the worker
  and re-raises without a tool output, so the synthesis call holds the unanswered call. Coding runs fill
  such holes (`services/coding_condensation.py`, `_whole`); the context of every other run does not
  (`services/message_service.py:326`, legacy truncation). Providers that hold to the OpenAI chat form
  refuse such a history (their refusal was not tested here). Done when: the context of every run answers
  every call (fixed words where none came, as `_whole` does), the delegation records its result on a
  deadline, and tests cover both per FR-022, FR-012 (PI-19) (contradicts). Verified: probe (the cancel and the deadline); read (the purge). [done 2026-12-26: `services/tool_exchanges.py` in the context builder, the stopped
  delegation's result in `delegation_mixin.py`; `test_run_execution.py`; M-PI19-60 to M-PI19-62; GAP-162
  closed. That the legacy truncation may cut an exchange stays GAP-53]
- [x] T069 MEDIUM [US1] GAP-163: a run's settings are accepted and have no effect. Admission drops
  `max_completion_tokens`, `max_prompt_tokens` and `tool_choice` (`services/runs_service.py:360-385`) and
  stores `temperature`, `top_p`, `response_format`, `truncation_strategy`, `parallel_tool_calls` and
  `tool_resources`, which no worker reads: the workers take `temperature` and `top_p` from the Assistant
  (`orchestration/workers/base_workers/qwen_base.py:497-500`) and ask for the model's completion cap, so a
  caller cannot bound what a run costs; a request that names no temperature records 0.7 and 0.9 whatever
  the Assistant says. Done when: each setting is applied or refused with 422 (decide per field), the record
  says what the model was asked with, and the SDK stops sending placeholders (`temperature=1.0`,
  `top_p=1.0`, `tool_choice="none"`) before any of them is honoured per FR-020, proposed INV-RUN-14
  (partial). Verified: probe (admission; a managed Qwen call), read (the other fields). [done 2026-12-27:
  `services/run_settings.py` (apply temperature, top_p, max_completion_tokens and the file search
  stores; refuse the rest; the SDK's fixed values read as not set); the workers, the vLLM client, file
  search and delegation take them from the run; the SDK sends only what its caller sets; INV-RUN-14,
  M-RUN14-01 to M-RUN14-09; `test_run_execution.py`; GAP-163 closed]
- [x] T070 MEDIUM [US2] GAP-164: the buffered reply loses why a run failed. `routers/inference_router.py:733`
  reads `message` or `error` of an error frame, and the engine's frames carry `content` and `code`, so every
  failure of `stream: false` answers 500 `Unknown error`, also a refused credit admission. Done when: the
  buffered answer carries the frame's words and code, with a status that fits (402 for credit), and a test
  drives a failing provider through it per FR-025, INV-RUN-10 (contradicts). Verified: probe. [done
  2026-12-26: `routers/inference_router.py` reads `content` and `code`, 402 for `insufficient_credit`;
  `test_run_execution.py`; M-RUN10-61; GAP-164 closed. The same defect as 007 T031]
- [x] T071 MEDIUM [US12] GAP-165: the research tool deadline can cancel the run instead of closing research.
  `orchestration/engine/orchestrator_core.py:1990-2016` holds an `asyncio.timeout` around a generator that
  yields; when it expires while the consumer is busy (a slow client), `CancelledError` leaves the engine,
  whose close handler cancels the run tree. Done when: the deadline is applied to the tool work alone (not
  across a yield), a test with a slow reader reaches synthesis, and no deadline ends a run as `cancelled`
  per FR-024, proposed INV-RUN-15 (contradicts). Verified: probe. [done 2026-12-27:
  `utilities/deadlines.py::before_deadline` for the tool batch and for the model stream (the same defect
  was in `_provider_deltas`); INV-RUN-15, M-RUN15-01 to M-RUN15-03; `test_run_execution.py`; GAP-165
  closed]
- [x] T072 MEDIUM [US3] GAP-167: `GET /v1/runs/{run_id}/events` never ends for a run that has ended and reads
  the database every half second on the event loop for as long as the client stays
  (`routers/runs_router.py:261-300`): any owner can hold many such streams. Done when: a terminal run gets
  one last event and the stream ends, the reads leave the event loop, and a test proves both per FR-026,
  proposed INV-RUN-16 (missing). Verified: probe (still open after 3 s, six reads). [done 2026-12-26: `routers/runs_router.py::stream_run_events`;
  `test_run_execution.py`; INV-RUN-16 with M-RUN16-01 and M-RUN16-02; GAP-167 closed]
- [x] T073 MEDIUM [US12] GAP-168: a research report is not checked on the Default, Hermes and Llama workers
  (by reading also Ollama, vLLM, NVIDIA, ServiceNow): a supervisor that answered at once, with no
  delegation and an address that nobody read, `completed`. The check is taken only where the worker sets
  `_core_owns_research_output` (`orchestration/engine/orchestrator_core.py:1382`). Done when: every worker
  that can run a research role is judged by the research branch, or such a run is refused in fixed words,
  with a test over every worker per FR-024, proposed INV-RUN-15 (partial). Verified: probe (default,
  hermes, llama; qwen and deepseek fail as they should). [done 2026-12-27: the Default, Hermes, Llama
  and Ollama workers leave a research report to the engine; the engine refuses a deep research
  Assistant on the NVIDIA, ServiceNow and vLLM workers, which run no research; INV-RUN-15 with
  M-RUN15-04 to M-RUN15-07; `test_run_execution.py`; GAP-168 closed]
- [X] T074 LOW [US1] A completed, failed, cancelled or expired run is accepted by `/v1/completions`: the
  stream answers 200 and then breaks off with no frame and no `[DONE]`, and the buffered form raises
  `CancelledError` out of the route (`routers/inference_router.py`; the engine refuses at
  `orchestrator_core.py:822`). Done when: both answer 409 before anything is opened, with a test per FR-019
  (missing). Verified: probe. [done 2026-12-26 with T067: 409 with fixed words before anything is opened]
- [x] T075 LOW [US2] GAP-169: the failure codes are guesses. `utilities/safe_errors.py:203`
  (`terminal_error_code`) reads `max_tokens`, `(length)` or "context window" anywhere in an exception's
  text, so a provider's refusal of a request is reported as `output_limit_exceeded`; `OutputLimitExceeded`,
  `ContextWindowExceeded` and `ProviderConfigError` are raised nowhere, so `provider_config_error` is never
  sent. Done when: each code follows from a typed failure that the client raises and a test per code proves
  it per FR-025 (partial). Verified: probe (substring), read (no raiser). [done 2026-12-27: INV-RUN-17;
  GAP-169 closed; `test_run_execution.py`, `test_inference_accounting.py`, `test_coding_condensation.py`;
  M-RUN17-01 to M-RUN17-06]
- [X] T076 LOW [US12] The managed GPT-OSS worker cannot run deep research: it demands the caller's provider
  key (`orchestration/workers/base_workers/gpt_oss_base.py:241`), which a managed route never has, so the
  run fails before its first model call. Done when: the worker takes the managed credential as the other
  families do, or an Assistant cannot be saved with both, with a test per FR-023 (partial). Verified:
  probe (no model call; Ergo, Kimi and Qwen make theirs). [done 2026-12-27: it takes the managed
  credential under the Run's own admission, as the other families do; `test_run_execution.py`;
  M-RUN15-08]
- [X] T077 LOW [US11] While Core runs a tool of an MCP server the run is `action_required` with a pending
  Action (`orchestration/mixins/consumer_tool_handlers_mixin.py:619-655`), which
  `GET` of the pending actions offers to the client, so a polling client may answer it too. Done when: a
  call that Core executes is not listed as the client's and its result cannot be submitted over HTTP while
  Core runs it per FR-021 (partial). Verified: read. [done 2026-12-27: INV-RUN-18 (the Action is
  `processing` from the start, as a delegation's is; 409 on a write of it and on a tool output for it);
  `test_run_execution.py`; M-RUN18-01 to M-RUN18-04]
- [X] T078 LOW [US3] `GET /v1/runs` and `/v1/threads/{thread_id}/runs` answer `has_more` but take no cursor
  (`routers/runs_router.py:304` and `:380`), so the rest cannot be read. Done when: both take `after` as
  the assistant's list does, scoped to the caller, with a test per FR-026 (missing). Verified: read.
  [done 2026-12-27: both take `after` (a status filter does not refuse its own cursor); INV-RUN-06 says
  so; `test_run_execution.py`; M-RUN06-01 to M-RUN06-04]
- [X] T079 LOW [US12] The thread of every research worker stays for good
  (`orchestration/mixins/delegation_mixin.py:192`), and a supervisor's temporary Assistant stays when its
  run ends away from its engine (cancel while nothing runs it, a killed process). Done when: a daemon or the
  cleanup removes both once their runs have ended and no evidence needs them, per FR-023 (missing).
  Verified: read. [done 2026-12-27: INV-RUN-19; a third pass of the thread purge
  (`services/research_cleanup.py`), 24 hours after the runs ended; `test_run_execution.py`; M-RUN19-01
  to M-RUN19-06]
- [X] T080 LOW [US9] The NVIDIA and ServiceNow workers take web access from `decision_telemetry`
  (`orchestration/workers/base_workers/nvidia_base.py:151`,
  `DEPRECATED_service_now_base.py:153`): web tools are offered in the prompt to an Assistant that did not
  opt in, and each use is refused. Done when: they read `web_access` as the other workers do, with a test
  per INV-AUT-09 of 015 (contradicts). Verified: read. [done
  2026-12-27: they read `web_access`; `test_run_execution.py`; M-AUT09-05, M-AUT09-06]
- [X] T081 LOW [US5] The Ollama call has no read timeout (`clients/ollama_client.py:244`, `timeout=None`): a
  server that stops answering holds the run `in_progress` until its owner cancels it. Done when: the call
  has a read timeout that an operator can set and a silent server fails the run with its reason, per FR-015
  (missing). Verified: read. [done 2026-12-27: `OLLAMA_READ_TIMEOUT_SECONDS` (600 by default, for the
  connect and for each wait for more of the answer); INV-RUN-10 says so; `test_run_execution.py`;
  M-RUN10-70, M-RUN10-71]
- [X] T082 MEDIUM [US3] A cancel that cuts a streamed reply breaks the stream off, so the SDK raises a
  transport error, and a buffered reply gets no answer (GAP-238; found by a run of the whole stack; dev
  at 751d308 behaves the same). Done when: a test cancels a reply in both forms and reads a proper end,
  per FR-027. [done 2026-12-27: INV-RUN-21, `test_run_execution.py`, M-RUN-47 to M-RUN-49]
- [X] T083 LOW [US3] A cancel that cuts a reply leaves an unretrieved "already running" error in Core's
  log: the stream is closed by its collection and by the accounting scope at once (GAP-240; found by a run
  of the whole stack; dev at 751d308 behaves the same). Done when: a test cuts a stream in both closing
  orders and reads no error, per FR-027. [done 2026-12-27: INV-RUN-21, `test_run_execution.py`, M-RUN-50,
  M-RUN-51]

**Checkpoint (2026-12-27)**: the phase is built. When it was written, on 2026-12-26, the catalogue had 17
invariants, 77 test functions and 210 required mutants for this context, and one open gap (GAP-53).

## A managed Run's sampling values (2026-12-29)

- [X] T084 MEDIUM [US1] GAP-243: a Run on a managed model records the Assistant's `temperature` and
  `top_p`, which no call to that model sends (`services/run_settings.py`), and an owner who tunes them
  sees no effect and no refusal. Done when: the Run records what its models are asked with on a managed
  model too (FR-020), either none or the values sent. Verified: found by an end-to-end run of local DEV.
  [done 2026-12-29: the maintainer chose to send the values. A managed model says in the registry
  whether it takes them (`clients/bedrock_models.py::sampling`: GPT-OSS and Qwen; not Kimi or Ergo),
  the workers give the transport what the Run records (`services/run_settings.py::managed_sampling`),
  and the read model writes 1, the model's own default, where a Run records none; INV-RUN-14,
  `test_run_execution.py`, `test_inference_accounting.py`, `test_managed_hold.py`, M-RUN14-12 to
  M-RUN14-21. No live provider call was made: that the models take the values rests on Amazon
  Bedrock's documentation.]

## A reply that opens with a brace (2026-12-29)

- [X] T097 MEDIUM [US9] GAP-244: on the models whose calls are read from text, a reply that begins
  with a brace is taken for a call's arguments (`clients/delta_normalizer.py` and its Rust twin), so a
  reply in JSON reaches nobody and the run fails as empty. Done when: such a reply is streamed, saved
  and completes its run, and a call written bare is still carried out, per FR-028. Verified: found
  while checking another fix in local DEV, and reproduced there with a stand-in model. [done
  2026-12-29: both normalisers stop before a brace that opens a reply and one reader holds the block
  until it shows what it is; INV-RUN-22, `test_run_completion.py`, `test_opening_brace_normalizer.py`,
  M-RUN22-01 to M-RUN22-10. Local DEV with a stand-in model: before, 1 of 9 checks passed; with the
  change, 9 of 9. No live model was asked]

## The log, compared with the code again (2026-12-30)

- [X] T098 LOW [US10] GAP-251: the sandbox's log named a file whose upload failed and gave the failure's own
  words, and nothing said that the API's log has no level below INFO, where libraries write requests and
  answers. INV-RUN-11 and FR-016 say both now. `apps/core/src/api/sandbox/services/shell_session.py` writes the
  session and the class of the failure; `app.py::log_level` takes nothing lower than INFO (001: INV-ARC-12,
  GAP-248). Proved by `test_a_shell_names_every_file_that_it_does_not_return` in `test_sandbox.py` and by
  `test_process_start.py`; M-RUN11-28 (013 tasks T059) [done 2026-12-30]

## One answer to a call (2026-12-30)

- [X] T099 MEDIUM [US11] GAP-257: Core stored every answer to a call of the client's own function
  (`services/message_service.py::submit_tool_output`), and a second program could set an answered call back
  to `processing`, run the function again and replace the result (`services/actions_service.py`). Done when:
  the first answer stays, whoever comes second is told, and a call that was given up without an answer can
  still be taken again, per FR-029. Verified: probe, and two programs at the same moment on a MySQL server.
  [done 2026-12-30: INV-RUN-23; `test_run_execution.py`, `test_mysql_meetings.py`; M-RUN23-01 to M-RUN23-21,
  the last one on MySQL. The write that completes a call now says when: the state had been compared with a
  text that it never has. The SDK's half is 012: T027]

## What a run on Kimi is served (2026-12-30)

- [X] T100 MEDIUM [US8] GAP-175: a run's requests to Kimi named a cache point behind the instructions
  (`orchestration/workers/bedrock/bedrock_kimi.py`), so its host kept those alone and each call paid in full for
  the whole history. Done when: a call of a run on Kimi, and the next run of a chat, begin with all that the one
  before was sent and ask the host for nothing less, per FR-013. Verified: 20 calls to both models (016 research O52),
  which decided 007: T040. [done 2026-12-30: INV-RUN-08 restated; `test_prompt_cache.py`; M-RUN08-21 to M-RUN08-23]

## An answered call does not wait (2026-12-31)

- [X] T121 MEDIUM [US11] A client that handed in its answer and recorded no end left its call among those that wait
  (`services/actions_service.py::get_pending_actions`). Since T099 Core refuses the claim of such a call, so a program
  that asked for the waiting calls was given it again and again, was refused each time, and never came to the next call
  of the run. Done when: a call that has its answer is not handed out, per FR-029. Verified: probe with the SDK's helpers;
  nothing of it was released. [done 2026-12-31: INV-RUN-23 restated; `test_sdk.py`, over Core's own routes; M-RUN23-22.
  The SDK's half is 012: T041]

## A deleted conversation leaves its runs (2026-12-31)

- [X] T101 MEDIUM [US13] GAP-260: the deletion of a thread took its messages, its workspace and its git link,
  and left in its runs the instructions, the metadata and the definitions of the tools, and in their Actions
  what each tool was asked and what it answered. Done when: all of it goes with the conversation, also from
  the runs that worked for it, and what a run was stays, per FR-030. Verified: probe over the routes. [done
  2026-12-31: `services/conversation_cleanup.py`, `threads_service.py::delete_thread`, pass 4 of
  `purge_orphaned_threads.py`; INV-RUN-24, `test_evidence_retention.py`, M-RUN24-01 to M-RUN24-24]
- [X] T102 [US13] Take the thread of a worker that a killed engine left with the conversation that it worked
  for, and before the ledger that alone says whose it is [done 2026-12-31: `left_by_worker`;
  `test_evidence_retention.py`]
- [X] T103 MEDIUM [US13] Let nothing come back into an emptied run and nothing be left beside it: a client's
  write to one is refused, also of a call and of its answer; what the engine or a message brought after the
  deletion goes with the next pass; the thread that only the run leads to goes before the run is empty; and
  a hold is looked for under the lock of the run's row [done 2026-12-31: `conversation_cleanup.py`,
  `run_metadata_policy.py::reject_deleted_conversation`, `actions_service.py`; `test_evidence_retention.py`,
  `test_run_record_locks.py`, and on MySQL, where the end of a call by its client meets the deletion and the
  engine's own end of it, `test_mysql_meetings.py`; M-RUN24-25 to M-RUN24-35] (001: T240)

**Checkpoint (2026-12-31)**: INV-RUN-24 is new and GAP-260 is closed. The context's 29 invariants are proved by
166 test functions, and its 356 mutants are killed; GAP-53 stays open by decision. No table changed.

## A call in the form of its model's family (2027-01-01)

- [X] T122 MEDIUM [US9] GAP-268: of the forms in which model families write a tool call Core read one, JSON between
  Qwen's tags (`clients/delta_normalizer.py`). The calls of the other families were lost or shown to the client, and one
  worker read a part of DeepSeek's form after the reply (`deepseek_base.py`). Done when: every worker that reads a text
  and the compatible route carry out the calls of each family, and show nothing of them, per FR-031. Verified: the forms
  were compared with the parsers that the model servers publish, and 60,000 random texts of whole, broken and mixed forms
  were read by the compiled reader and the one in Python, at once, sign by sign and in pieces, with one result. No live
  model was asked. [done 2027-01-01: `clients/native_tool_calls.py` is new, the machine in
  `rust/delta_normalizer` stops in front of a form that others read, `dsml_tool_calls.py` and its one worker's
  way are gone; `tool_arguments.py::shown_functions` keeps what each function declares; INV-RUN-25, INV-RUN-22 and
  INV-COD-39 restated; `test_native_tool_calls.py` here and in `apps/core/tests/unit`, `test_coding_reply_ends.py`,
  `test_openai_compat.py`; M-RUN25-01 to M-RUN25-79, 16 mutants of the readers moved, M-COD39-54 and M-COD39-56 dropped. CI builds the
  compiled reader now and runs Core's tests over it, which had been left out there] (001: T245)

## DeepSeek's own API (2027-01-01)

- [X] T123 MEDIUM [US14] Serve the models of DeepSeek's own API to an owner with a key of their own, per FR-032. Core had
  refused them since T066, because the path that was written for them could not be built. Done when: a chat, a run with
  functions and a coding run on `deepseek-ai/deepseek-flash` and `deepseek-ai/deepseek-v4-pro` go the engine's way, and a
  second run of the same thread is not refused by the API for a reply whose reasoning is missing. Verified: against a
  stand-in that refuses what DeepSeek documents that it refuses, the whole way from the message's route to the ledger
  of calls. No live model was asked: nobody gave a key for it. [done 2027-01-01: `clients/deepseek_models.py`,
  `services/reply_reasoning.py`, `orchestration/workers/deepseek/deepseek_native.py` and its handler are new, the three
  files of the old path are gone, and no requirement was added; GAP-269 closed on the way, for every worker; INV-RUN-26
  is new, PI-13, INV-RUN-17 and INV-INF-22 restated; 21 test functions in `test_deepseek_provider.py`, one in
  `test_coding_reply_ends.py`; M-RUN26-01 to
  M-RUN26-49, eight older mutants moved, M-ARC03-18 dropped with its file] (001: T246)

## A managed reply at its limit (2027-01-01)

- [X] T124 MEDIUM [US2] GAP-274: an ordinary run on a managed Kimi, Qwen or GPT-OSS model whose reply reached its limit of
  output tokens showed the reply and then failed as an internal error, and the thread lost the reply; one that was cut
  off in a call failed with the same words. Done when: the limit ends the run with the words that it has on every
  model, and a call that it cut off says `output_limit_exceeded`, per FR-025. Found when the inference reference was held against the code (007: T045). No live
  model was asked. [done 2027-01-01: `orchestration/mixins/streaming_mixin.py`; INV-RUN-17 and INV-COD-11
  restated; `test_inference_docs.py`; M-RUN17-07, M-RUN26-35 re-anchored] (001: T255)

## What a request for a run has to carry (2027-01-01)

- [X] T125 LOW [US1] A request for a run was refused with 422 without an `id`, a `created_at` and an `expires_at`, which
  the server replaces by its own (FR-002). Done when: a request needs neither, and one that carries them goes on as
  before. Found when the examples of the API reference were played (001: T256). [done 2027-01-01:
  `schemas/runs_schema.py` of the common package, `tests/test_run_create_schema.py` there; the SDK still sends them, for
  servers of an earlier release] (001: T256)

## What another model read in the calls of a model's text (2027-01-01)

- [X] T126 MEDIUM [US9] Before the change was proposed, a reader on another model held T122 and T123 against their code. What
  it found, each reproduced first: a call that a reply shows in an indented block of code was carried out; one that came as
  data and stood in the text without its last mark was carried out twice; seven workers that read their model's stream
  themselves saw a cancel only with the next word of its server, although GAP-269 was closed for every worker; a mark
  with a full stop behind it was taken for a call that broke off; a long line took a time that grew with the square of its
  length; and a few hundred marks in a row ended the run. Done when: FR-031 and FR-032 hold for each of them.
  [done 2027-01-01: `clients/native_tool_calls.py`, `clients/delta_normalizer.py` and the seven workers of
  `orchestration/workers/base_workers`; no gap registered, nothing of it was released; 4 test functions in
  `test_native_tool_calls.py`, one in `test_coding_reply_ends.py`; M-RUN25-80 to -94, M-RUN26-50 to -56]
- [X] T127 MEDIUM [US9] The same reader held the repairs of T126 against their code. They went too far: a call that a
  model indents under its words, as Markdown's next line of them, or writes at the end of the last line of an indented
  example, was shown and not made; a line that begins with the name of `<pre>` in words, or an indented example of a
  fence, lost every later call of its reply; and the words of a reply that a cancel ended were kept or lost by whether
  its server spoke again. Done when: FR-031 and FR-032 hold for each of them as they say now. [done 2027-01-01:
  `clients/native_tool_calls.py`, `utilities/deadlines.py` and the seven workers; nothing of it was released; 14 texts
  more in two tests of `test_native_tool_calls.py`, the one of `test_coding_reply_ends.py` extended;
  M-RUN25-95 to -106, M-RUN26-57 to -64, 14 mutants moved]
- [X] T128 MEDIUM GAP-275: the same reader, a last time. A reply that a cancel cut ended with an error frame on the seven
  workers that keep its words, also in the releases so far: they write `completed` behind the words, the run refuses it,
  and the engine told the refusal as a failure. The default worker's native mode ended such a stream without the word
  `cancelled`. Done when: FR-027 holds on every worker, and a failure is still told where the run's status can't be
  read. [done 2027-01-01: `orchestrator_core.py::_was_cancelled`; INV-RUN-21 restated; the test of GAP-269 in
  `test_coding_reply_ends.py` reads the end of the reply on every worker, one test new in `test_error_text.py`;
  M-RUN-52 to -55]
- [X] T129 LOW [US9] Of several calls that a model indents under its words only the first was made, and the next was shown.
  Done when: each of several is made, in the same lines or right behind one another, and an example in an indented block
  stays one. [done 2027-01-01: `clients/native_tool_calls.py`, `clients/delta_normalizer.py`; nothing of it was
  released; 12 cases in one test new in `test_native_tool_calls.py`; M-RUN25-107 to -111, M-RUN25-04 re-anchored]
