# Tasks: Platform domain invariant baseline

**Input**: Design documents from `/specs/001-platform-baseline/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phases 1 to 8 record the baseline that this branch delivers (done). The
Convergence phase lists the work that makes the code meet the constitution: one task per gap.
Because AGENTS.md forbids edits under `packages/` and `apps/` until the cutover, each
remediation task was planned for the legacy repository named in brackets, to reach this monorepo
through the catch-up import; its gap test then passes unexpectedly and the task's last step is
to flip the catalogue entry. Core and services now release from this monorepo, so the
maintainer had the two critical tasks (T025, T026) done in `apps/core` here on 2026-12-11; a
closed gap keeps its catalogue entry with `status: closed`, its resolution and its regression
tests. Each remediation task is also listed in the tasks.md of the bounded
context it belongs to, under the id in "context tasks" (for example `003: T008` is T008 of
[specs/003-conversation](../003-conversation/tasks.md)); this file keeps the order across
contexts. GAP-15 and GAP-16 (T040, T038) belong to the platform's architecture rules, which this
spec owns.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Setup

- [X] T001 Install SpecKit 1.5.0 and initialise it in place with the Claude integration (`.specify/`, `.claude/skills/speckit-*`)
- [X] T002 Create the suite skeleton with its own configuration in `tests/invariants/pytest.ini`

## Phase 2: Foundational

- [X] T003 SQLite harness, factories and the `INVARIANTS_CODE_ROOT` switch in `tests/invariants/conftest.py`
- [X] T004 [P] Strict-xfail gap helper and call helpers in `tests/invariants/invariant_support.py`
- [X] T005 [P] Invariant catalogue in `tests/invariants/invariants.yaml` and its reader `tests/invariants/catalogue.py`
- [X] T006 Constitution v1.0.0 in `.specify/memory/constitution.md`

## Phase 3: User Story 1 - My data stays mine (P1)

- [X] T007 [P] [US1] Identity and access tests in `tests/invariants/test_iam.py`
- [X] T008 [P] [US1] Conversation tests in `tests/invariants/test_conversation.py`
- [X] T009 [P] [US1] Assistant tests in `tests/invariants/test_assistants.py`
- [X] T010 [P] [US1] Run tests in `tests/invariants/test_runs.py`
- [X] T011 [P] [US1] Knowledge tests in `tests/invariants/test_knowledge.py`
- [X] T012 [P] [US1] Training tests in `tests/invariants/test_training.py`

## Phase 4: User Story 2 - Erasure stops everything at once (P1)

- [X] T013 [US2] Quarantine process test (PI-02) in `tests/invariants/test_iam.py`, fences in `test_runs.py`, `test_execution_ledger.py`, `test_inference_accounting.py`

## Phase 5: User Story 3 - Evidence can be trusted (P2)

- [X] T014 [P] [US3] Execution ledger tests in `tests/invariants/test_execution_ledger.py`
- [X] T015 [P] [US3] Usage accounting tests in `tests/invariants/test_inference_accounting.py`
- [X] T016 [P] [US3] Provider key and credential tests in `tests/invariants/test_credentials.py`

## Phase 6: User Story 4 - Tools cannot be turned against the platform (P2)

- [X] T017 [US4] Outbound policy, MCP and web reader tests in `tests/invariants/test_tooling.py`

## Phase 7: User Stories 5 and 6 - One run language; licensing (P3)

- [X] T018 [P] [US5] SDK and vocabulary tests in `tests/invariants/test_sdk.py`, import-root check in `test_structure.py`
- [X] T019 [P] [US6] License tests in `tests/invariants/test_distribution.py`

## Phase 8: Polish and cross-cutting

- [X] T020 Required kill list (116 mutants) in `tests/invariants/mutation/kill_list.yaml` and runner `mutation/run_kill_list.py`
- [X] T021 Kill list as part of the suite in `tests/invariants/test_kill_list.py`; code-root proof in `test_harness.py`
- [X] T022 Traceability checks in `tests/invariants/test_registry.py`
- [X] T023 Generated contracts via `tests/invariants/render_contracts.py` into `contracts/`
- [X] T024 Spec, plan, research, data model, quickstart, checklist and `gap-report.md`
- [X] T045 One spec per bounded context (`specs/002-identity-access` to `specs/012-client-sdk`), each with a generated `contracts/invariants.md`, `run_kill_list.py --context`, and registry checks that every context's spec names its invariants, gaps and aggregates

**Checkpoint**: 73 invariants proved, 17 gaps registered (16 strict expected failures), 116 of
116 mutants killed, registry green.

## Phase 9: Convergence (remediation of registered gaps)

Order: critical, then high, then the rest. Each task ends by flipping the invariant's status and
the gap entry in `tests/invariants/invariants.yaml`, adding a required mutant for the new guard
in `mutation/kill_list.yaml`, and re-rendering the contracts.

### Critical

- [X] T025 [US1] GAP-01: authorise `GET /v1/threads/{id}` (owner or participant, else 404) in `ThreadService.get_thread` [done in `apps/core`, 2026-12-11: `_assert_reader`, M-CNV-12 to M-CNV-14] (proves INV-CNV-02) [context tasks: 003: T008]
- [X] T026 [US4] GAP-04: route every web reader navigation and sub-request through `outbound_network_policy` with address pinning in `services/web_reader.py` [done in `apps/core`, 2026-12-11: `services/web_egress.py`, `resolve_public_destination`, M-TOL-11 to M-TOL-16; WebRTC UDP closed the same day with an init script and a refusal of other pages' requests, M-TOL-17 to M-TOL-22] (proves PI-06) [context tasks: 009: T007, T013]

**Checkpoint (2026-12-11)**: no critical gap is open. INV-CNV-02 and PI-06 are enforced, GAP-01
and GAP-04 are closed with their regression tests, and 131 of 131 mutants are killed (the 15 new
ones guard the two fixes).

### High

- [X] T027 [P] [US1] GAP-02: derive the user from the API key in `list_user_threads` and `list_user_thread_records` [done in `apps/core`, 2026-12-12: `_own_user_id` in `threads_router.py`, a path user id that is not the key's answers 404, M-CNV-15 to M-CNV-17] (INV-CNV-03) [context tasks: 003: T009]
- [X] T028 [P] [US1] GAP-03: set `sender_id` from the principal for user messages in `MessageService.create_message`; review erasure's `sender_id` deletion afterwards [done in `apps/core`, 2026-12-12: `create_message` and the HTTP path of `save_assistant_message_chunk` record the caller, M-CNV-18 and M-CNV-19; erasure re-read: it deletes by `sender_id`, so a body can no longer put another tenant's messages in its reach] (INV-CNV-07) [context tasks: 003: T010]
- [ ] T029 [P] [US1] GAP-06: filter `deleted_at` on metadata, base64 and signed download routes in `routers/files_router.py` [legacy: projectdavid-core] (INV-KNW-02) [context tasks: 008: T008]
- [ ] T030 [P] [US5] GAP-09: compare against the published status strings in `HttpRunMonitor` [legacy: projectdavid (SDK)] (PI-11) [context tasks: 012: T004]

### Medium and low

- [ ] T031 [P] [US1] GAP-10: answer 404 for foreign ids in runs, threads, messages, assistants and files (`_assert_owner` helpers) [legacy: projectdavid-core, projectdavid-services] (INV-IAM-08) [context tasks: 002: T008]
- [ ] T032 [P] [US1] GAP-05: align Core's `UserUpdate` serializer with the editable User columns or answer 422 [legacy: projectdavid-core] (INV-IAM-09) [context tasks: 002: T009]
- [X] T033 [P] [US1] GAP-11: assign a new metadata dict in `ThreadService.update_thread` [done in `apps/core`, 2026-12-12: M-CNV-20] (INV-CNV-01) [context tasks: 003: T011]
- [X] T034 [P] [US1] GAP-12: populate `owner_id` in `_create_thread_read_detailed` [done in `apps/core`, 2026-12-12: M-CNV-21] (INV-CNV-01) [context tasks: 003: T012]
- [ ] T035 [P] [US3] GAP-13: drop terminal timestamps from `MUTABLE_RUN_FIELDS`; only status transitions write them [legacy: projectdavid-core] (INV-RUN-04) [context tasks: 005: T008]
- [ ] T036 [P] [US1] GAP-07: bound `expires_in` in `generate_signed_url` [legacy: projectdavid-core] (PI-10) [context tasks: 008: T010]
- [ ] T037 [P] [US1] GAP-14: remove the `default_secret_key` fallback and the incompatible signers (or share Core's) [legacy: projectdavid-services] (PI-10) [context tasks: 008: T009]
- [ ] T038 [P] [US1] GAP-16: return fixed 500 messages with a correlation id in the services `FileService` [legacy: projectdavid-services] (INV-ARC-03)
- [ ] T039 [P] [US6] GAP-08: pin the license trust anchor in code and reject future-dated grace markers [legacy: projectdavid-platform] (INV-DST-02) [context tasks: 011: T006]
- [ ] T040 GAP-15: one import root for Core modules plus a lint rule [legacy: projectdavid-core] (INV-ARC-01)
- [ ] T041 [US3] GAP-17: anchor the latest digest per epoch outside the database and ship a chain verifier [legacy: projectdavid-core] (INV-LED-05) [context tasks: 006: T008]

**Checkpoint (2026-12-12)**: the conversation context has no open gap. GAP-02, GAP-03, GAP-11 and
GAP-12 are closed with their regression tests (INV-CNV-01, INV-CNV-03 and INV-CNV-07 are
enforced), and 146 of 146 mutants are killed (the 15 new ones, M-CNV-15 to M-CNV-29, guard the
fixes and five side findings: `create_thread` without participants, creation metadata and
participant lists that were acknowledged and dropped, an update that wrote any field it carried,
tool outputs without an author, and a create route that answered a refused participant list with
a 500). 11 gaps remain open.

### Suite operations (this repository)

- [ ] T042 Run `tests/invariants` in CI (a job in `.github/workflows/ci.yml` or a separate workflow); a maintainer decision because a change to `ci.yml` runs every package's CI
- [ ] T043 Add a MySQL concurrency harness for the documented lock orders (erasure versus admission, revocation versus resolution, run admission per thread) [context tasks: 005: T009, 006: T009, 007: T007]
- [ ] T044 [P] Fix the side findings in gap-report.md (duplicate `api_key_router` mount, unmounted `samba_router`, ~~`create_thread` with `participant_ids=None`~~ done 2026-12-12 with M-CNV-22 (five more conversation side findings, M-CNV-23 to M-CNV-29, were found and fixed the same day), naive license timestamps) [context tasks: 003: T013, 011: T007]

## Dependencies and execution order

- Phases 1 to 8 are complete.
- T025 to T041 are independent of each other except T028 before re-checking erasure, and T037
  before T036 if the signers are unified. A fix made in a legacy repository needs the
  MIGRATION.md catch-up import before its catalogue flip lands here; a fix made here (T025,
  T026) flips the catalogue in the same change.
- T025 and T026 are done (2026-12-11); T027, T028, T033 and T034 are done (2026-12-12).
- T042 should land before the cutover so that every later change to `packages/` and `apps/`
  runs the suite.
