# Tasks: Identity and access

**Input**: Design documents from `/specs/002-identity-access/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The fixes landed in this monorepo (the
cutover is done and the legacy repositories are archived), each with regression tests in
`tests/invariants`, required mutants in `mutation/kill_list.yaml` and a closed entry for its gap
in `tests/invariants/invariants.yaml`. Phase 3 holds what the first convergence pass after
GAP-10 found: count wording, a list of 403s that stay, this paragraph and the soundness of the
`answer()` helper. The same work is ordered across contexts in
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

## Phase 3: Convergence

- [X] T010 State in SC-001 of `spec.md` and in the Summary of `plan.md` that 28 test functions prove the context's invariants (19 in `test_iam.py` and 9 proofs of INV-IAM-08 in `test_conversation.py`, `test_runs.py`, `test_assistants.py` and `test_knowledge.py`), the number that the generated contract gives, per SC-001 (partial)
- [X] T011 Name the API key routes next to the users routes in the 403s that stay on purpose, because `verify_user_access` in `api_key_router.py` also refuses another user's id with 403 before any user is looked up: the edge case in `spec.md` and decision D5 in `specs/001-platform-baseline/research.md`, per Edge Cases and INV-IAM-08 (partial)
- [X] T012 Replace the Organization paragraph at the top of this file, which says that AGENTS.md forbids edits under `apps/` and `packages/` and that fixes land in a legacy repository, with the way GAP-05 and GAP-10 were really closed (in this monorepo, by pull request into `dev`), per Phase 2 (stale)
- [X] T013 Make `answer()` in `tests/invariants/invariant_support.py` blank the longest asked id first and skip empty ids, so that an id that contains another cannot leave a fragment of itself in a text and an empty id cannot rewrite the text; prove it with a test of the helper and keep the 45 identity mutants killed, per SC-001 and INV-IAM-08 (partial)

**Checkpoint (2026-12-12, first convergence pass after GAP-10)**: T010 to T013 are done and
nothing else was found. The documents now say what the generated contract says, 28 test
functions for the context (19 in `test_iam.py` and 9 proofs of INV-IAM-08 in the files of the
other contexts), the API key routes join the users routes among the 403s that stay on purpose,
the Organization paragraph says that the fixes landed in this monorepo, and `answer()` blanks the
longest asked id first and skips an empty one (proved by
`test_answer_blanks_the_longest_asked_id_first_and_ignores_empty_ones` in `test_harness.py`, which
failed on the old helper). Six scratch mutants of the INV-IAM-08 code were all killed by its
proofs: a participant not counted as a reader, a participant told 404 on a message, a participant
allowed to read a message, a shared user told 404 when configuring a tool server, an inference
route that no longer compares the run's owner, and run admission through the reader check. The
erasure lock order (INV-IAM-04, PI-02) stays reviewed, not proved, until the MySQL harness of
001 T043 exists.

## Phase 4: The key of the OpenAI-compatible routes (spec 016, phase 1)

- [X] T014 [US1] Catalogue INV-IAM-10 (a bearer key only on the OpenAI-compatible routes, through the one key check; the same key in both headers; one fixed answer for every refused key; a read-only key lists models and gets no completion), prove it in `tests/invariants/test_openai_compat.py` (3 test functions) and add the required mutants M-IAM10-01 to M-IAM10-04 [done 2026-12-17: `presented_key` and `authenticate` in `routers/openai_compat_router.py` call `get_api_key`, which is unchanged] (016: T007, T015)

**Checkpoint (2026-12-17)**: 11 invariants proved by 33 test functions, 49 of 49 identity mutants
killed, no gap open.

## Phase 5: Erasure and the calls that outlive their request (from the review of spec 016, phase 1)

- [X] T015 [US2] GAP-50 (medium): erasure deletes nothing while an inference call admitted before the quarantine has not ended; catalogue PI-18 (context `identity`, spans identity and accounting), restate INV-IAM-04 (the end of admitted work is not new work), prove them in `tests/invariants/test_inference_accounting.py` (1 test function) and `tests/invariants/test_openai_compat.py` (2), and add the required mutants M-PI18-01 to M-PI18-07 [done in `apps/core`, 2026-12-18: `require_inference_drain` in `services/inference_usage_service.py`, called by `erase_user` under the user's row lock; `_admit_end` for the terminal observation and the recovery; `RequestActivityRegistry.retain_account`, held by `_ManagedCall` until its task ends; the operator command `daemons/recover_inference_attempts.py`] (001: T092; 007: T010; 016: T052)

**Checkpoint (2026-12-18)**: 12 invariants proved by 36 test functions, 56 of 56 identity mutants
killed, GAP-50 closed, no gap open. That the drain and a late end exclude each other under MySQL's
row locks stays reviewed, not proved, until the harness of 001 T043 exists.

## Phase 6: Erasure and the coding agent's git (spec 016, phase 2c)

- [X] T016 Record what erasure does to the coding agent's git: the quarantine closes the git sockets of the owner's coding sessions, which revokes their tokens, and the later step deletes the owner's linked GitHub account and their workspaces' repository bindings before the threads; the rules are INV-COD-22 and INV-COD-23 in the context `coding` (016: T062, T068) [done 2026-12-19]

## Phase 7: Erasure and the coding agent's steering (spec 016, T079)

- [X] T017 Record what erasure does to the coding agent's steering: an owner under erasure sends a coding Run no message, and the later step removes the messages that still wait for the owner's Runs with the owner's other cached keys; the rule is PI-20 in the context `coding`, which spans this context, proved by `test_an_owners_erasure_removes_the_messages_that_wait_for_their_runs` with its mutants; this context gains no invariant (016: T079) [done 2026-12-20]

## Phase 8: Erasure and the coding agent's Runs that keep running (spec 016, T080)

- [X] T018 Record what erasure does to the coding agent's Runs that keep running when their stream closes: the Run's attempt runs in a task that counts its owner as active (`request_activity.create_account_task`), so the erasure is not finished while it runs, and the later step removes the buffers of the owner's Runs' frames with the owner's other cached keys; the rule is PI-21 in the context `coding`, which spans this context, proved by `test_an_owners_erasure_removes_the_buffers_of_their_runs` with its mutants; this context gains no invariant (016: T080) [done 2026-12-20]

## Phase 9: Erasure and the coding agent's network credentials (spec 016, T047)

- [X] T019 Record what erasure does to the coding agent's network credentials: the quarantine has the egress proxy forget the owner's credentials in every live session (`coding_credentials.forget_owner_later`, started by `begin_erasure` beside the git sockets' closing and never waited for), an owner under erasure stores no new credential (`require_mutable_user`, 409), and the later step deletes the owner's rows of the credentials table with their other credentials (`_erase_owned_credentials`); the rule is INV-COD-29 in the context `coding`, which spans this context, proved by `test_an_erased_account_loses_its_rows_and_the_proxy_forgets_its_credentials` and `test_an_account_that_is_being_erased_stores_nothing_more` with their mutants; this context gains no invariant (016: T047) [done 2026-12-20]

## Phase 10: Erasure and the egress proxy's cache (spec 016, T083)

- [X] T020 Record what erasure does to the egress proxy's cache of anonymous downloads: the `forget` that the quarantine sends for the owner's network credentials (`coding_credentials.forget_owner_later`, started by `begin_erasure` and never waited for) also drops every answer that the cache kept for the owner (`EgressCache.forget`, called by the proxy's `_forget` when the request names no host), and the cache, being memory alone, leaves nothing for the later step to delete; the rule is INV-COD-31 in the context `coding`, which spans this context, proved by `test_a_forget_of_an_owner_drops_the_answers_kept_for_that_owner_and_one_for_a_host_none` with its mutants; this context gains no invariant (016: T083) [done 2026-12-20]

## Phase 11: The check of a key, and the requests that meet on MySQL

- [X] T021 [US1] GAP-77 (medium): while Core computed the hash of a key, it served no other request and no stream; catalogue INV-IAM-11 (nothing in the check of a key that waits or computes runs on the event loop, and a burst of checks takes neither the threads nor the connections of the rest), prove it in `tests/invariants/test_iam.py` (4 test functions of 7 cases) and add the required mutants M-IAM11-01 to M-IAM11-06 [done in `apps/core`, 2026-12-22: `get_api_key` in `dependencies.py` hands `_check_api_key` to a worker thread behind a limiter of its own; the same answers for every key] (001: T145)
- [X] T022 [US1] [US2] GAP-78 (medium): on MySQL one of two accounts that an application asks for with a key, one of two erasures, and a key's revocation or the erasure that it met failed with a plain 500; prove the order in `tests/invariants/test_mysql_meetings.py` (9 test functions of this context: accounts asked for, keys issued and revoked, erasures beside each of them, beside each other and beside the end of a model call) and add the required mutants M-IAM-44, M-IAM-45, M-PI02-03, M-PI02-04 and M-PI18-08, which need the server [done in `apps/core`, 2026-12-22: `ensure_user_api_key` and `begin_erasure` ask for READ COMMITTED first, `revoke_key` locks the owner's row first] (001: T043, T146)

**Checkpoint (2026-12-22)**: 13 invariants proved by 51 test functions, 67 of 67 identity mutants
killed, GAP-77 and GAP-78 closed, no gap open. The erasure lock order (INV-IAM-04, PI-02) and the
drain beside a late end (PI-18), which the checkpoints above left reviewed, are proved on MySQL.

## Phase 12: The service's own key (spec 016, T111)

- [X] T023 [US1] GAP-83 (medium, this context's part): the sandbox service presents the service's own key for every command of a coding Run, and Core computed its hash each time, a fifth of a second of a processor; catalogue INV-IAM-12 (the hash of that one key is computed once and again after the key or its hash was replaced, nothing of any other key is kept, and the row of every key is read at every request), prove it in `tests/invariants/test_iam.py` (3 test functions of 6 cases) and add the required mutants M-IAM12-01 to M-IAM12-08 [done in `apps/core`, 2026-12-23: `_is_key_of` in `dependencies.py`, called by `_check_api_key`; the same answers for every key] (001: T150; 016: T111)

**Checkpoint (2026-12-23)**: 14 invariants proved by 54 test functions, 75 of 75 identity mutants
killed, GAP-83 closed, no gap open.

## Phase 13: Convergence (2026-12-26)

From dev at e0e16e4. The GAP ids and `INV-IAM-13` to `INV-IAM-16` are proposals: the task that
names one also registers it (`tests/invariants/gaps.yaml`, `invariants.yaml`, the gap report),
with its test and required mutant. Each finding was reproduced on a SQLite database through the
production services or routes unless the task says "by reading". Paths are under
`apps/core/src/api/entities_api/`.

- [X] T024 HIGH [US2] GAP-150, FR-019: an erasure can be stopped for good. An owner shares an assistant, the other user runs it on their own thread and the owner removes the share; the assistant now counts as the owner's alone, the other user's Run blocks the completion with 409 (`services/account_erasure.py:384-404`), the owner's keys are already revoked, no route deletes a Run and the administrator may not delete the assistant. Done when: that erasure completes, the other user keeps their thread, messages and Run records, a Run that names an assistant that is gone is read without an error, and an invariant test (proposed INV-IAM-13: an erasure that has begun can be completed) with a required mutant that restores the unconditional block holds it. [done in `apps/core`, 2026-12-26: GAP-150 and INV-IAM-13, M-IAM13-01 to M-IAM13-03; the erasure keeps the other account's records and empties the copies of the owner's tools]
- [X] T025 HIGH [US2] GAP-159, FR-018: an erasure leaves what only the erased account wrote in the resources that it keeps. The engine's tool messages carry neither sender nor Run id (`services/message_service.py:660-712`), so the delete by thread, sender and Run (`services/account_erasure.py:522-532`) misses them in a shared thread; the instructions of a shared assistant and the metadata of a shared thread stay (`account_erasure.py:374-389`); and the thread purge deletes a kept thread 30 days after its creation, at its first hourly pass for an older one, and never the kept assistant (`daemons/purge_orphaned_threads.py:149-200`). Needs the maintainer's decision: delete shared threads and assistants with the account (recommended: only the owner posts and runs on a thread, so others lose what they could read, not what they wrote, but for rows older than that rule), or keep them, without the owner's content, for a stated time from the erasure. Done when: after a completed erasure no API answer and no model context of another tenant holds anything only that account wrote, the engine's tool messages record their Run, the retention of anything kept is stated and counted from the erasure, and a test (proposed INV-IAM-16) with a required mutant proves it. Decide together with GAP-151 (003 T033, 004 T011). [done in `apps/core`, 2026-12-26, by the owner's decision (delete with the account; keep the other participants' messages): GAP-159 and INV-IAM-16, `services/erasure_content.py`, the Run recorded on tool messages, the retention counted from the erasure, M-IAM16-01 to M-IAM16-10]
- [X] T026 MEDIUM [US2] GAP-157, FR-004, INV-IAM-04: writes that take no erasure fence. Assistant create, update, delete, share and unshare (`services/assistants_service.py:378, 625, 786, 826, 866`), thread create, update, metadata and delete (`services/threads_service.py`), message create, tool output, assistant reply and delete (`services/message_service.py:759, 895, 1100, 1140`) and the scratchpad services accept a change after the quarantine committed; so does naming a user under erasure as a participant or a share target. Today the count of requests in progress covers what was admitted before the quarantine in the one API process. Reproduced for assistant create, update and share, thread create and metadata, message create and scratchpad create; the other writes by reading. Done when: each of these takes `require_mutable_user` for the caller, and for a user it names, in its own transaction in the order user, receipt, resource; the INV-IAM-04 proof covers each; required mutants; the MySQL meetings show no new deadlock. [done in `apps/core`, 2026-12-26: GAP-157, `fence_write` in `services/erasure_state.py`; named users refused after the caller's right is decided; a reply that the engine writes ends admitted work and takes none; M-IAM04-01 to M-IAM04-07, the MySQL meetings]
- [X] T027 MEDIUM [US5] GAP-158, FR-017: provisioning with the email of an administrator returns a full administrator key and replaces the account's name (`services/admin_provisioning_service.py:91-118`, no look at `is_admin`, which `GET .../protected-resources` does refuse). Done when: a match on an administrator answers 409 and changes nothing, with a Core unit test, and the rule is catalogued (proposed INV-IAM-15: no flow that takes an external identity returns a credential of an administrator). [done in `apps/core`, 2026-12-26: GAP-158 and INV-IAM-15, M-IAM15-01 and a unit test]
- [X] T028 LOW [US1] FR-015: `expires_in_days` has no upper bound and a value past the calendar answers 500 "An error occurred while creating the API key." (`services/api_key_service.py:77`, `packages/common/src/projectdavid_common/schemas/api_key_schemas.py:20-23`). Done when: the schema bounds it and a larger value answers 422 on both key routes. [done 2026-12-26: from 1 to 36500 days in the shared schema, and Core refuses the rest with 422 whatever release of that package is installed; `apps/core/tests/unit/test_api_key_lifetime.py`]
- [X] T029 LOW [US1] `last_used_at` is published by every key route and never written, so a key in daily use reads as never used (`services/api_key_service.py:241` only empties it). Done when: admission records it at a bounded rate (no write on every request), or the field leaves the published schema and SDK. [done 2026-12-26: both admissions (main and training application) record it at most every five minutes; revoking no longer empties it; `apps/core/tests/unit/test_api_key_last_use.py`]
- [X] T030 LOW [US1] the self-service key router is included twice (`routers/__init__.py:63` and `:65`), so the four routes exist twice and the OpenAPI schema has duplicate operation ids. Done when: it is included once and a test that builds the schema fails on a duplicate operation id. [done before this branch: the router is included once, and `apps/core/tests/unit/test_router_wiring.py` fails on a route mounted twice; checked 2026-12-26]
- [X] T031 HIGH [US4] GAP-154, FR-020: naming a user in a thread gives that user's email and full name to whoever knows the id. `POST /v1/threads` takes any existing user id as a participant, without consent, and answers with `id`, `email` and `full_name` of every participant (`services/threads_service.py:284-300, 366-372`); the thread also appears in that user's own thread list with the caller's metadata. Needs the maintainer's decision on what the participants of a thread see of each other (recommended: ids only, and no participant added without their consent or an administrator's act). Done when: no route returns another user's email or name to a caller who holds only the user's id, the published schema and SDK follow, and a test (proposed INV-IAM-14: a user's profile is returned to that user and to administrators) with a required mutant proves it. [done in `apps/core`, 2026-12-26: a participant is shown by id only; GAP-154 and INV-IAM-14, M-IAM14-01. Consent to being named stays the maintainer's to decide; the thread still appears in the named user's list]

**Checkpoint (2026-12-26)**: 19 catalogued invariants, INV-IAM-17 kept in part (GAP-223); GAP-150,
GAP-154, GAP-157, GAP-158 and GAP-159 registered and closed.

## Phase 14: Erasure on versioned buckets (2026-12-26)

- [X] T041 HIGH [US3] GAP-223, INV-IAM-17: erasure keeps old versions of files on a versioned bucket unless STORAGE_S3_HARD_DELETE_VERSIONS is true or a purge service runs. [done 2026-12-27: an erasure removes every version of the files the account still has, unless the variable is `false`; a store with no listing of versions gets the plain deletion, and any other refusal answers 503; M-IAM-91 to M-IAM-94. Decided: other deletions still follow the variable, so a file deleted before the erasure keeps its versions until the bucket removes them (GAP-223, now medium, open)]

## Phase 15: What lies outside the database (2026-12-30)

From `dev` at 4607329a.

- [X] T042 MEDIUM [US2] Make an erasure wait for the coding agent's two proxies, per FR-021: the quarantine records in its own transaction that the egress proxy and the git proxy must drop what they hold of the account, `erase_user` asks them once more and answers 409 while one has not confirmed it, and the records go with the account in the step that deletes the rest. Before, nothing waited for either proxy, and one that missed the message kept the access until the session ended. The rule, the repeats and the mutants are those of [016](../016-coding-agent/tasks.md) (T253, T254; INV-COD-59; GAP-246, GAP-247) [the wait done 2026-12-29, the deletion of the records 2026-12-30]
- [X] T043 LOW [US2] Say in [data-model.md](data-model.md) that an erasure also removes what the account's agents remember ([020](../020-agent-memory/spec.md)) and the coding agent's network credentials; both were built with their features and missing in the table [done 2026-12-30]

## Phase 16: One account's access, closed and opened again (2026-12-31)

- [X] T044 MEDIUM [US5] GAP-263, FR-022: nothing stopped the access of one account but its erasure. An
  administrator could revoke its keys one by one, its Runs went on, and no route gave a revoked key back, so a
  suspension that ended well still cost the owner every key. Done when: one call closes the access and cancels
  the work, nothing else changes, another call gives back exactly what the first one took, and an
  administrator's account is left alone, with an invariant (INV-IAM-18), its tests and required mutants. [done
  2026-12-31: `services/account_access.py`, three routes of `admin_router.py`, `account_erasure.py::cancel_runs`;
  `test_iam.py`, M-IAM-95 to M-IAM-108]
- [X] T045 MEDIUM [US5] Tell a key that ended from one that waits for the access to open: a key that is
  revoked, or replaced by an administrator, expires as well, also while the access is closed, and opening
  passes over what has expired [done 2026-12-31: `api_key_service.py::revoke_key`,
  `admin_provisioning_service.py::ensure_user_api_key`; `test_iam.py`, M-IAM-109 to M-IAM-114] (001: T240)

**Checkpoint (2026-12-31)**: INV-IAM-18 is new and GAP-263 is closed. The context's 20 invariants are proved by
80 test functions, and its 123 mutants are killed; GAP-223 stays open in part. No table changed.

## Phase 17: The end of a Portal's key (2027-01-01)

- [X] T046 MEDIUM [US5] FR-003, INV-IAM-03 restated: nothing ended a protected key but the erasure of its account.
  Self-service does not see it, rightly, and no administrator's route took its place, so a Portal whose database
  and key may both have been read could give every account a new service key while the old ones went on working.
  Done when: an administrator ends one for good, and no ordinary, foreign or unknown key by the same route; the
  ended key opens nothing, stays out of its owner's list and no longer counts as a second protected key, which
  would have stopped the Portal's check of the account; with its test and required mutants. [done 2027-01-01:
  `DELETE /v1/admin/users/{id}/keys/{prefix}/protection`, `api_key_service.py::revoke_key`,
  `admin_router.py::inspect_protected_resources`; `test_iam.py`, M-IAM-115 to M-IAM-120, M-IAM-08 re-anchored]
  It ends again when a backup of the database is restored, also where the backup has it as an ordinary key from before the
  Portal took it, and the note of it names no account (INV-ARC-14): `deletion_journal.py::_ACCOUNT`,
  `replay_deletions.py::_send` and `_protect`, M-ARC14-38 to M-ARC14-41. (001: T253)
- [X] T047 MEDIUM [US5] FR-003, INV-IAM-03 restated: a Portal whose own database was restored from a backup does not know
  the keys that it protected after it. Core counted them for it, which stopped the Portal's check of the account, and did
  not name them, so none of them could be ended. Done when: an administrator, and nobody else, learns which protected keys
  of an account work; one that expired is none of them. [done 2027-01-01: `GET /v1/admin/users/{id}/keys/protection`,
  `admin_router.py::list_service_keys`; 1 test function in `test_iam.py`, M-IAM-121 to M-IAM-125] (001: T257)

**Checkpoint (2027-01-01)**: the context's 20 invariants are proved by 82 test functions, and its 134 mutants are
killed; GAP-223 stays open in part. No table changed. An older Core answers the route that ends a key with 405, which a
Portal takes for "not offered": it then keeps the key that it has.

## Phase 18: a key is checked once (2027-01-02)

- [X] T048 MEDIUM [US1] GAP-276 (high, this context's part), FR-014, INV-IAM-12 restated: every request computed the slow
  hash of its key, 0.22 seconds of a processor, except for the service's own key. Done when: a process computes it once for
  each key; another key with the same first characters is checked and refused; a key that was revoked, replaced or has
  expired is refused at the next request; and what the process keeps says nothing of a key and has a bound. [done
  2027-01-02: `dependencies.py::_is_key_of`, whose comparison with the environment is gone; 4 test functions in
  `test_iam.py`, M-IAM12-01 to M-IAM12-09 in the place of the former eight] (001: T262)

**Checkpoint (2027-01-02)**: the context's 20 invariants are proved by 83 test functions, and its 135 mutants are killed;
GAP-223 stays open in part. No table, no route and no setting changed.
