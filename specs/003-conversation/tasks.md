# Tasks: Conversation

**Input**: Design documents from `/specs/003-conversation/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The baseline planned each fix for a
legacy repository, because AGENTS.md forbade edits under `apps/` until the cutover. The cutover
is done and the legacy repositories are archived: the maintainer had the critical fix (T008) made
in `apps/core` here on 2026-12-11 and the other gaps and the side finding (T009 to T013) on
2026-12-12, each with its regression tests, required mutants and a closed entry in
`tests/invariants/invariants.yaml`. The later phases hold what the convergence passes found. The
same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under the
id given as "001: Tnnn".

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
- [X] T009 [P] [US1] GAP-02 (high): derive the user from the API key in `list_user_threads` and `list_user_thread_records` instead of the path [done in `apps/core`, 2026-12-12: `_own_user_id` in `threads_router.py`, a path user id that is not the key's answers 404, M-CNV-15 to M-CNV-17] (001: T027)
- [X] T010 [P] [US3] GAP-03 (high): set `sender_id` from the principal for user messages in `MessageService.create_message`, then re-check that erasure's deletion by `sender_id` reaches exactly the erased user's messages [done in `apps/core`, 2026-12-12: `create_message` and the HTTP path of `save_assistant_message_chunk` record the caller, M-CNV-18 and M-CNV-19; erasure re-checked by reading `account_erasure.py`: it deletes by `sender_id == user_id`, so a body can no longer put another tenant's messages in its reach] (001: T028)
- [X] T011 [P] [US2] GAP-11 (medium): assign a new metadata dict (or flag it modified) in `ThreadService.update_thread` [done in `apps/core`, 2026-12-12: M-CNV-20] (001: T033)
- [X] T012 [P] [US2] GAP-12 (low): populate `owner_id` in `_create_thread_read_detailed` [done in `apps/core`, 2026-12-12: M-CNV-21] (001: T034)
- [X] T013 [P] Side finding: make `ThreadService.create_thread` accept `participant_ids=None` [done in `apps/core`, 2026-12-12: a thread created without participants holds its creator alone, M-CNV-22] (part of 001: T044)

**Checkpoint (2026-12-11)**: GAP-01 closed. INV-CNV-02 is enforced; its former strict
expected failure is a regression test (also for threads created before `owner_id`), and
M-CNV-12 to M-CNV-14 reopen it and are killed. 14 of 14 conversation mutants killed.

**Checkpoint (2026-12-12)**: GAP-02, GAP-03, GAP-11 and GAP-12 closed, so all 5 conversation gaps
are closed. INV-CNV-01, INV-CNV-03 and INV-CNV-07 are enforced; their former strict expected
failures are regression tests, and M-CNV-15 to M-CNV-22 reopen them and are killed. 22 of 22
conversation mutants killed. The one conversation-side rule left open is the platform-wide
GAP-10: thread and message routes still answer 403 for foreign ids.

## Dependencies and execution order

- Phase 1 is complete.
- T008 to T013 are independent. T008 had to answer 404, not 403, so that it did not widen
  GAP-10 (closed on 2026-12-12; the platform-wide task is in
  [002 tasks](../002-identity-access/tasks.md)).
- T010 should land before any erasure change, because erasure relies on `sender_id`.

## Phase 3: Convergence

- [X] T014 Update the Performance Goals in `plan.md` to the 14 required conversation mutants per plan: performance goals (partial)
- [X] T015 Update the kill-list line of the source tree in `plan.md` to M-CNV-01 to M-CNV-14 per plan: project structure (partial)
- [X] T016 Record the Core unit tests added with T008 (`apps/core/tests/unit/test_thread_read_authorisation.py`) in the source tree of `plan.md`, with the reason they exist, per plan: project structure (unrequested)

## Phase 4: Convergence

- [X] T017 Put the baseline sentence of the Summary in `plan.md` in the past tense (it says four invariants are only partly kept; three are since GAP-01 closed) per plan: summary (contradicts)

## Phase 5: Convergence

- [X] T018 CRITICAL (Constitution III): store the `meta_data` a client sends when it creates a thread in `ThreadService.create_thread` (it writes `{}` and still answers 200), with a regression test in `tests/invariants/test_conversation.py`, a Core unit test and a required mutant, per FR-001 and Constitution III (contradicts) [done in `apps/core`, 2026-12-12: `create_thread` stores a copy of the metadata it is given, M-CNV-23]
- [X] T019 CRITICAL (Constitution III): apply the `participant_ids` a client sends to `PUT /v1/threads/{id}` in `ThreadService.update_thread` (it sets a stray attribute and answers 200): the owner's list replaces the participants, the owner always stays one, an unknown id answers 400 as at creation, and `None` leaves them as they are; with regression tests, Core unit tests and required mutants, per FR-001 and Constitution III (contradicts) [done in `apps/core`, 2026-12-12: `_resolve_participants`, shared by creation and update (a repeated id now counts once at creation too), M-CNV-24 to M-CNV-26]
- [X] T020 Remove the catch-all `setattr` loop from `ThreadService.update_thread`, so that only `meta_data`, `tool_resources` and `participant_ids` are applied and a field added to `ThreadUpdate` later cannot rewrite `owner_id`, per FR-001 (unrequested) [done in `apps/core`, 2026-12-12: the loop is gone, M-CNV-27 puts it back]
- [X] T021 Attribute a tool output submitted over HTTP (`MessageService.submit_tool_output`, `POST /v1/messages/tools`) to the authenticated principal like every other message that arrives over HTTP, with a regression test and a required mutant, per FR-007 (partial) [done in `apps/core`, 2026-12-12: `submit_tool_output` records the caller, the trusted internal path is unchanged, M-CNV-28]
- [X] T022 Add the reserved-metadata and run-engine proofs to User Story 3's Independent Test selection in `spec.md` (`-k "message or attachments"` skips both), per US3 Independent Test (partial) [done: the selection now also names `reserved`, `run_engine` and `tool_output`, and User Story 2's names the three new thread tests]
- [X] T023 Bring the artifacts in line with T018 to T021: INV-CNV-01 and INV-CNV-07 (rule text and code lists) in `tests/invariants/invariants.yaml`, the new mutants in `mutation/kill_list.yaml`, the re-rendered contracts, the counts in `spec.md`, `plan.md`, `data-model.md` and `tasks.md`, the 001 gap report and its "Other observations", per plan: project structure (partial)

**Checkpoint (2026-12-12, second and third pass)**: converge found five defects the baseline had
not catalogued (creation metadata dropped, participant lists dropped, a catch-all field writer, a
tool output without an author, a create route that turned a refused participant list into a 500)
and they are fixed. INV-CNV-01 and INV-CNV-07 now also cover them; 20 test functions prove the 9
invariants and 29 of 29 conversation mutants are killed (M-CNV-23 to M-CNV-29 are new). The one
conversation-side rule still open is the platform-wide GAP-10.

## Phase 6: Convergence

- [X] T024 Let `POST /v1/threads` (`create_thread` in `routers/threads_router.py`) answer the service's refusals as they are, 400 for an unknown participant and 404 for an unknown creator, instead of turning every `HTTPException` into a 500 "Failed to create thread", with a route-level regression test in `tests/invariants/test_conversation.py`, a Core unit test and a required mutant, per spec: Edge Cases and FR-001 (partial) [done in `apps/core`, 2026-12-12: the create route re-raises the service's `HTTPException` and still hides any other failure behind the fixed 500, M-CNV-29]
- [X] T025 Bring the artifacts in line with T024: the new mutant in `mutation/kill_list.yaml` and the re-rendered contracts, the creation edge case in `spec.md`, the counts in `spec.md`, `plan.md`, `tasks.md` and the 001 documents, and the gap report's "Other observations", per plan: project structure (partial)

**Checkpoint (2026-12-12, non-disclosure)**: GAP-10 of 002 is closed, so the thread and message
rules are kept for strangers too: `test_only_the_thread_owner_changes_or_deletes_a_thread` and
`test_messages_are_read_and_written_only_by_the_thread_owner` now carry INV-IAM-08 and compare a
stranger's answer with a missing id's, word for word, while a participant is told 403. M-IAM-29 to
M-IAM-33 (identity mutants) guard the thread and message checks, and M-CNV-01, M-CNV-04, M-CNV-05
and M-CNV-14 were rewritten against the moved lines. The counts of this context are unchanged: 9
invariants proved by 20 test functions and 29 required mutants.

## Phase 7: The workspace's repository goes with its thread (spec 016, phase 2c)

- [X] T026 Record that deleting a thread deletes its workspace's repository binding, in the same transaction and by a foreign key that cascades; the rules are INV-COD-04 and INV-COD-22 in the context `coding`, and M-COD04-11 removes both layers together (016: T062) [done 2026-12-19]

## Phase 8: A coding Run's summaries are messages of its thread (spec 016, phase 3)

- [X] T027 Record that a coding Run's summary is a `user` message of its thread, written by the engine with its ledger event in one transaction and carrying the reserved metadata key `condensation`, which `create_message` and `submit_tool_output_internal` refuse with 422 before anything is stored; the rule is INV-COD-13 in the context `coding`, proved in `tests/invariants/test_coding_condensation.py` (016: T040) [done 2026-12-19]

## Phase 9: The owner's messages to a working coding Run (spec 016, T079)

- [X] T028 Record that the owner's messages that a working coding Run takes in are `user` messages of its thread, written by the engine at a turn boundary with the Run's id and the metadata key `coding_steering`; a client's message never carries a Run's id, so it is never taken for one, and the condensation never takes one for the Run's task or request; the rule is PI-20 in the context `coding`, proved in `tests/invariants/test_coding_agent.py` (016: T079) [done 2026-12-20]

## Phase 10: Two requests to delete one thread

- [X] T029 [US1] GAP-78 (medium, this context's part): the second of two requests to delete one thread found it, waited while the first deleted it and answered a plain 500; `delete_thread` locks the thread's row before it looks at it, so the second answers 404 like any other request for a missing thread. Proved in `tests/invariants/test_mysql_meetings.py` (2 test functions of 4 cases: the deletion beside the same request, a new run, the cancel of its run and the deletion of another thread) with the required mutant M-CNV-30, which needs the server [done in `apps/core`, 2026-12-22] (001: T146)

**Checkpoint (2026-12-22)**: 9 invariants proved by 22 test functions and 30 of 30 conversation
mutants killed; no gap open.

## Phase 11: The copy of a thread that Redis holds

- [X] T030 MEDIUM [US3] GAP-89: a message that was written after the thread's copy in Redis had expired began a new copy, so the model was sent that one message as the whole conversation, and went on so until a Run of the thread used a tool. Both writers now append only to a copy that is there (`RPUSHX`), and the read that finds none loads the thread; the copy still holds at most two hundred messages and now loses its oldest fifty at a time instead of one with each new one, so a Run's context begins like the one before (INV-RUN-08 of [005](../005-run-execution/spec.md)). Catalogue INV-CNV-10 under Thread, prove it in `tests/invariants/test_prompt_cache.py` (3 test functions of 8 cases: a chat after a pause through the real worker, each writer over each kind of client, a long thread) and require M-CNV10-01 to M-CNV10-06 [done in `apps/core`, 2026-12-23: `cache/message_cache.py`, `routers/messages_router.py`; the pause was also played on a real Redis server, where the code before the change sends the new message alone] (016: T114; 001: T152)

**Checkpoint (2026-12-23)**: 10 invariants proved by 25 test functions and 36 of 36 conversation
mutants killed; no gap open.

## Phase 12: A reply and a fault of the store that passes

- [X] T031 HIGH [US3] A reply that the engine could not write was lost, though the model had been paid for it: one dropped connection or a restarting database was enough. The write is made again, at most twice more (after 0.5 and 2 seconds), under the same id, so that a write of which only the answer was lost is not made a second time; a fault that lasts, or any other, is reported as before and nothing of the reply is released. A caller over HTTP is told at once. Catalogue INV-CNV-11, proved by 4 test functions of 8 cases in `tests/invariants/test_conversation.py` and 1 on a whole Run in `test_coding_model_calls.py`, with the required mutants M-CNV-31 to M-CNV-35 [done in `apps/core`, 2026-12-24]

**Checkpoint (2026-12-24)**: 11 invariants proved by 30 test functions and 41 of 41 conversation
mutants killed; no gap open.

## Phase 13: Convergence (2026-12-26)

From dev at e0e16e4. The GAP ids and `INV-CNV-12`, `INV-CNV-13` are proposals: the task that
names one also registers it (`tests/invariants/gaps.yaml`, `invariants.yaml`, the gap report),
with its test and required mutant. Each finding was reproduced on a SQLite database through the
production services or routes unless the task says "by reading". Paths are under
`apps/core/src/api/entities_api/`. The participants' profiles (GAP-154), the erasure fence
(GAP-157) and what an erasure keeps (GAP-159) are [002](../002-identity-access/tasks.md)'s T031,
T026 and T025.

- [X] T032 HIGH [US3] GAP-153, FR-012, INV-CNV-10: a deleted message is still sent to the model. `delete_message` removes the row and leaves the thread's copy in Redis (`services/message_service.py:1140-1146`, route `routers/messages_router.py:213`); a Run's first call reads the copy (`orchestration/mixins/context_mixin.py:956-958`) and every later append renews its hour, so a password that the owner deleted goes on reaching the provider. Done when: after the DELETE answers, no Run's context holds the message, also when a load of the copy was under way while it was deleted or Redis could not be reached; a test in `tests/invariants/test_prompt_cache.py` and a required mutant that removes the invalidation. [done in `apps/core`, 2026-12-26: GAP-153, `forget_deleted_sync` in `cache/message_cache.py` (a five-minute fence, then the copy goes), 503 and nothing deleted when Redis cannot be reached; M-CNV10-07, M-CNV10-08]
- [X] T033 HIGH [US2] GAP-151, FR-013, INV-CNV-01: when the owner of a shared thread is erased, every participant becomes its owner. The foreign key empties `owner_id` and the back-fill fallback admits any participant (`services/threads_service.py:60-65`), so a participant changes its metadata and participants, deletes it and, by reading, admits Runs on it (`services/runs_service.py:220`), which send the history that was kept to a model. Done when: a thread without an owner is changed, deleted and run on by nobody, participants keep their read, rows from before `owner_id` are back-filled by a migration before the fallback goes, and a test that erases the owner of a shared thread holds it with a required mutant that restores the fallback. Decide with [002](../002-identity-access/tasks.md) T025. [done in `apps/core`, 2026-12-26: GAP-151, the participant fallback is gone and migration 5c2e9a1f7b34 back-fills `owner_id` where it is certain (none where an account was ever erased); M-CNV01-01]
- [X] T034 HIGH [US3] GAP-155, FR-014: `messages.thread_id` has no index, in the ORM (`packages/orm/src/projectdavid_orm/projectdavid_orm/models.py:414`) or the migrations. Every history read, thread delete and formatted list reads the whole table, and `.../records` does it once per thread of the user (`services/threads_service.py:183-200`); on SQLite the plans say `SCAN messages`. In MySQL a delete without an index also locks every row it reads, so one tenant's thread delete can hold up every tenant's writes (by reading; no server here). Done when: an index on (`thread_id`, `sequence_no`) is in the model and a migration that does not block writes, the plans of the three statements use it on a MySQL server, and a test (proposed INV-CNV-12) with a required mutant fails without it. [done 2026-12-26: GAP-155 and INV-CNV-12, `ix_messages_thread_sequence` in the model and migration 8d41b6c0f2a9 (MySQL: ALGORITHM=INPLACE, LOCK=NONE), proved on SQLite and MySQL 8; M-CNV12-01]
- [X] T035 MEDIUM [US3] GAP-156, FR-015: `POST /v1/messages/assistant` answers 200 and drops `meta_data`, `tool_call_id`, `tool_id` and `attachments`, and takes every call as the last chunk (`routers/messages_router.py:172-196`, `services/message_service.py:1038-1050`). Done when: each field is stored (attachments checked as FR-005 says, reserved metadata keys refused as INV-CNV-06 says) or refused with 422, the schema and SDK follow, and a test (proposed INV-CNV-13) with a required mutant holds it. [done 2026-12-26: GAP-156 and INV-CNV-13; the route stores `meta_data`, `attachments`, `tool_id` and `tool_call_id` under the message route's checks. `is_last_chunk` stays ignored: each call stores one complete message, and refusing `false` would break the SDK's default.]
- [X] T036 MEDIUM [US3] the three message writes are `async` handlers that call the database on the event loop (`routers/messages_router.py:42, 71, 172`; by reading), so one write that waits for a lock stops every request and stream of the one API process. Done when: they run their database work off the loop, as the other routes do, and a test shows another request served while a write waits. [done 2026-12-26: the three writes run through `run_tracked_sync`; `apps/core/tests/unit/test_message_write_routes.py`]
- [X] T037 LOW [US3] `MessageCreate.content` allows a list of parts, the column is text, and a list answers 500 "Failed to create message" (`services/message_service.py:759-810`). Done when: it answers 422 on all three message routes and the schema says what is accepted, or the parts are stored. [done 2026-12-26: a list answers 422 on all three routes (INV-CNV-13)]
- [X] T038 LOW [US3] `limit` of the message list has no bounds (1,000,000 is accepted; a negative value reaches the SQL), and `formatted_messages` and the thread lists are unbounded (`routers/messages_router.py:122-126`, `services/message_service.py:837`, `services/threads_service.py:190-215`; all but the large value by reading). Done when: `limit` is held between 1 and a stated maximum (422 outside), a cursor names the rest, and the other lists are paged. [done 2026-12-26: messages 1 to 1000 (default 20) with `after`; thread lists newest first, up to 10000 (the default) with `after`; formatted messages the newest page up to 10000; `apps/core/tests/unit/test_list_pages.py`]
- [X] T039 LOW [US4] FR-016 (2026-12-26, `apps/core/tests/unit/test_scratchpad_limits.py`): the content holds 100 000 characters, an entry 20 000 and the ledger 500 entries, and a thread's deletion removes its keys. Before: scratchpad content and entries have no size limit, so one user can fill the Redis that all share (`packages/common/src/projectdavid_common/schemas/scratchpads_schema.py:76-90`, `cache/scratchpad_cache.py`), and deleting a thread leaves the keys of its scratchpad until they expire (`services/threads_service.py:132-181`); by reading. Done when: stated limits answer 422 past them, and the thread's deletion purges the keys (also the thread-keyed notebook).
- [X] T040 LOW [US2] `PUT /v1/threads/{id}` writes the whole body, the tenant's metadata included, to the log at INFO (`services/threads_service.py:242`; by reading). Done when: only the thread's id and the names of the changed fields are logged, and a log test holds it. [done 2026-12-26: `apps/core/tests/unit/test_thread_update_logging.py`]

**Checkpoint (2026-12-26)**: 13 catalogued invariants, all kept; GAP-151, GAP-153, GAP-155 and
GAP-156 closed.

## Phase 14: Whose list a thread stands in (2026-12-29)

- [X] T041 MEDIUM [US1] FR-018, INV-CNV-14: a user's thread list holds the user's own threads, and those the user takes part in only for a caller that sends `include_shared=true`; the SDK's `list_threads` and `list_thread_records` take the same option [done 2026-12-29: `services/threads_service.py::_listed`; M-CNV14-01 to M-CNV14-04]
