# Tasks: Platform domain invariant baseline

**Input**: Design documents from `/specs/001-platform-baseline/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phases 1 to 8 record the baseline that this branch delivered (done). The
Convergence phases list the work that makes the code meet the constitution: one task per gap
(Phase 9), then what the later convergence passes found (Phase 10), a defect that a fix found
outside the passes (Phase 11), a context that the maintainer's story added (Phase 12), a
default that the log of failed runs showed (Phase 13), a second context that a request added
(Phase 15) and a third (Phase 16). The baseline planned each
remediation task for a legacy repository, because AGENTS.md forbade edits under `packages/` and
`apps/` until the cutover. The cutover is done and the legacy repositories are archived, and
Core, the services and the SDK release from this monorepo, so the maintainer had the two critical
tasks (T025, T026) done in `apps/core` here on 2026-12-11 and the tasks for every other gap on
2026-12-12. Each fix flipped its catalogue entry in the same change: a closed gap keeps its entry
with `status: closed`, its resolution and its regression tests. Each remediation task is also
listed in the tasks.md of the bounded context it belongs to, under the id in "context tasks"
(for example `003: T008` is T008 of [specs/003-conversation](../003-conversation/tasks.md)); this
file keeps the order across contexts. GAP-15, GAP-16 and GAP-18 (T040, T038, T046) belong to the
platform's architecture rules, which this spec owns.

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
- [X] T029 [P] [US1] GAP-06: filter `deleted_at` on metadata, base64 and signed download routes in `routers/files_router.py` [done in `packages/services` and `apps/core`, 2026-12-12: `FileService._live_file` behind every read and the filter in `download_file`, M-KNW-08 to M-KNW-15] (INV-KNW-02) [context tasks: 008: T008]
- [X] T030 [P] [US5] GAP-09: compare against the published status strings in `HttpRunMonitor` [done in `packages/sdk`, 2026-12-12: `TERMINAL_STATUSES` and `ACTION_REQUIRED_STATUS` are the published values of `StatusEnum` and the monitor compares each poll's published string, M-PI11-01 to M-PI11-10] (PI-11) [context tasks: 012: T004]

### Medium and low

- [X] T031 [P] [US1] GAP-10: answer 404 for foreign ids in runs, threads, messages, assistants and files (`_assert_owner` helpers) [done in `apps/core` and `packages/services`, 2026-12-12: a caller who cannot see a resource gets the answer for a missing id in the same words, a participant or a shared user who can see it is told 403 on a change, the inference route authenticates before it looks a run up, sharing checks the assistant before the target user, M-IAM-28 to M-IAM-43] (INV-IAM-08) [context tasks: 002: T008]
- [X] T032 [P] [US1] GAP-05: align Core's `UserUpdate` serializer with the editable User columns or answer 422 [done in `apps/core`, 2026-12-12: six profile columns with their widths, anything else 422, the address and its verification an administrator's (403), the service writes profile columns only and answers 409 for a taken address, M-IAM-16 to M-IAM-27] (INV-IAM-09) [context tasks: 002: T009]
- [X] T033 [P] [US1] GAP-11: assign a new metadata dict in `ThreadService.update_thread` [done in `apps/core`, 2026-12-12: M-CNV-20] (INV-CNV-01) [context tasks: 003: T011]
- [X] T034 [P] [US1] GAP-12: populate `owner_id` in `_create_thread_read_detailed` [done in `apps/core`, 2026-12-12: M-CNV-21] (INV-CNV-01) [context tasks: 003: T012]
- [X] T035 [P] [US3] GAP-13: drop terminal timestamps from `MUTABLE_RUN_FIELDS`; only status transitions write them [done in `apps/core`, 2026-12-12: both left `MUTABLE_RUN_FIELDS` and a patch that still carries one answers 422, M-RUN-15 to M-RUN-17] (INV-RUN-04) [context tasks: 005: T008]
- [X] T036 [P] [US1] GAP-07: bound `expires_in` in `generate_signed_url` [done in `apps/core` and `packages/services`, 2026-12-12: 1 to 86,400 seconds, 422 outside, in both signers, M-PI10-05 to M-PI10-07] (PI-10) [context tasks: 008: T010]
- [X] T037 [P] [US1] GAP-14: remove the `default_secret_key` fallback and the incompatible signers (or share Core's) [done in `packages/services` and `apps/core`, 2026-12-12: the services signer reads `SIGNED_URL_SECRET` and `DOWNLOAD_BASE_URL` and signs Core's payload, both `SambaClient` signers deleted, M-PI10-08 to M-PI10-11] (PI-10) [context tasks: 008: T009]
- [X] T038 [P] [US1] GAP-16: return fixed 500 messages with a correlation id in the services `FileService` [done in `packages/services`, 2026-12-12: five fixed messages, the detail stays in the log with the file id (no correlation id was added), M-ARC03-03 to M-ARC03-07] (INV-ARC-03)
- [X] T039 [P] [US6] GAP-08: pin the license trust anchor in code and reject future-dated grace markers [done in `packages/platform`, 2026-12-12: the key is a constant that nothing at run time replaces, and a marker that cannot be read, has no time zone or is dated more than a day ahead is no grace, M-DST-04 to M-DST-12] (INV-DST-02) [context tasks: 011: T006]
- [X] T040 GAP-15: one import root for Core modules plus a lint rule [done in `apps/core`, 2026-12-12: 51 modules (104 imports) import `src.api.entities_api`, the wheel's two entry points keep `entities_api`, supervisord gives every daemon `/app`, M-ARC01-01 to M-ARC01-08] (INV-ARC-01)
- [X] T041 [US3] GAP-17: anchor the latest digest per epoch outside the database and ship a chain verifier [done in `apps/core`, 2026-12-12: `execution_ledger_integrity.py`, an anchor daemon started by supervisord and the verify command, M-LED-14 to M-LED-36] (INV-LED-05) [context tasks: 006: T008]
- [X] T046 [P] GAP-18: answer with a fixed message and log the exception at the 20 sites that put the text of a caught exception into an `HTTPException` detail (`api_key_router`, `inference_router`, `runs_router`, `tools_router`, `actions_service` and the training `dataset_service`) and at the run engine's sites that the source scan does not see (`Run.last_error` in `orchestrator_core.py`, the error frames of the orchestrator and its workers, the platform tool handler's `{"error": str(e)}`), so that `last_error` is a fixed message and the `failed` transition no longer depends on writing it [done in `apps/core` and `packages/services`, 2026-12-12: the scan was extended to every handler that does not know what failed and found 63 statements in 36 files, all say fixed words and log the exception (`utilities/safe_errors.py`; the training application has its own copy), words written for the caller are kept through `SafeError` and `public_text`, the engine stores `RUN_FAILED` and `fail_run` fails the run whether or not that write works, an MCP failure names its class only, M-ARC03-08 to M-ARC03-47] [context task: 005: T011]; the upstream provider errors of the inference routes and of the error frames no longer reach the caller, which the maintainer may overrule (INV-ARC-03)

**Checkpoint (2026-12-12)**: the conversation context has no open gap. GAP-02, GAP-03, GAP-11 and
GAP-12 are closed with their regression tests (INV-CNV-01, INV-CNV-03 and INV-CNV-07 are
enforced), and 146 of 146 mutants are killed (the 15 new ones, M-CNV-15 to M-CNV-29, guard the
fixes and five side findings: `create_thread` without participants, creation metadata and
participant lists that were acknowledged and dropped, an update that wrote any field it carried,
tool outputs without an author, and a create route that answered a refused participant list with
a 500). 11 gaps remain open.

**Checkpoint (2026-12-12, files)**: the knowledge context has no open gap. GAP-06, GAP-07,
GAP-14 and GAP-16 are closed with their regression tests (INV-KNW-02 and PI-10 are enforced),
and 166 of 166 mutants are killed (the 20 new ones, M-KNW-08 to M-KNW-15, M-PI10-05 to
M-PI10-11 and M-ARC03-03 to M-ARC03-07, guard the fixes). A scan of the source made while GAP-16
was closed found the same raw exception text at 20 sites of Core: GAP-18 (T046). 8 gaps remain
open.

**Checkpoint (2026-12-12, SDK)**: the client SDK context has no open gap and no high gap is open.
GAP-09 is closed with its regression tests (PI-11 is enforced), and 176 of 176 mutants are killed
(the 10 new ones, M-PI11-01 to M-PI11-10, guard the fix). 7 gaps remain open.

**Checkpoint (2026-12-12, identity and runs)**: GAP-05 and GAP-13 are closed with their regression
tests (INV-IAM-09 and INV-RUN-04 are enforced), and 218 of 218 mutants are killed (the 42 new ones,
M-IAM-17 to M-IAM-27, M-RUN-15 to M-RUN-42, M-PI01-02, M-PI12-04 and M-PI12-05, and the
rewritten M-IAM-16, guard the fixes, the proofs that the convergence passes on the run context
found too weak and the rule that a finished run resumes only beside no active run).
5 gaps remain open: GAP-08, GAP-10, GAP-15, GAP-17 and GAP-18.

**Checkpoint (2026-12-12, licensing)**: the distribution context has no open gap. GAP-08 is closed
with its regression tests (INV-DST-02 is enforced), and 228 of 228 mutants are killed (the 10 new
ones, M-DST-04 to M-DST-13, guard the fix and the naive-expiry side finding). 4 gaps remain open:
GAP-10, GAP-15, GAP-17 and GAP-18.

**Checkpoint (2026-12-12, import root)**: GAP-15 is closed with its regression tests (INV-ARC-01 is
enforced and no longer exempt from mutation), and 236 of 236 mutants are killed (the 8 new ones,
M-ARC01-01 to M-ARC01-08, guard the spelling of the imports, the wheel's entry points and the
supervisord and image paths). 3 gaps remain open: GAP-10, GAP-17 and GAP-18.

**Checkpoint (2026-12-12, ledger anchors)**: the ledger context has no open gap. GAP-17 is closed
with its regression tests (INV-LED-05 now covers the anchors and the verifier), and 259 of 259
mutants are killed (the 23 new ones, M-LED-14 to M-LED-36, guard the pinned digest text, the
verifier, the anchoring window, the sinks, the daemon and the verify command). 2 gaps remain
open: GAP-10 and GAP-18.

**Checkpoint (2026-12-12, non-disclosure)**: GAP-10 is closed with its regression tests
(INV-IAM-08 is enforced on the runs, threads, messages, assistants and files of Core and the
services package, and on the signing and inference routes), and 275 of 275 mutants are killed
(the 16 new ones, M-IAM-28 to M-IAM-43, guard the fix; 12 older ones whose lines moved were
rewritten). 1 gap remains open: GAP-18.

**Checkpoint (2026-12-12, error text)**: GAP-18 is closed with its regression tests (INV-ARC-03 is
enforced on Core's routers, run engine, workers and tools, on the training application and on the
services package), and 315 of 315 mutants are killed (the 40 new ones, M-ARC03-08 to M-ARC03-47,
guard the fixed texts and the log on each path, the `failed` transition that no longer depends on
the reason's write and that cannot stop the error frame, the turn limit, the words kept by the
guard around the conversation, the cut to the width of `last_error`, `public_text` and the
training image's import boundary). No gap remains open.

### Suite operations (this repository)

- [X] T042 Run `tests/invariants` in CI (a job in `.github/workflows/ci.yml` or a separate workflow); a maintainer decision because a change to `ci.yml` runs every package's CI [done 2026-12-12: job `invariants` in `ci.yml` runs `pytest -m "not mutation"` on every change and `ci-gate` requires it; `invariants-nightly.yml` runs the kill list every night against `dev`; both call `_invariants.yml`]
- [X] T043 Add a MySQL concurrency harness for the documented lock orders (erasure versus admission, revocation versus resolution, run admission per thread) [context tasks: 005: T009, 006: T009, 007: T007]. A MySQL server run by hand on 2026-12-22 found three faults that a reading of the locks had passed (T142): the harness should run the meetings of a Run's writers too [done 2026-12-22 with T146: `test_mysql_meetings.py` on the MySQL image that the platform ships, in a job of `_invariants.yml` on every change and with the kill list every night]
- [X] T044 [P] Fix the side findings in gap-report.md (~~duplicate `api_key_router` mount, unmounted `samba_router`~~ done 2026-12-26: mounted once, the dead router removed, `apps/core/tests/unit/test_router_wiring.py` keeps both, ~~`create_thread` with `participant_ids=None`~~ done 2026-12-12 with M-CNV-22 (five more conversation side findings, M-CNV-23 to M-CNV-29, were found and fixed the same day), ~~naive license timestamps~~ done 2026-12-12 with M-DST-13) [context tasks: 003: T013, 011: T007]

## Dependencies and execution order

- Phases 1 to 8 are complete.
- T025 to T041 are independent of each other except T028 before re-checking erasure, and T037
  before T036 if the signers are unified (they were not: each package keeps one signer with its
  own bound). The baseline planned a catch-up import for a fix made in a legacy repository;
  every fix was made here instead, so each flipped the catalogue in the same change.
- T025 and T026 are done (2026-12-11); T027 to T041 and T046 are done (2026-12-12). No gap
  remains open.
- T042 is done (2026-12-12): every later change to `packages/` and `apps/` runs the suite.
- Phase 10 came from the final convergence pass: T047 to T049 correct statements that the
  history made stale.
- Phase 11 (T050) came after the final pass, from a run that was read for another reason
  (2026-12-13): GAP-19 was registered and closed in the same change.
- Phase 12 (T051 to T056) is a new context, `sandbox` (2026-12-14), from the story "Code
  Interpreter - Hardened Multi-Tenant Execution Sandbox": GAP-20 and GAP-25 were registered and
  closed in the same change; GAP-21 to GAP-24 were first left open by decision because the story
  forbids replacing production before acceptance, and were closed later the same day, when the
  maintainer decided that gVisor becomes the default (T054, T058).
- Phase 13 (T057) came from the Core log of three failed DeepSeek Playground runs
  (2026-12-14): GAP-26 was registered and closed in the same change, in a commit of its own on
  the branch of the sandbox change.
- Phase 15 (T059 to T064) is a new context, `harness` (2026-12-15), from the request "Project
  David Agent Harness": GAP-27 to GAP-30 were registered and closed in the same change, and the
  decisions that belong to the maintainer are the follow-ups T017 to T024 of
  [014 tasks](../014-agent-harness/tasks.md).
- Phase 16 (T065 to T082) is a new context, `authority` (2026-12-16), from the request "Agent
  Execution Security and Authorisation": GAP-31 to GAP-36 were registered and closed in the same
  change, and GAP-37 to GAP-44 (T073 to T082), the findings that its investigation had left for the
  maintainer, in the same pull request after the maintainer asked why they were not fixed with the
  rest; the confirmations and operations that belong to the maintainer are the follow-ups T035 to
  T044 of [015 tasks](../015-execution-authority/tasks.md) (T038, the instruction files, is done,
  and the three confirmations T035 to T037 were given on 2026-12-17).

## Phase 10: Convergence

- [X] T047 LOW: say in `plan.md` and `tasks.md` what happened instead of what was planned: the first paragraph of the Summary of `plan.md` still says that remediation is planned as tasks for the legacy repositories and that AGENTS.md forbids edits under `packages/` and `apps/`, the Constraints say "no change to CI workflows" although T042 added the `invariants` job to `ci.yml` and the nightly workflow, the Language/Version names Python 3.12 although the CI job runs the suite on 3.11, and the structure tree says that convergence edits `apps/core` only; the Organization paragraph of `tasks.md` says that each remediation task was planned for "the legacy repository named in brackets" (no task line names one) and its dependency list says that a fix made in a legacy repository needs the catch-up import, names T025 and T026 as the only fixes made here and says that T042 "should land before the cutover" although it is done, per plan: summary, constraints and technical context (partial) [done 2026-12-12: the Summary of `plan.md` says what the baseline planned and that the cutover made every fix possible here, its Constraints name the job and the nightly workflow that T042 added, its Language/Version says 3.12 locally and 3.11 in CI, its structure tree names the four trees that convergence edits, and the Organization paragraph and the dependency list of this file tell the same history]
- [X] T048 LOW: bring the context specs in line with the same history: the Assumptions of `spec.md` in `004-agent-configuration`, `006-execution-ledger`, `007-inference-accounting` and `010-training` say that changes land in the legacy `projectdavid-core` repository first (AGENTS.md forbids edits under `apps/`), those of `003-conversation` and `009-tool-integration` say in the present tense that AGENTS.md forbids edits, the Organization paragraph of `006-execution-ledger/tasks.md` says that each fix lands in a legacy repository and reaches this monorepo through the catch-up import although GAP-17 was fixed here, and those of `003-conversation/tasks.md` and `009-tool-integration/tasks.md` say in the present tense that AGENTS.md forbids edits and that each fix was planned for the legacy repository "in brackets" (no task line of either names one), per spec: Assumptions (partial) [done 2026-12-12: the six specs say that the baseline did not edit the code (AGENTS.md forbade it until the cutover) and, where a gap was closed, that the changes landed in this monorepo, and the three Organization paragraphs say what was planned and what the cutover changed, as those of 002, 005, 008, 011 and 012 already do]
- [X] T049 LOW: correct the statements of the quickstart, the README, the research and the gap report that the suite and the code no longer bear out: `quickstart.md` expects that "every gap test reports `XFAIL`" (no gap is open, so none can) and mentions how a legacy repository's fix is checked; the `test_harness.py` row of `tests/invariants/README.md` omits the tests of the error text scan; D10 of `research.md` says that the engine stores "a fixed text" in `Run.last_error` without the words of a failure raised for the caller; `research.md` and the gap report give the baseline run of Core's own unit tests (1404 passed, 11 failed for want of a compiled Rust extension) as if it were the last one, whereas with the extension built as in CI they pass (1670 passed, 9 skipped); and two paragraphs of the GAP-18 resolution in the gap report run past the line width, per quickstart and plan: technical context (partial) [done 2026-12-12: the quickstart expects no `XFAIL` and checks a fix against the code from before it, the README row names the scan's own tests, D10 names the words that a failure raised for the caller keeps and the three places where the engine fails a run, `research.md` and the gap report give both runs of Core's unit tests (the baseline's and the last one), and the two paragraphs are re-wrapped]

**Checkpoint (2026-12-12, final pass)**: the final convergence pass over the baseline, after the
last gap closed, found the statements that T047 to T049 corrected and nothing else to append: all
18 gaps stay closed, the catalogue, the contracts and the counts match the suite (73 invariants,
374 invariant test cases, 609 without the mutants, 924 collected, 315 mutants), and the structure
tree and the commands of the quickstart match the repository. T043 (the MySQL concurrency
harness) and the remainder of T044 (the duplicate `api_key_router` mount and the unmounted
`samba_router`) stay open on purpose: the first needs infrastructure that the suite does not
have, the second are maintainer's choices, listed in the pull request.

## Phase 11: Convergence (a fix that found a rule the catalogue lacked)

- [X] T050 MEDIUM [US5] GAP-19: save nothing and complete no run when a model turn ends with no reply and no tool call, ask the model once more, then fail the run in fixed words [done in `apps/core`, 2026-12-13: the DeepSeek, Qwen and default workers ask `_flag_empty_turn` after their stream and skip the save, the status write and the `complete` frame of an empty turn, `process_conversation` asks the turn once more (`EMPTY_TURN_RETRIES`) and then raises `SafeError(EMPTY_REPLY)` into the guard around the conversation, M-PI13-01 to M-PI13-21] (PI-13) [context tasks: 005: T037 to T040]

**Checkpoint (2026-12-13, run completion)**: GAP-19 is closed with its regression tests (PI-13 is
enforced in the three workers that save what a model said and in the engine), and 336 of 336
mutants are killed (the 21 new ones, M-PI13-01 to M-PI13-21, guard the three questions that the
helper answers, the second try, the fixed words and, in each worker, the save, the status write,
the `complete` frame and the text that is taken for a reply). No convergence pass found the
defect: a run that completed with `<think></think>` as the agent's message showed it, and the
catalogue had no invariant for when a model turn finishes a run. The Llama, Hermes, GPT-OSS,
Ollama and vLLM workers and the legacy NVIDIA and ServiceNow workers keep their behaviour (a turn
with nothing in it still completes the run there). The counts are 74 invariants, 398 invariant
test cases, 640 without the mutants, 976 collected, 336 mutants and 19 gaps, all closed.

## Phase 12: Execution sandbox (a new context from a story)

- [X] T051 HIGH [US4] Catalogue the context `sandbox`: INV-SBX-01 to INV-SBX-09 and PI-14, the proofs in `tests/invariants/test_sandbox.py` (56 test functions, 89 cases), 77 required mutants (M-SBX01-01 to M-SBX08-06, M-PI14-01 to M-PI14-11), `specs/013-execution-sandbox`, and constitution v1.1.0 (principle IX, untrusted code runs only in a disposable, least-privilege sandbox) [done 2026-12-14: the runtime seam in `apps/core/src/api/sandbox/services/isolation/` (none, Firejail, gVisor, chosen by `SANDBOX_RUNTIME`, no fallback to a weaker one), the allow-listed environment, nine limits with a host watchdog, fd-based workspace disposal, the handler's one ending for every outcome, the gVisor install as an opt-in build argument, on by default since T054] (INV-SBX-01 to INV-SBX-09, PI-14) [context tasks: 013: T001 to T012; after T054 the context has 65 test functions (129 cases) and 95 required mutants]
- [X] T052 MEDIUM [US4] GAP-20: make the Firejail option list start (`--net=none`, no `--env`) and refuse executions when the installed Firejail rejects it [done in `apps/core`, 2026-12-14: the list that the code used until then (a bare `--net`, `--env=NAME`) is rejected by Firejail 0.9.72, so the legacy path could not start any code; M-SBX08-01 to M-SBX08-06] (INV-SBX-08) [context tasks: 013: T013]
- [X] T053 MEDIUM [US4] GAP-25: remove a workspace that code made hostile (no permission bits, links, a tree deeper than the recursion limit) in the handler, the sweepers and the erasure drain, and report a removal that fails [done in `apps/core`, 2026-12-14: `workspace.remove_tree`, M-SBX07-01 to M-SBX07-08] (INV-SBX-07) [context tasks: 013: T014]
- [X] T054 CRITICAL [US4] GAP-21 to GAP-24: make an isolating runtime the generated default and keep `none` for local development (GAP-21, critical), stop the legacy runtimes from sharing one user, one `/tmp` and every tenant's workspace (GAP-22, high), keep the host's files, processes and the service's environment from the code under them (GAP-23, high) and start them with the hardened limits (GAP-24, medium) [first left open by decision (the story forbids replacing production before acceptance); done in `apps/core` and `packages/platform`, 2026-12-14, after the maintainer decided that open gaps of that severity made no sense and that gVisor becomes the default: `SANDBOX_RUNTIME` unset selects gVisor, the retired `DISABLE_FIREJAIL` and the operating system choose nothing, `none` and Firejail are refused unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds its full sentence, every runtime starts from the hardened limits, the generated configuration and the sandbox image carry gVisor, and a CI job builds the image and starts it as generated; M-SBX02-01 to M-SBX02-03, M-SBX02-10 to M-SBX02-13, M-SBX04-06 to M-SBX04-09, M-SBX05-09, M-SBX05-10 and M-SBX09-01 to M-SBX09-08; the deployer's steps and the rollback are in `specs/013-execution-sandbox/migration-plan.md`] (INV-SBX-02, INV-SBX-04, INV-SBX-05, INV-SBX-09) [context tasks: 013: T015 to T018]
- [X] T055 LOW [US4] Run the real runtimes in CI: `.github/workflows/sandbox-isolation.yml` installs the pinned gVisor release (SHA-512 checked) and Firejail and runs `apps/core/tests/sandbox_isolation` with the isolation required, so a runner that cannot run them fails the job instead of skipping [done 2026-12-14; a separate workflow, so `ci.yml` and the package CI are untouched] [context tasks: 013: T011]
- [X] T056 LOW Bring the hand-written baseline documents in line with the new context: the context map, the sandbox aggregates and PI-14 in `data-model.md`, the counts in `spec.md`, `plan.md`, `quickstart.md` and `tests/invariants/README.md`, GAP-20 to GAP-25 in `gap-report.md`, and the references from the specs of identity (erasure drains the sandbox workspaces), runs, knowledge, tool integration and distribution [done 2026-12-14]

**Checkpoint (2026-12-14, execution sandbox)**: the context `sandbox` is catalogued and proved:
INV-SBX-01 to INV-SBX-03, INV-SBX-06 to INV-SBX-08 and PI-14 are enforced, INV-SBX-04 and
INV-SBX-05 are partial (the legacy runtimes) and INV-SBX-09 is violated (the generated
configuration); GAP-20 and GAP-25 are closed with their regression tests and 413 of 413 mutants are
killed (the 77 new ones). Four gaps are open by decision (GAP-21 to GAP-24, T054). The counts are
84 invariants, 487 invariant test cases, 772 without the mutants, 1185 collected, 413 mutants and
25 gaps (4 open, 21 closed).

## Phase 13: Convergence (a default that the log of failed runs showed)

- [X] T057 MEDIUM [US5] GAP-26: create the Playground assistant on Auto max tokens (`null()`), so that it carries no cap of its own for a thinking model's hidden reasoning to spend [done in `apps/core`, 2026-12-14: `bootstrap_playground_assistant` passed `max_tokens=None`, which SQLAlchemy replaces with the column's default of 2048, the value that `create_assistant` already guards against for an explicit Auto; two new proofs in `test_assistants.py`, the first of which fails on the code from before the fix, and M-AGT-06 and M-AGT-07] (INV-AGT-05) [context tasks: 004: T008]

**Checkpoint (2026-12-14, Auto max tokens)**: GAP-26 is closed with its regression tests and 415 of
415 mutants are killed (M-AGT-06 and M-AGT-07 are new). The Core log of three failed Playground
runs showed it: every model call carried `max_tokens=2048`, most ended with the finish reason
`length`, and most of those had said nothing, which PI-13 turns into a failed run. That the
tokens went on hidden reasoning is inferred (Core logs no token counts). Only new rows change: a
Playground assistant that was created before keeps its 2048 until its owner clears the cap, and
whether a data migration should move those rows is open ([004 tasks](../004-agent-configuration/tasks.md),
T009). The counts are 85 invariants, 489 invariant test cases, 777 without the mutants, 1192
collected, 415 mutants and 26 gaps (4 open, 22 closed).

## Phase 14: Documents that the default flip made stale

- [X] T058 LOW Bring the hand-written documents in line with GAP-21 to GAP-24 closed: constitution v1.2.0 (principle IX, Sync Impact Report), `specs/013-execution-sandbox` (spec, plan, data model, research D12, threat model, control inventory, tasks, quickstart, the migration plan rewritten as the deployer's upgrade guide), the counts and the gap table of this baseline, `tests/invariants/README.md`, the sandbox sections of the two `SECURITY.md`, the `.env` examples and the Dockerfile comments, and the pull request description [done 2026-12-14]

**Checkpoint (2026-12-14, gVisor by default)**: GAP-21 to GAP-24 are closed with their regression
tests and 436 of 436 mutants are killed (21 are new). All ten invariants of the sandbox context are
enforced and none is encoded as an expected failure; no gap of any severity is open. The change
alters what a deployer runs (gVisor, or a refusal where the host cannot run it), which is why the
migration plan is an upgrade guide and why the follow-ups T019 to T024 of the sandbox context stay
open (the computer shell, the KVM options, what production runs, the release ordering of the
image pin, a real-image check on `aarch64`, SELinux, rootless Docker and Docker Desktop hosts, and
the trimming of the sandbox container). Running the default in the real image on an Ubuntu 24.04
runner found that Docker's AppArmor profile and seccomp filter and a host's restriction on user
namespaces each stopped gVisor; the compose files, a shipped AppArmor profile and the doctor now
deal with them, and the CI job `image` checks the result.
The counts are 85 invariants, 530 invariant test cases, 825 without the mutants, 1261 collected,
436 mutants and 26 gaps (0 open, 26 closed).

## Phase 15: Agent harness (a new context from a request)

- [X] T059 HIGH [US5] Catalogue the context `harness`: INV-HRN-01 to INV-HRN-10 and PI-15, the proofs in `tests/invariants/test_agent_harness.py` (55 test functions, 72 cases), 103 required mutants (M-HRN01-01 to M-HRN10-07, M-PI15-01 to M-PI15-06), `specs/014-agent-harness` (the investigation of twelve capabilities first, in `research.md`) and constitution v1.3.0 (principle X, agent execution is explicit, bounded and durable) [done 2026-12-15: the package `apps/core/src/api/entities_api/harness/` (activation, recorder, lease, session, hooks, progress), the recovery program, the read route `GET /v1/runs/{run_id}/harness`, four fixed texts and two allow-listed ledger detail keys; no table, column, status, process or dependency] (INV-HRN-01 to INV-HRN-10, PI-15) [context tasks: 014: T001 to T012]
- [X] T060 HIGH [US3] GAP-27: record every step of an Agent Mode Run in order, in the transaction that makes it, and commit to each turn boundary with a checkpoint that can be recomputed [done in `apps/core`, 2026-12-15: M-HRN03-01 to M-HRN03-10, M-HRN04-01 to M-HRN04-12] (INV-HRN-03, INV-HRN-04) [context tasks: 014: T013]
- [X] T061 HIGH [US5] GAP-28: give a Run that is executing one owner, notice a lost worker and fence it out, and never run again what it left open [done in `apps/core`, 2026-12-15: the lease is the heartbeat of the newest attempt, every engine write carries its attempt and is refused under the attempt's lock once a newer one exists; M-HRN08-01 to M-HRN08-28, M-HRN09-01 to M-HRN09-11] (INV-HRN-08, INV-HRN-09) [context tasks: 014: T014]
- [X] T062 MEDIUM [US5] GAP-29: end the Actions and the attempt of a Run that failed or was cancelled in the transaction that ends the Run, with a reason code [done in `apps/core`, 2026-12-15: the one function that applies every Run status change calls the harness; M-HRN05-01 to M-HRN05-04, M-HRN05-07 to M-HRN05-11, M-HRN06-01 to M-HRN06-05, M-PI15-01 to M-PI15-06] (INV-HRN-05, INV-HRN-06, PI-15) [context tasks: 014: T015]
- [X] T063 MEDIUM [US5] GAP-30: count the turns of a Run and not of a call [done in `apps/core`, 2026-12-15: the engine read the Run through a model that has no `current_turn`, so every call counted from zero; the session reads the column; M-HRN05-05, M-HRN05-06] (INV-HRN-05) [context tasks: 014: T016]
- [X] T064 LOW Bring the hand-written baseline documents in line with the new context: the context map, the harness aggregates, PI-15 and the lock order in `data-model.md`, the counts and the new row in `spec.md`, `plan.md`, `quickstart.md`, `research.md` and `tests/invariants/README.md`, GAP-27 to GAP-30 in `gap-report.md`, and the references from the specs of the contexts that the harness touches (002 to 013) [done 2026-12-15]

**Checkpoint (2026-12-15, agent harness)**: the context `harness` is catalogued and proved: all
eleven invariants are enforced and none is encoded as an expected failure; GAP-27 to GAP-30 are
closed with their regression tests and 539 of 539 mutants are killed (the 103 new ones). No gap of
any severity is open. The counts are 96 invariants, 602 invariant test cases, 931 without the
mutants, 1470 collected, 539 mutants and 30 gaps (0 open, 30 closed). Eight decisions and
operations are left to the maintainer (T017 to T024 of
[014 tasks](../014-agent-harness/tasks.md)); the ones that change ordinary chat were not made here.

## Phase 16: Execution authority (a new context from a request)

- [X] T065 HIGH [US1] Catalogue the context `authority`: INV-AUT-01 to INV-AUT-10, the proofs in `tests/invariants/test_execution_authority.py` (19 test functions, the route walk of INV-IAM-08 in `test_iam.py`), 40 required mutants (M-AUT01-01 to M-AUT10-02 and M-ARC03-48), `specs/015-execution-authority` (the investigation of seventeen controls and boundaries first, in `research.md`) and constitution v1.4.0 (principle XI, authority is decided by the platform, never by the model or by a field a client can write) [done 2026-12-16: `services/tool_authority.py` and `services/run_metadata_policy.py`, the dispatcher's gate and the Run service's reserved metadata; no table, column, status, process or dependency] (INV-AUT-01 to INV-AUT-10) [context tasks: 015: T001 to T013]
- [X] T066 MEDIUM [US4] GAP-31: put every name that the dispatcher routes under one decision derived from one registry, so that the scratchpad and delegation tools are gated like the other platform tools [done in `apps/core`, 2026-12-16: the gate compared seven of the twelve routed names; M-AUT01-01 to M-AUT01-07, M-AUT02-01 to M-AUT02-03] (INV-AUT-01, INV-AUT-02) [context tasks: 015: T014]
- [X] T067 HIGH [US1] GAP-32: reserve the engine's keys in a Run's metadata and take the acting identity of every worker from the Run's owner [done in `apps/core`, 2026-12-16: the metadata is a field that a client writes, and workers took the user they acted for, and the delegated model, from it; a client write that names a reserved key is a 422, the engine's own entry point writes them as trusted; M-AUT03-01 to M-AUT03-11, M-AUT04-01 to M-AUT04-03] (INV-AUT-03, INV-AUT-04) [context tasks: 015: T015]
- [X] T068 CRITICAL [US4] GAP-33: remove the endpoint override from the vLLM and Ollama workers [done in `apps/core`, 2026-12-16: the destination of a model call was a field of the Run or the request, outside the outbound policy; the registry and the configuration are now the only destinations and a model that needs a route and has none is refused before any request; M-AUT05-01 to M-AUT05-03] (INV-AUT-05) [context tasks: 015: T016]
- [X] T069 LOW [US1] GAP-34: look a vector store up by id and owner when an Assistant is updated [done in `apps/core`, 2026-12-16: `AssistantService.update_assistant`; M-AUT06-01] (INV-AUT-06) [context tasks: 015: T017]
- [X] T070 LOW [US4] GAP-35: no default secret in the computer-ticket signer [done in `apps/core`, 2026-12-16: the signer reads `SANDBOX_AUTH_SECRET` when it signs and the route answers a fixed 500 without it; a scan keeps every production read of a secret free of a literal default; M-AUT07-01 to M-AUT07-03] (INV-AUT-07) [context tasks: 015: T018]
- [X] T071 LOW [US4] GAP-36: say fixed words when a vector store fails in file search [done in `apps/core`, 2026-12-16: the output that the model and the caller read no longer carries the exception's text; M-ARC03-48] (INV-ARC-03) [context tasks: 015: T019]
- [X] T072 LOW Bring the hand-written baseline documents in line with the new context: the context map, the aggregates and the lock-order note in `data-model.md`, the counts and the new row in `spec.md`, `plan.md`, `quickstart.md`, `research.md` and `tests/invariants/README.md`, GAP-31 to GAP-36 in `gap-report.md`, the corrections of `apps/core/SECURITY.md` (the open routes, and keys that carry no scope), and the references from the specs of the contexts that this one touches (002 to 009, 012 to 014) [done 2026-12-16]
- [X] T073 HIGH [US1] Catalogue the extension of the context `authority`: INV-AUT-11 to INV-AUT-22 and the extended INV-AUT-06 and INV-AUT-10, the proofs in `tests/invariants/test_execution_authority_boundaries.py` (29 test functions), 68 required mutants (M-AUT11-01 to M-AUT22-03, M-AUT06-02 and M-AUT10-03 to M-AUT10-06), the three decisions built in the safest form that keeps existing behaviour (a read-only kind of key by prefix, the standalone sandbox token kept and bounded, a share that carries the use and never the credential), `specs/015-execution-authority` rewritten for the second step and constitution v1.5.0 [done 2026-12-16: `services/api_key_policy.py` and `services/assistant_access.py`, `get_api_key`, the key and message routes, the training application's copy of the key rules; no table, column, status, process or dependency] (INV-AUT-11, INV-AUT-12, INV-AUT-17, INV-AUT-19, INV-AUT-20) [context tasks: 015: T028 to T033]
- [X] T074 HIGH [US4] GAP-37: no credential in source [done in `apps/core` and `packages/common`, 2026-12-16: the database URL with a literal password is removed from the two platform constants (the common package's reads the environment) and from the comment of `alembic.ini`; a scan of `apps` and `packages` fails on a password inside a connection URL and never prints it; rotating a value that was ever real is the owner of the database's step; M-AUT18-01, M-AUT18-02] (INV-AUT-18) [context tasks: 015: T020]
- [X] T075 LOW [US1] GAP-38: a message names only an Assistant its writer may use [done in `apps/core`, 2026-12-16: the Run admission's rule moved to `services/assistant_access.py` and the message service reads it; M-AUT15-01 to M-AUT15-09] (INV-AUT-15) [context tasks: 015: T021]
- [X] T076 LOW [US3] GAP-39: a client cannot write the turn counter [done in `apps/core`, 2026-12-16: `current_turn` joins the reserved fields; M-AUT14-01 to M-AUT14-03] (INV-AUT-14) [context tasks: 015: T022]
- [X] T077 LOW [US1] GAP-40: the web reader's cache is a tenant's view [done in `apps/core`, 2026-12-16: every key carries the tenant; M-AUT16-01 to M-AUT16-09] (INV-AUT-16) [context tasks: 015: T023]
- [X] T078 LOW [US4] GAP-41: a tenant cannot give a function the name of an orchestration tool [done in `apps/core`, 2026-12-16: the Assistant routes refuse the five names before anything is stored; M-AUT13-01 to M-AUT13-04] (INV-AUT-13) [context tasks: 015: T024]
- [X] T079 LOW [US4] GAP-42: a call of the removed engineer delegation is answered in fixed words [done in `apps/core`, 2026-12-16: M-AUT22-01 to M-AUT22-03] (INV-AUT-22) [context tasks: 015: T025]
- [X] T080 LOW [US1] GAP-43: nothing attaches a vector store to an Assistant without the owner's check [done in `apps/core`, 2026-12-16: the two unguarded methods are removed; M-AUT06-02] (INV-AUT-06) [context tasks: 015: T026]
- [X] T081 MEDIUM [US2] GAP-44: the training application applies the erasure fence and the kind of a key [done in `apps/core`, 2026-12-16: its own copy of the two rules, compared with the main API's, with nothing taken from the ORM but the key model; M-AUT21-01 to M-AUT21-06] (INV-AUT-21) [context tasks: 015: T027]
- [X] T082 LOW Bring the hand-written baseline documents in line with the extension: the counts, the context map and the aggregates in `spec.md`, `plan.md`, `data-model.md`, `quickstart.md` and `tests/invariants/README.md`, GAP-37 to GAP-44 in `gap-report.md`, the corrections of `apps/core/SECURITY.md` and `packages/platform/SECURITY.md` (the kinds of key, the standalone sandbox token), and the references from the specs of the contexts that the extension touches (002 to 005, 008, 009, 010, 012, 013) [done 2026-12-16]

**Checkpoint (2026-12-16, execution authority)**: the context `authority` is catalogued and
proved: all twenty-two invariants are enforced and none is encoded as an expected failure; GAP-31
to GAP-44 are closed with their regression tests and 647 of 647 mutants are killed (the 108 new
ones: 40 for the first step and 68 for the extension). No gap of any severity is open. The counts
are 118 invariants, 653 invariant test cases, 1031 without the mutants, 1678 collected, 647
mutants and 44 gaps (0 open, 44 closed). Nine confirmations and operations are left to the
maintainer (T035 to T044 of [015 tasks](../015-execution-authority/tasks.md); T038 is done). The change made
here leaves ordinary chat with the same number of SQL statements as before (measured on both
trees); a client's message write pays one read of the Assistant and the first web tool call of a
Run one read of its owner, and a Run creation pays one statement fewer.

## Phase 17: The OpenAI-compatible route (phase 1 of the coding agent, from a request)

- [X] T083 HIGH [US3] Catalogue the rules of the OpenAI-compatible route in the contexts they belong to: INV-IAM-10 in `identity`, INV-INF-08 to INV-INF-13 in `accounting` and INV-TRN-03 in `training` (new aggregate FineTunedModel), with the proofs in `tests/invariants/test_openai_compat.py` (25 test functions, 38 test cases) and 25 required mutants (M-IAM10-01 to M-IAM10-04, M-INF08-01 to M-INF13-04, M-TRN03-01, M-TRN03-02) [done 2026-12-17: the route is off unless the operator sets `OPENAI_COMPAT_ENABLED=true`; no table, column, status, process or dependency; on 2026-12-18 two more test functions (27, with 39 test cases) and four more mutants (M-INF09-05, M-INF09-06, M-INF11-05, M-INF11-06) prove `stop` for the two Qwen text models and `context_length_exceeded` for an over-long input (016: T013)] (INV-IAM-10, INV-INF-08 to INV-INF-13, INV-TRN-03) [context tasks: 016: T006 to T012, T014, T015; 002: T014; 007: T008]
- [X] T084 MEDIUM [US1] GAP-45: resolve a fine-tuned model for inference only for its owner [done in `apps/core`, 2026-12-17: the resolver that the Run path, the stateless mode and the route share matched a deployment by the fine-tuned model's id, or by its base model's name, and never read the owner; every lookup now names the owner, and the stateless mode refuses an id that resolves nowhere; M-TRN03-01, M-TRN03-02] (INV-TRN-03) [context tasks: 010: T007]
- [X] T085 LOW Bring the hand-written baseline documents in line: the counts and the rows of 002, 007 and 010 in `spec.md`, `plan.md`, `quickstart.md` and `tests/invariants/README.md`, the context map and FineTunedModel in `data-model.md`, GAP-45 in `gap-report.md`, and the specs of the three contexts (spec, tasks, data model) [done 2026-12-17]

**Checkpoint (2026-12-17, OpenAI-compatible route)**: eight invariants are added to three contexts
and proved, none encoded as an expected failure; GAP-45 is closed with its regression test and
672 of 672 mutants are killed (the 25 new ones). No gap of any severity is open. The counts are
126 invariants, 691 invariant test cases, 1090 without the mutants, 1762 collected, 672 mutants
and 45 gaps (0 open, 45 closed). Two inputs are left to the maintainer (T013 and T016 of
[016 tasks](../016-coding-agent/tasks.md): the capability data of the managed models, and a run of
real clients against a deployment), and research M17 (metering calls to the deployment's own
models) is new. On 2026-12-18 part of T013 was decided from a live check, adding 2 test functions
and 4 mutants: the counts are 126 invariants, 692 invariant test cases, 1092 without the mutants,
1768 collected, 676 mutants (all killed) and 45 gaps.

## Phase 18: Tool history and the computer shell (from the coding agent's pull request)

- [X] T086 MEDIUM [US5] GAP-46 and GAP-47: a prompt that Core writes as text itself carries every tool exchange of a run (each call as an `<fc>` block in its assistant turn, each result in a user turn named after its tool), and two calls written back to back are two calls; catalogue PI-17 in `runs` (spans runs, conversation and accounting) with its proofs in `tests/invariants/test_tool_history.py` (3 test functions, 13 test cases) and 6 required mutants (M-PI17-01 to M-PI17-06) [done in `apps/core`, 2026-12-18: found while the local source of the OpenAI-compatible route was checked ([016 research](../016-coding-agent/research.md), E37); `text_protocol_history` in `clients/renderers/tool_history.py`, applied by `render_prompt`; the engine closes a call's block at its end] (PI-17) [context tasks: 005: T041 to T044; 016: T050]
- [X] T087 CRITICAL [US4] GAP-48: run the computer shell in the sandbox of generated code: `bash` through the configured runtime (gVisor by default, no network), the allowlisted environment, refusals in fixed words for an elevated shell, a refused configuration and a failed runtime, no `sudo` in the image; catalogue INV-SBX-10 with five proofs in `tests/invariants/test_sandbox.py`, 13 required mutants (M-SBX10-01 to M-SBX10-13) and the shell probes against the three real runtimes [done in `apps/core`, 2026-12-18, at the maintainer's request] (INV-SBX-10) [context tasks: 013: T025]
- [X] T088 HIGH [US4] GAP-49: give the sandbox container only the settings its service reads and a network that only the API shares (internal, with Docker's isolated gateway mode), no published port, no added capability or device; catalogue INV-SBX-11 with two proofs, extend INV-SBX-09's, 11 required mutants (M-SBX09-12, M-SBX09-13, M-SBX11-01 to M-SBX11-09), and check both compose files on a real engine in the CI job `image` [done in `apps/core` and `packages/platform`, 2026-12-18] (INV-SBX-11, INV-SBX-09) [context tasks: 013: T026]
- [X] T089 LOW Bring the documents in line: the constitution at v1.6.0 (principle IX extended), the counts and the rows of 005 and 013 in `spec.md`, `plan.md`, `quickstart.md` and `tests/invariants/README.md`, the context map in `data-model.md`, GAP-46 to GAP-49 in `gap-report.md`, the documents of 005, 013 and 016, and the rendered contracts [done 2026-12-18]

**Checkpoint (2026-12-18, tool history and the computer shell)**: three invariants are added and
proved (PI-17 in `runs`, INV-SBX-10 and INV-SBX-11 in `sandbox`), none encoded as an expected
failure; GAP-46 to GAP-49 are closed with their regression tests and 706 of 706 mutants are killed
(the 30 new ones). No gap of any severity is open. The counts are 129 invariants, 714 invariant
test cases, 1123 without the mutants, 1829 collected, 706 mutants and 49 gaps (0 open,
49 closed). A deployment that keeps a compose file of its own has the rollout of
[013 migration plan](../013-execution-sandbox/migration-plan.md), section 9, to do (013: T029).

- [X] T090 LOW Constitution v1.7.0: a control that lives in deployment configuration reaches every compose file that the repository ships, with a check that finds them by itself, and a deployment that keeps a compose file of its own gets the change, read-only checks, the rollback and the credentials from the migration plan; INV-SBX-11 gets a proof that searches the tree for compose files and generators (`test_every_compose_file_of_the_repository_is_checked_or_leaves_the_sandbox_alone`) and 3 required mutants (M-SBX11-10 to M-SBX11-12); the documents of 001, 013 and 016 and the rendered contracts follow [done 2026-12-18, after the maintainer asked why the rollout steps are not part of the compose files] (INV-SBX-11) [context tasks: 013: T029, T031, T032]

**Checkpoint (2026-12-18, constitution v1.7.0)**: no invariant or gap is added; INV-SBX-11 has one
more proof and 709 of 709 mutants are killed (the 3 new ones). The counts are 129 invariants, 715
invariant test cases, 1124 without the mutants, 1833 collected, 709 mutants and 49 gaps (0 open,
49 closed).

- [X] T091 HIGH [US3] A managed call runs to its end whoever stops reading it (the maintainer's decision of 2026-12-18 for a client that leaves the OpenAI-compatible route and for a stopped Run): catalogue INV-INF-14 in `accounting`, restate INV-INF-09, prove both in `tests/invariants/test_openai_compat.py` and add the mutants M-INF09-07, M-INF14-01 and M-INF14-02 (M-INF09-04 restated); specs 005, 007 and 016 (007: T009; 016: T051, research D38)

**Checkpoint (2026-12-18, a managed call runs to its end)**: one invariant is added and proved
(INV-INF-14 in `accounting`), none encoded as an expected failure; 712 of 712 mutants are killed
(the 3 new ones and the restated one). No gap is registered, since the rule was changed by
decision rather than found broken. The counts are 130 invariants, 718 invariant test cases, 1129
without the mutants, 1841 collected, 712 mutants and 49 gaps (0 open, 49 closed).

## Phase 19: Erasure and the calls that outlive their request (from the review of the coding agent's pull request)

- [X] T092 MEDIUM [US2] GAP-50: account erasure waits until every inference attempt of the account has ended or is closed with proof, a managed call counts as its owner's activity until it has recorded its end and its request to settle has returned, the end of an attempt admitted before the quarantine is recorded while erasure is pending, and an operator command closes the attempt of a call that died (`daemons/recover_inference_attempts.py`, a dry run unless `--confirmed-inactive`); catalogue PI-18 in `identity` (spans identity and accounting), restate INV-IAM-04, prove them in `tests/invariants/test_inference_accounting.py` and `tests/invariants/test_openai_compat.py` (3 test functions), add the required mutants M-PI18-01 to M-PI18-07, and amend the constitution to v1.8.0 (principle II) [done in `apps/core`, 2026-12-18: raised in the review of the pull request, after `dev` was merged in with its vector inventory controls, which cover vector storage only] (PI-18, INV-IAM-04) [context tasks: 002: T015; 007: T010; 016: T052]

**Checkpoint (2026-12-18, erasure waits for the calls that outlive their request)**: one invariant
is added and proved (PI-18 in `identity`), none encoded as an expected failure; GAP-50 is closed
with its regression tests and 719 of 719 mutants are killed (the 7 new ones). No gap of any
severity is open. The counts are 131 invariants, 721 invariant test cases, 1137 without the
mutants, 1856 collected, 719 mutants and 50 gaps (0 open, 50 closed).

## Phase 20: Coding sessions and thread workspaces (phase 2a of the coding agent, from a request)

- [X] T093 HIGH [US4] Catalogue the context `coding` of spec 016 (aggregates CodingWorkspace, WorkspaceSession, ContextCondensation) with INV-COD-01 to INV-COD-11, INV-COD-18 and PI-16 (process, spanning `coding`, `harness` and `sandbox`), restate INV-AUT-01 and INV-AUT-02 for the coding tool's two routed names, prove them in `tests/invariants/test_coding_agent.py` (39 test functions, 55 test cases) and add the required mutants M-COD01-01 to M-COD18-04, M-PI16-01 to M-PI16-05 and M-AUT02-04 (56), and M-SBX10-14 for the image's new stage (INV-SBX-10's proof now reads every stage of the sandbox image), with constitution v2.0.0 (principles IX and X) [done in `apps/core`, `packages/sdk`, `packages/common` and the compose files, 2026-12-19: the coding tool is offered only by an Agent Mode Run's own snapshot, each call is admitted by the Run's current attempt under the Run's row lock, a session is one gVisor sandbox with no network that closes with its attempt, the guest helper starts the shell with every signal at its default (016 research E44), and the compose files that the platform ships keep the workspaces on a volume that only the sandbox mounts (016 T054)] (INV-COD-01 to INV-COD-11, INV-COD-18, PI-16, INV-AUT-01, INV-AUT-02) [context tasks: 016: T017 to T030; 015: the routed names]
- [X] T094 LOW Bring the hand-written baseline documents in line: the counts and the coding row in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the context map, the coding aggregates and PI-16 in `data-model.md`, and the plans of 013, 014 and 016 [done 2026-12-19]

**Checkpoint (2026-12-19, coding sessions and thread workspaces)**: thirteen invariants are added to
the new context `coding` and proved, none encoded as an expected failure; 776 of 776 mutants are
killed (the 57 new ones). No gap is registered: the rules were designed and built together. The
counts are 144 invariants, 776 invariant test cases, 1236 without the mutants, 2012 collected,
776 mutants and 50 gaps (0 open, 50 closed). Left for later (016 tasks): the end-to-end test
through the SDK against a running deployment and a coding Run with a local model on the self-host
stack (T030), the Code Interpreter's sweeps beside live sessions (T053), the fixed text on a strict
native stream's cut-off reply (T055) and a streamed import (T056).

## Phase 21: The OpenAI-compatible route with OpenHands (from running phase 1 of the coding agent)

- [X] T095 HIGH [US5] GAP-52: accept OpenAI's prompt cache and safety hints (`prompt_cache_key`, `prompt_cache_retention`, `safety_identifier`) on the OpenAI-compatible route, apply none of them and name each one that was sent in `X-ProjectDavid-Ignored-Params`, as `user` is; OpenHands sends `prompt_cache_key` with every request, so the route refused all of them (016 research O23 and D43); one proof in `tests/invariants/test_openai_compat.py` and the required mutant M-INF11-07 [done 2026-12-19]
- [X] T096 MEDIUM [US5] GAP-51: send a history to Ollama's chat API in its own shape, each call with its id, name and arguments as the object they encode and each result with the `tool_name` of its call, for the route's local source and the Run path's Ollama worker; arguments that encode no JSON object are refused before any request, and the route answers 400 `invalid_value` naming `messages`; PI-17 restated, three proofs in `tests/invariants/test_tool_history.py` and `tests/invariants/test_openai_compat.py`, and the required mutants M-PI17-07 to M-PI17-10 and M-INF11-08 [done 2026-12-19]
- [X] T097 LOW Bring the documents in line: the counts and the rows of 005 and 007 in `spec.md`, `plan.md`, `quickstart.md` and `tests/invariants/README.md`, PI-17 in `data-model.md`, GAP-51 and GAP-52 in `gap-report.md`, the documents of 005, 007 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, the route with OpenHands)**: no invariant is added; PI-17 is restated for
Ollama's chat API. GAP-51 and GAP-52 are closed with their regression tests and 782 of 782 mutants
are killed (the 6 new ones). No gap of any severity is open. The counts are 144 invariants, 783
invariant test cases, 1246 without the mutants, 2028 collected, 782 mutants and 52 gaps (0 open,
52 closed).

## Phase 22: Network for coding sessions (phase 2b of the coding agent, from a request)

- [X] T098 HIGH [US4] Catalogue INV-COD-14 to INV-COD-17 in `coding` (aggregate WorkspaceSession): a session has network only when its Run's snapshot declares the allow-list, the operator's switch is on and the owner is permitted, and then only through the platform's egress proxy, by a socket made for that session; the proxy forwards HTTPS downloads from the session's listed host names only, each address checked by principle VI's policy and pinned, with no credential, within bounds and with one content-free log line per request; restate INV-COD-01 and INV-COD-02; prove them in `tests/invariants/test_coding_egress.py` (30 test functions, 66 test cases; INV-COD-17 also on the session events proof of `test_coding_agent.py`) and add the required mutants M-COD14-01 to M-COD17-11 (50), with constitution v3.0.0 (principles VI and IX) [done in `apps/core`, `packages/sdk` and the compose files, 2026-12-19: the proxy is Core's code run from the API image by a service of its own on a network of its own, with rules in its own network namespace and no privilege once it serves (016 research D44 to D46); the shared compose helpers moved to `invariant_support.py`, so the search of INV-SBX-11 finds every compose file that starts the sandbox for INV-COD-14 too] (INV-COD-01, INV-COD-02, INV-COD-14 to INV-COD-17) [context tasks: 016: T031 to T038; 009, 011, 013: the proxy, its service and the session's socket]
- [X] T099 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row and aggregate in `data-model.md`, the plans and specs of 009, 011, 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, network for coding sessions)**: four invariants are added to the context
`coding` and proved, none encoded as an expected failure; 832 of 832 mutants are killed (the 50 new
ones). No gap is registered: the rules were designed and built together, and the one flaw that the
CI job `image` found before the merge (a name that does not resolve was answered as a refused
destination, 016 research E47) was fixed in the same tasks. The counts are 148 invariants, 849
invariant test cases, 1338 without the mutants, 2170 collected, 832 mutants and 52 gaps (0 open, 52
closed). Left for later (016 tasks): the operator's private origins for the proxy
(T058) and a grant that Core signs for each session's host list (T059).

## Phase 23: Pushes from coding sessions (phase 2c of the coding agent, from a request)

- [X] T100 HIGH [US4] Catalogue INV-COD-19 to INV-COD-24 in `coding` (aggregates WorkspaceSession and GitAccountLink): a session has git only when its Run's snapshot asks for it in build mode, the operator's switch is on, the owner is permitted and has a linked account, and its workspace is the clone of a repository that the owner bound, and then only through the platform's git proxy, by a socket that Core opened for that session; the proxy reaches only GitHub over verified TLS, each address checked by principle VI's policy, and forwards only fetches and pushes whose one command creates or fast-forwards the session's own branch, proved from the pack and the host's answer; the token is minted for that session after the admission's transaction, narrowed to the repository's contents for at most an hour, held only by the proxy, never stored or logged, and revoked when the session closes, the link goes, the owner enters erasure or the switch is turned off; a link and a binding answer another owner like missing ones and go with their owner; every request and push is bounded and recorded without a name, a path or a token; restate INV-COD-01, INV-COD-02, INV-COD-04, INV-COD-14 and INV-COD-16; prove them in `tests/invariants/test_coding_git.py` (50 test functions, 67 test cases) and add the required mutants M-COD19-01 to M-COD24-09 (66) and six for the restated rules (M-COD01-08, M-COD01-09, M-COD04-10 to M-COD04-13), with constitution v4.0.0 (principles VI and IX, and the invariants lines of I and V) [done in `apps/core`, `packages/orm`, `packages/sdk` and the compose files, 2026-12-19: the git proxy is Core's code run from the API image by a service of its own on a network of its own behind the egress proxy's wall (016 research D50, D53); two tables in the ORM package with Core's migration; the compose checks of the git proxy join the shared search of every compose file that starts the sandbox] (INV-COD-01, INV-COD-02, INV-COD-04, INV-COD-14, INV-COD-16, INV-COD-19 to INV-COD-24) [context tasks: 016: T061 to T071; 002, 003, 006, 009, 011, 012, 013: erasure, the thread's binding, the push event, the outbound policy's caller, the self-host service, the SDK and the session's git socket]
- [X] T101 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row and aggregates in `data-model.md`, the plans and specs of 002, 003, 006, 009, 011, 012, 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, pushes from coding sessions)**: six invariants are added to the context
`coding` and proved, none encoded as an expected failure; 904 of 904 mutants are killed (the 72 new
ones). No gap is registered: the rules were designed and built together. The counts are 154
invariants, 916 invariant test cases, 1452 without the mutants, 2356 collected, 904 mutants and 52
gaps (0 open, 52 closed). Left for later (016 tasks): the operator's test push through a test app
before git is offered (T071), the pin of the ORM release that carries the two tables (T073), and
other git hosts (T072).

## Phase 24: Condensation for coding Runs (phase 3 of the coding agent, from a request)

- [X] T102 HIGH [US4] Catalogue INV-COD-12 and INV-COD-13 in `coding` (aggregate ContextCondensation): a coding Run's context is built for its model's window, from the managed registry, the deployment's record, the operator's model limits or a default, less the call's completion budget and a margin; every context keeps the system message, the task, the Run's request and only whole tool exchanges, the newest one among them, within that budget; past a share of it old outputs are masked first, then the middle is summarised, then the oldest whole exchanges are left out, and no worker cuts the context again; a summary replaces history only while a `context_summarised` event of a Run of the same thread and owner records its digest, it is one call of the Run's own model, with no tools, accounted wherever the Run's calls are, and a context that cannot fit sends nothing and fails the Run with `context_exhausted`. Catalogue PI-19 in `runs` (partial; spans runs, conversation and coding): every context that a Run sends keeps the task, the request and whole exchanges, with GAP-53 (medium, open by decision until 016 research M11 is decided) for the legacy truncation of every other Run, encoded as a strict expected failure. Restate INV-INF-02 in `accounting` and close GAP-54 (high), found on the way: the usage ledger refused every managed call of an Agent Mode Run, because only a supervisor was ever bound to a Run's accounting; the engine now binds the harness's actor when it opens the attempt. Prove them in `tests/invariants/test_coding_condensation.py` (18 test cases: two Runs of one thread replayed over 300 turns with each kind of window, trust, the reserved key, the explicit end with both kinds of worker, the summary call through the real managed transport, usage ledger and billing client, the local workers' summary calls, and GAP-53's strict expected failure) and one more test function in `test_inference_accounting.py`, and add the required mutants M-COD12-01 to M-COD13-11 (19), M-PI19-01 and M-INF02-01 to M-INF02-03 [done in `apps/core` and the env examples, 2026-12-19, with no amendment of the constitution, which the design had found unnecessary] (INV-COD-12, INV-COD-13, PI-19, INV-INF-02) [context tasks: 016: T039 to T041; 005: T049, T050; 007: T012; 003: T027; 006: T011; 014: T025]
- [X] T103 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row and aggregates in `data-model.md`, the specs of 003, 005, 006, 007, 014 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, condensation for coding Runs)**: two invariants are added to the context
`coding`, one process invariant to `runs` and one invariant of `accounting` is restated, all
proved; 927 of 927 mutants are killed (the 23 new ones). GAP-53 is registered open by decision and
encoded as a strict expected failure, and GAP-54, found on the way, is registered and closed. The
counts are 157 invariants, 935 invariant test cases, 1487 without the mutants, 2414 collected, 927
mutants and 54 gaps (1 open, 53 closed). Left for later (016 tasks): condensation for ordinary Runs
(M11), and the measurement of the condensation's defaults by phase 4's evaluation.

## Phase 25: The follow-ups of phase 2a of the coding agent (from a request)

- [X] T104 MEDIUM [US4] Build the follow-ups that phase 2a of the coding agent left (016: T053, T055, T056) and close what they found. Restate INV-COD-11: whatever the worker, the engine learns a turn's finish reason, and a stream that requires native tool calls hands a coding Run's cut-off reply to the engine, each call's arguments kept only when they are a complete JSON object, and still refuses the cut-off reply of every other Run; register and close GAP-55 (medium, `coding`), found on the way: on the workers that read the stream normaliser themselves the engine never learned the finish reason, so the rule never fired there. Restate INV-SBX-07: the Code Interpreter's sweepers run beside the processes of live coding sessions and still wait for any other process. Restate INV-COD-04: an import of any file but the owner's own live one is answered like a missing file before anything is read; the archive then passes through a temporary file on Core's disk instead of Core's memory. Prove them in `tests/invariants/test_coding_agent.py` (five test functions, nine test cases) and add the required mutants M-COD11-02 to M-COD11-10, M-SBX07-09 to M-SBX07-11 and M-COD04-14 (13) [done in `apps/core`, 2026-12-19, with no amendment of the constitution] (INV-COD-04, INV-COD-11, INV-SBX-07) [context tasks: 016: T053, T055, T056; 013: T035]
- [X] T105 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, the follow-ups of phase 2a)**: three invariants are restated and proved,
none encoded as an expected failure; 940 of 940 mutants are killed (the 13 new ones). GAP-55, found
on the way, is registered and closed. The counts are 157 invariants, 944 invariant test cases, 1503
without the mutants, 2443 collected, 940 mutants and 55 gaps (1 open, 54 closed). Left for later
(016 tasks): a worker that parses calls from a reply's text still drops a call that the cut-off
left incomplete, as it drops any text that does not parse (research E52).

## Phase 26: Egress sockets opened by Core (a follow-up of phase 2b of the coding agent, from a request)

- [X] T106 MEDIUM [US4] Let only Core open a coding session's egress socket (016: T059). Restate INV-COD-14: Core opens an attempt's socket after the admission's transaction, for exactly the host list of the call's admission, on a control socket of the egress proxy in a volume that only Core's API and the proxy mount; the proxy keeps an attempt's socket while its list is the same and replaces it when the list changes, and Core closes it when the policy becomes none and when the attempt or the Run ends; the sandbox service reads a socket's refusals and closes it, never opens one, and mounts a socket only by the name that the admission gives; the proxy refuses to start with one of its two socket directories in the other, and every compose file that the platform ships mounts the new volume in the API and the proxy only. Prove it in `tests/invariants/test_coding_egress.py` (one new test function; the tests of the control sockets, the session's socket, a change of network, the compose files and the proxy's start and stop adapted) and add the required mutants M-COD14-15 to M-COD14-26 (12) [done in `apps/core` and the compose files, 2026-12-19, with no amendment of the constitution: a process that escaped into the sandbox's container can no longer choose the hosts (016 research R16, D76)] (INV-COD-14) [context tasks: 016: T059; 011: T010; 013: T036]
- [X] T107 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row in `data-model.md`, the specs of 011, 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, egress sockets opened by Core)**: one invariant is restated and proved,
none encoded as an expected failure; 952 of 952 mutants are killed (the 12 new ones). No gap is
registered: the sandbox service's opening of sockets was a known limitation of phase 2b, recorded as
016 risk R16 and task T059, and INV-COD-14 did not claim otherwise. The counts are 157 invariants,
945 invariant test cases, 1508 without the mutants, 2460 collected, 952 mutants and 55 gaps (1
open, 54 closed). Left for later (016 tasks): the operator's private origins for the proxy (T058).

## Phase 27: The operator's private origins (a follow-up of phase 2b of the coding agent, from a request)

- [X] T108 MEDIUM [US4] Offer the egress proxy the operator's private origins that principle VI allows (016: T058). Restate INV-COD-15: the proxy also forwards HTTPS downloads from an origin that the operator listed with its own private networks (`CODING_EGRESS_PRIVATE_ORIGINS`: exact `https://` host names, each with networks strictly inside the private and shared ranges, within bounds), and only from addresses inside that origin's networks, each answer checked by principle VI's operator policy (`resolve_operator_destination`, whose checks MCP's operator networks now share) and pinned; Core marks such a host on every list with network only because the operator lists it, never because an owner adds it, and the proxy resolves a host that way only when Core marked it and its own setting lists it; the operator's CA (`CODING_EGRESS_PRIVATE_CA_FILE`, read as root before the proxy gives up its privileges) vouches for those hosts only; and the proxy's rules let through exactly those networks ahead of its refusing rules, checked after they are written. Restate INV-COD-14: Core's open request carries the attempt's marks with its host list, and the proxy keeps the attempt's socket only while both are the same. Prove them in `tests/invariants/test_coding_egress.py` (nine new test functions; the tests of the control socket and of the proxy's start adapted) and on a real kernel, in a network namespace of the test's own (`apps/core/tests/sandbox_isolation/test_egress_rules.py`, in the probes job of the sandbox-isolation workflow), and add the required mutants M-COD14-27 to M-COD14-29 and M-COD15-18 to M-COD15-38 (24), with constitution v5.0.0 (principles VI and IX, step 4 of the coding agent's amendment) [done in `apps/core` and the compose files, 2026-12-19: both settings are empty by default, so nothing changes for an installation that does not set them, and an internal name resolves through the operator's own compose override (016 research D79)] (INV-COD-14, INV-COD-15) [context tasks: 016: T058; 009: T016; 011: T011; 013: T037]
- [X] T109 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row in `data-model.md`, the specs of 009, 011, 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, the operator's private origins)**: two invariants are restated and proved,
none encoded as an expected failure; 976 of 976 mutants are killed (the 24 new ones). No gap is
registered: principle VI already allowed an operator's private origins for MCP servers, and the
egress proxy's refusal of every private address was the design of phase 2b, recorded as 016 task
T058, not a flaw. The counts are 157 invariants, 954 invariant test cases, 1522 without the
mutants, 2498 collected, 976 mutants and 55 gaps (1 open, 54 closed). Left for later (016 tasks):
pushes to a git host inside the operator's network through the same origins (T072).

## Phase 28: Pull requests from a coding session's branch (a follow-up of phase 2c of the coding agent, from a request)

- [X] T110 MEDIUM [US4] Let an owner ask Core to open a pull request on GitHub from their coding workspace's branch (016: T074). Catalogue INV-COD-25 in `coding` (aggregate GitAccountLink): a pull request is opened only at its owner's request through Core's API, when git is on and the owner permitted, the workspace is bound to a repository, the owner's account is linked and may write to that repository, and the operator's app is installed on it; its head is always the binding's branch and its base another branch of that repository (the default branch when none is named); its token is minted for that request alone, after those checks, narrowed to the repository's id and to pull requests, and revoked before the answer, never stored, logged, answered or handed to the git proxy or a session; an open pull request from that branch into that base is answered instead of a second one; and GitHub's answer is used only when it names that repository's pull request from that branch into that base, at GitHub's own address. Prove it in `tests/invariants/test_coding_git.py` (two new test functions, over the scripted GitHub, which now answers pull requests) and add the required mutants M-COD25-01 to M-COD25-17 (17); M-COD22-10's text is widened so that it still occurs once [done in `apps/core`, 2026-12-19, with no amendment of the constitution: a session still reaches no API of GitHub's, and the app's Pull requests permission is optional (016 research D80, O34)] (INV-COD-25) [context tasks: 016: T074; 012: T011]
- [X] T111 LOW Bring the documents in line: the counts in `spec.md` (SC-003's gap count with them), `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding context and GitAccountLink in `data-model.md`, the specs of 012 and 016, and the rendered contracts; and split the kill list, which passed the 500 KB that the repository's pre-commit check allows for a file, into `mutation/kill_list.yaml` and `mutation/kill_list_coding.yaml` (the coding agent's sections, spec 016 from phase 2a), read in that order by the runner, the registry and the renderer, every mutant unchanged [done 2026-12-19]

**Checkpoint (2026-12-19, pull requests from a session's branch)**: one invariant is catalogued and
proved, none encoded as an expected failure; 993 of 993 mutants are killed (the 17 new ones). No
gap is registered: a pull request from the session's branch was a later step of the coding agent's
plan (016 T072, split into T074), not a flaw. The counts are 158 invariants, 956 invariant test
cases, 1528 without the mutants, 2521 collected, 993 mutants and 55 gaps (1 open, 54 closed). Left
for later (016 tasks): pushes to git hosts other than github.com (T072).

## Phase 29: The operator's git host for coding sessions (a follow-up of phase 2c of the coding agent)

- [X] T112 MEDIUM [US4] Let a deployment serve its coding sessions' git on a GHE.com subdomain or a GitHub Enterprise Server instead of github.com (016: T072). Catalogue INV-COD-26 in `coding` (aggregate GitAccountLink): the deployment's git host is the one exact HTTPS origin that the operator names in `CODING_GIT_GITHUB_URL`, read by Core's API and the git proxy (github.com when it is left out), never a name under github.com, `ghe.com` itself or a deeper name under it, an IP literal, another port, a path or user information; Core's client of the operator's app and the git proxy reach that host at its own addresses only (its git and sign-in name, and its REST API at `api.github.com`, `api.<name>.ghe.com` or `/api/v3` of a server), with no redirect out of that API; a server's addresses may be private only inside the networks that the operator listed for it (`CODING_GIT_GITHUB_NETWORKS`), which the git proxy alone resolves into and its rules let through, and the operator's CA (`CODING_GIT_GITHUB_CA_FILE`) is trusted for that server alone, beside the public roots and never instead of the name's check; a setting that is not valid turns git off in Core and stops the git proxy; and a link or a binding counts only while its host is the deployment's. Prove it in `tests/invariants/test_coding_git.py` (seven new test functions, among them the real git proxy cloning from and pushing to a stand-in server whose certificate only the operator's CA vouches for, and the restated tests of INV-COD-19, INV-COD-23 and INV-COD-24) and add the required mutants M-COD26-01 to M-COD26-45 (45); the texts of M-COD19-02, M-COD22-09, M-COD22-10, M-COD25-09 and M-COD25-14 follow the code [done in `apps/core`, 2026-12-19, with no amendment of the constitution: principle VI already admits an operator allow-list for an exact origin, and the credential stays the one that principle IX allows (016 research O35, D81); GitLab and Bitbucket wait for the maintainer's decision M20 (016: T075)] (INV-COD-26) [context tasks: 016: T072; 009: T017; 011: T012; 012: T012; 013: T038]
- [X] T113 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding context and GitAccountLink in `data-model.md`, the specs of 009, 011, 012, 013 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, the operator's git host)**: one invariant is catalogued and proved, none
encoded as an expected failure; 1038 of 1038 mutants are killed (the 45 new ones). No gap is
registered: other git hosts were a later step of the coding agent's plan (016 T072), not a flaw.
The counts are 159 invariants, 964 invariant test cases, 1547 without the mutants, 2585 collected,
1038 mutants and 55 gaps (1 open, 54 closed). Left for later (016 tasks): GitLab and Bitbucket,
once the maintainer decides M20 (T075).

## Phase 30: OpenAI's Responses API on the coding agent's route (a follow-up of phase 1 of the coding agent)

- [X] T114 MEDIUM [US3] Let the OpenAI-compatible route serve OpenAI's Responses API, which Codex speaks alone (016: T048, research O36 and D82). Catalogue INV-INF-15 in `accounting` (aggregate InferenceUsageAttempt): `POST /v1/responses` is the route's own completion in a second dialect, checked whole before anything is spent and run through the same beginning as Chat Completions (`_begin`), so the one accounted attempt, the slot and the end after settlement of INV-INF-08 to INV-INF-14 hold for it; the caller's items reach the model in their order, each output only when it answers a call of the model's closest preceding turn, and each call keeps its id, its name and its namespace; a field that names stored state (`previous_response_id`, `conversation`, `prompt`, `background`, stored items) is refused by name and nothing is stored whatever `store` says; no tool is run, so every hosted tool is refused except web search, which is never offered to the model; and every field accepted without being applied is named in `X-ProjectDavid-Ignored-Params`. Prove it in `tests/invariants/test_openai_compat.py` (10 new test functions, 28 cases; the refused credentials and the read-only key's 403 are also checked on the new path) and add the required mutants M-INF15-01 to M-INF15-21 and M-INF10-02 (22); the finds of M-INF09-07, M-INF11-03, M-INF11-08, M-INF12-01 and M-INF13-03 follow the code [done in `apps/core`, 2026-12-19, with no amendment of the constitution: the route keeps no state and runs no tool; the real Codex CLI and the official client were run against the route (016 SC-014)] (INV-INF-15) [context tasks: 016: T048; 007: T013]
- [X] T115 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the accounting row in `data-model.md`, the specs of 007 and 016, and the rendered contracts [done 2026-12-19]

**Checkpoint (2026-12-19, the Responses API)**: one invariant is catalogued and proved, none encoded
as an expected failure; 1060 of 1060 mutants are killed (the 22 new ones). No gap is registered: the
Responses API was a later step of the coding agent's plan (016 D3, T048), not a flaw. The counts are
160 invariants, 992 invariant test cases, 1581 without the mutants, 2641 collected, 1060 mutants
and 55 gaps (1 open, 54 closed). Left for later (016 tasks): the Anthropic Messages API (T076) and
provider keys on the route, once the maintainer decides M1 (T077).

## Phase 31: Anthropic's Messages API on the coding agent's route (a follow-up of phase 1 of the coding agent)

- [X] T116 MEDIUM [US3] Let the route serve Anthropic's Messages API, which Claude Code speaks alone (016: T076, research O37 and D83). Catalogue INV-INF-16 in `accounting` (aggregate InferenceUsageAttempt): `POST /anthropic/v1/messages` is the route's own completion in a third dialect, mounted only when the operator sets `ANTHROPIC_COMPAT_ENABLED` and under a prefix of its own, so Core's own `POST /v1/messages` is untouched; it is checked whole before anything is spent and run through the same beginning as Chat Completions (`_begin`), so the one accounted attempt, the slot and the end after settlement of INV-INF-08 to INV-INF-14 hold for it, with its stop reason, usage and end (or its body) only after settlement; the caller's messages reach the model in their order, each result only when it answers a call of the model's closest preceding turn, and each call keeps its id; each call comes back whole with the input the model wrote; what only Anthropic's own service does (its containers, MCP servers, server tools, files, citations, documents and a tool reference) is refused by name, a deferred tool is never offered, reasoning is shown only when asked for, an effort that is only a hint in this dialect is accepted and named, and every field accepted without being applied is named in `X-ProjectDavid-Ignored-Params`; a refusal comes in Anthropic's own error body. Prove it in `tests/invariants/test_openai_compat.py` (11 new test functions, 42 cases; the refused credentials, the read-only key's 403 and the route's limits are also checked on the new path) and add the required mutants M-INF16-01 to M-INF16-37, M-INF10-03 and M-INF11-09 (39); the find of M-INF11-05 follows the code [done in `apps/core`, 2026-12-20, with no amendment of the constitution: the route keeps no state and runs no tool; the real Claude Code and the official client were run against the route (016 SC-015)] (INV-INF-16) [context tasks: 016: T076; 007: T014]
- [X] T117 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the accounting row in `data-model.md`, the specs of 007 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, the Anthropic Messages API)**: one invariant is catalogued and proved,
none encoded as an expected failure; 1099 of 1099 mutants are killed (the 39 new ones). No gap is
registered: the Anthropic Messages API was a later step of the coding agent's plan (016 D3, T076),
not a flaw. The counts are 161 invariants, 1034 invariant test cases, 1628 without the mutants,
2727 collected, 1099 mutants and 55 gaps (1 open, 54 closed). Left for later (016 tasks): provider
keys on the route, once the maintainer decides M1 (T077).

## Phase 32: Coding calls on every worker (a fix found while approve mode of the coding agent was designed)

- [X] T118 HIGH [US4] Let a coding Run's calls run on every worker (016: T078, research E55 and D84). Register and close GAP-56 (high, `coding`): every worker ends a turn with tool calls by leaving the Run waiting for their answers (`action_required`), the engine ran the calls without writing the Run's status again, and Core's admission of a coding call says yes only to a Run in progress, so on every worker each `terminal` and `file_editor` call was refused before it reached its session. Restate INV-COD-05: since a worker leaves a turn with calls waiting for their answers, the attempt puts its Run back in progress before each call, through the writer that refuses a superseded attempt and a cancelled Run; the admission's rule is unchanged. Prove it in `tests/invariants/test_coding_agent.py` (one new test function; the proofs' stand-in for the worker now leaves the Run waiting after a turn with calls, as every worker does, so every test that plays a call through the engine proves it too) and add the required mutants M-COD05-07 and M-COD05-08 (2) [done in `apps/core`, 2026-12-20, with no amendment of the constitution] (INV-COD-05) [context tasks: 016: T078]
- [X] T119 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, coding calls on every worker)**: no invariant is added and INV-COD-05 is
restated and proved, none encoded as an expected failure; 1101 of 1101 mutants are killed (the 2
new ones). GAP-56 (high, `coding`) is registered and closed in the same change. The counts are 161
invariants, 1035 invariant test cases, 1629 without the mutants, 2730 collected, 1101 mutants and
56 gaps (1 open, 55 closed). Left for later (016 tasks): approve mode, steering, coding Runs that
go on when their stream closes and explorer sub-runs (T045).

## Phase 33: Approve mode for coding Runs (a later step of the coding agent's plan)

- [X] T120 MEDIUM [US4] Let the owner of a coding Run say yes to each command and change before it runs (016: T045, research E56 and D85). Catalogue INV-COD-27 in `coding` (aggregate WorkspaceSession): a Run whose snapshot declares the coding tool in approve mode is offered build mode's tools and works in a build session, and each of its calls but a view runs only after its owner said yes: until then the call's Action is marked as waiting, the Run waits for its client (`action_required`), the owner's stream is told what the call would do and how long it waits (the frame `coding_approval`), and Core's admission refuses the call whatever the engine does; only the owner of the call's Run decides (`POST /v1/actions/{action_id}/decision`), once, while the call waits and the Run has not ended, an owner under erasure decides nothing, and another tenant is told what a missing call tells; the decision is kept on the call's Action and recorded in the Run's ledger (`coding_call_decided`) with the call's tool and operation and nothing of its content; the wait is bounded by the operator's `CODING_APPROVAL_SECONDS`, a wait that runs out and a decision cannot both win (each takes the Run's row lock, then the Action's), and a Run cancelled while its call waits stops waiting at once; a call that is declined, or that nobody decided in time, never reaches the sandbox: its Action ends cancelled or expired with that outcome, the model is told so in a fixed text, and the Run works on; and a coding call is never handed to a client's tool runner (a Run's pending list leaves it out) and no owner writes or deletes one through the Action routes. Restate INV-COD-01 (the modes are plan, build and approve), INV-COD-05 (a call that waits is put back in progress after its owner's yes) and INV-COD-19 (git in build or approve mode). Prove it in `tests/invariants/test_coding_agent.py` (seven new test functions, eight cases, which decide through the real route at the frame while the real engine waits) and `tests/invariants/test_coding_git.py` (approve mode's declaration with git) and add the required mutants M-COD27-01 to M-COD27-31 and M-COD01-10 (32); the finds of M-COD01-08, M-COD01-09, M-COD05-07, M-COD05-08 and M-COD09-02 follow the code [done in `apps/core`, 2026-12-20, with no amendment of the constitution: a call still runs only in its attempt's session after Core's admission, and the owner's yes only narrows what build mode may do (016 research D85)] (INV-COD-27) [context tasks: 016: T045; 005: T051; 006: T012; 012: T013]
- [X] T121 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 005, 006, 012 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, approve mode for coding Runs)**: one invariant is catalogued and proved,
none encoded as an expected failure, and INV-COD-01, INV-COD-05 and INV-COD-19 are restated;
1133 of 1133 mutants are killed (the 32 new ones). No gap is registered: approve mode was a later
step of the coding agent's plan (016 M13, T045), not a flaw. The counts are 162 invariants, 1043
invariant test cases, 1646 without the mutants, 2779 collected, 1133 mutants and 56 gaps (1 open,
55 closed). Left for later (016 tasks): steering (T079), coding Runs that go on when their stream
closes (T080) and explorer sub-runs (T081).

## Phase 34: Steering of coding Runs (a later step of the coding agent's plan)

- [X] T122 MEDIUM [US4] Let the owner of a coding Run send it messages while it works (016: T079, research E57 and D86). Catalogue PI-20 in `coding` (process, spanning runs, harness, ledger and identity): only the owner of a coding Run that has not ended sends it messages (`POST /v1/runs/{run_id}/steering`), another tenant is told what a missing Run tells, an owner under erasure sends nothing, and a Run that does not declare the coding tool or that has ended takes none; at most eight messages wait for a Run, each of at most 8,192 characters, for at most an hour, under a key of the owner's that the owner's erasure removes, and a message is queued under the Run's row lock; the engine takes the waiting messages in at a turn boundary only, after every tool result of the turn and before the next model call, as `user` messages of the Run's thread in the order sent, written together with the ledger's record (`coding_steering_taken`: the turn and how many, never the text) by the attempt that holds the Run, so a superseded attempt writes none and leaves them for the attempt that holds the Run, and a Run that has ended takes none in; the owner's stream is told which messages a boundary took in and, when the Run completed first, which it did not (the frame `coding_steering`), and those are dropped; and a message that a Run took in is never the task or the Run's request to the condensation. Prove it in `tests/invariants/test_coding_agent.py` (six new test functions, which send through the real route and take in through the real engine) and add the required mutants M-PI20-01 to M-PI20-26 (26) [done in `apps/core`, 2026-12-20, with no amendment of the constitution: the waiting messages are the coding tool's own, so the harness still adds no queue, and the record names how many messages a boundary took in, never what they say (016 research D86)] (PI-20) [context tasks: 016: T079; 002: T017; 003: T028; 005: T052; 006: T013; 012: T014; 014: T026]
- [X] T123 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 002, 003, 005, 006, 012, 014 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, steering of coding Runs)**: one invariant is catalogued and proved, none
encoded as an expected failure; 1159 of 1159 mutants are killed (the 26 new ones). No gap is
registered: steering was a later step of the coding agent's plan (016 M13, T079), not a flaw. The
counts are 163 invariants, 1049 invariant test cases, 1660 without the mutants, 2819 collected,
1159 mutants and 56 gaps (1 open, 55 closed). Left for later (016 tasks): coding Runs that go on
when their stream closes (T080) and explorer sub-runs (T081).

## Phase 35: Safe repeats of the coding agent's outside calls (the maintainer's request)

- [X] T124 MEDIUM [US4] Make every coding call that reaches outside the sandbox safe to repeat after a crash or a retry (016: T082, research E58 and D87). Register and close GAP-57 (medium, `coding`): the git proxy sent a push once more on the connection kept from git's discovery when it dropped before the host's answer, and closed git's connection without an answer when the request's time ran out, so that git's HTTP client sent it again, and the repeat, refused by the host as stale, made git print and Core record `rejected` for a push that had landed. Restate INV-COD-21 (a forwarded push reaches the host once: it goes on a connection opened for it and is never sent again, and when no whole answer comes back git is told at once, as its own report, that the push may have landed) and INV-COD-24 (such a push is recorded as `failed`, its result unknown). Register and close GAP-58 (low, `coding`): the pull request route answered a request that another one beat to the opening with 409, and one whose opening's answer was lost with 503, for a pull request that was open. Restate INV-COD-25 (after a refusal because one is open, or a lost answer, Core looks again and answers the open pull request; `created` is true only when GitHub answered this request's opening). Prove them in `tests/invariants/test_coding_git.py` (`test_a_push_reaches_the_host_once_even_when_its_answer_is_lost`, with a dropped connection and an answer after the request's time, against the real proxy, real git and a stand-in host; `test_a_pull_request_asked_for_again_after_a_race_or_a_lost_answer_is_the_open_one` over the scripted GitHub; and the request asked again in the pull request test of T110 now checks that GitHub is not asked to open another) and add the required mutants M-COD21-12 to M-COD21-14, M-COD24-10 and M-COD25-18 to M-COD25-21 (8), with the find of M-COD25-08 following the code [done in `apps/core`, 2026-12-20, with no amendment of the constitution; the SDK's CLI and its ACP mode, which apply a diff to the user's checkout, now do so through a journal that they settle after a crash (012: T015)] (INV-COD-21, INV-COD-24, INV-COD-25) [context tasks: 016: T082; 012: T015]
- [X] T125 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 012 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, safe repeats of the coding agent's outside calls)**: no invariant is
added; three are restated and proved, none encoded as an expected failure; 1167 of 1167 mutants
are killed (the 8 new ones). GAP-57 and GAP-58 are registered and closed. What was already safe
is listed with its reason in 016 research D87: the egress proxy, the app's tokens, account links,
a workspace from a repository, managed billing, a push as git makes it, approve decisions and
steering. The counts are 163 invariants, 1052 invariant test cases, 1665 without the mutants,
2832 collected, 1167 mutants and 58 gaps (1 open, 57 closed). Left for later (016 tasks): coding
Runs that go on when their stream closes (T080) and explorer sub-runs (T081).

## Phase 36: Coding Runs that keep running when their stream closes (a later step of the coding agent's plan)

- [X] T126 MEDIUM [US4] Let the owner of a coding Run ask that it go on when its stream closes, and follow its stream again (016: T080, research E59 and D88). Catalogue PI-21 in `coding` (process, spanning runs, harness and identity): only a coding Run that its owner streams with `keep_running` goes on when its stream closes, and every other Run is still cancelled then (INV-HRN-06 restated); the request is refused while a worker holds the Run and when the Run's buffer cannot be opened, and nothing runs then; the Run's attempt runs in a task of its own in the process that started it, its owner counted as active for account erasure until it ends, and only the Run's own end, the owner's cancel from any process or a stop of the process ends it; each frame is numbered and written to a buffer under the owner's key that holds the newest 8 MiB of frames (a frame of more than 1 MiB as a note of its size), expires an hour after its last frame and ten minutes after its end, is replaced by a new stream of the Run and is removed by the owner's erasure, a failed write leaving a gap and never stopping the Run; the request that started the Run gets every frame whole until it falls more than 8 MiB behind, when it is let go with a note; only the owner follows the buffer (`GET /v1/runs/{run_id}/stream`), after the last frame read, and is told how many frames are gone, which were too long to hold, and why a quiet stream brings nothing more (its worker lost, its attempt ended, its buffer gone); no table and no log keeps a frame (INV-COD-18 restated). Prove it in `tests/invariants/test_coding_agent.py` (seven new test functions, which drive the real route, harness and engine with a scripted sandbox, and the buffer with an in-memory Redis stream that keeps Redis's transaction semantics) and add the required mutants M-PI21-01 to M-PI21-42 (42) [done in `apps/core`, 2026-12-20, with no amendment of the constitution: the attempt's task is the API process's own and the buffer is the coding tool's, so the harness still adds no table, no status, no queue and no process (016 research D88); found on the way: a task that a request starts copies the request's activity, which closes with the request, so the Run's task is created outside it and counts its owner itself (016 research E59)] (PI-21, INV-HRN-06, INV-COD-18) [context tasks: 016: T080; 002: T018; 005: T053; 012: T016; 014: T027]
- [X] T127 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 002, 005, 012, 014 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, coding Runs that keep running when their stream closes)**: one invariant
is catalogued and proved and two are restated and proved, none encoded as an expected failure;
1209 of 1209 mutants are killed (the 42 new ones). No gap is registered: Runs that go on without
their stream were a later step of the coding agent's plan (016 M13, T080), not a flaw. The counts
are 164 invariants, 1059 invariant test cases, 1678 without the mutants, 2887 collected, 1209
mutants and 58 gaps (1 open, 57 closed). Left for later (016 tasks): explorer sub-runs (T081).

## Phase 37: Explorer sub-runs (the last later step of the coding agent's plan)

- [X] T128 MEDIUM [US4] Let a coding Run send read-only explorers to search its workspace in parallel (016: T081, research E60 and D89). Catalogue INV-COD-28 in `coding` (aggregate WorkspaceSession): only a Run whose own snapshot declares explorers (`"explore": true`, refused where the operator's `CODING_EXPLORERS` is 0 and beside a function named explore) is offered `explore`, with 1 to `CODING_EXPLORERS` tasks (default 3, at most 8) of at most 4,000 characters; each task becomes an explorer, a Run of the same owner with the Run's model, on a thread of its own and an Assistant in plan mode with the Run's environment, bound to the Run and the call's Action by the engine's metadata `coding_explorer` (INV-AUT-03 restated: no client writes it) and run through Core's own route with the owner's key, so that it is admitted, billed and limited like any Run of its owner; Core admits an explorer's calls only while the Run is in progress and the call is open, for a Run of the same owner that declares explorers in the same environment, and only when the explorer's own declaration is plan mode with no network, no git and no explorers, and the sandbox gives it a read-only session of its own on the Run's workspace, counted under the Run, with no network and no git whatever the admission says (INV-COD-05 restated); the Run is told each explorer's last answer, cut to its share of the call's output, or how it ended; the record holds counts, outcomes, durations and Run ids, never a task or a report (INV-COD-10 restated); the call is kept from a client's tool runner and from its owner's writes, and no other Run is offered it (INV-COD-01 restated); and the explorers stop when the call ends, after `CODING_EXPLORER_SECONDS`, or when the Run's stream closes, even one that is being created, their threads deleted once their Runs have ended and the Assistant once all have. Prove it in `tests/invariants/test_coding_agent.py` (18 new test functions, 21 cases, which drive the real route, admission, harness and engine with scripted explorers and a scripted sandbox, and the sandbox service's sessions) and add the required mutants M-COD28-01 to M-COD28-90, M-COD01-11 to M-COD01-14, M-COD05-09 to M-COD05-12, M-COD10-04 and M-AUT03-12 (105) [done in `apps/core`, 2026-12-20, with no amendment of the constitution: an explorer is an ordinary Run of its owner that the same engine runs through Core's own route, so the harness still adds no table, no status, no queue and no process (016 research D89); found on the way: a delegation's child Runs have no attempt of their own, so Core would admit no coding call of theirs, and a cancel that reaches a creation while its insert runs in a thread would leave the row unknown to the engine, so explorers are top-level Runs and their creation is shielded (016 research E60)] (INV-COD-28, INV-COD-01, INV-COD-05, INV-COD-10, INV-AUT-03) [context tasks: 016: T081; 005: T054; 006: T014; 012: T017; 013: T039; 014: T028; 015: T045]
- [X] T129 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the specs of 005, 006, 012, 013, 014, 015 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, explorer sub-runs)**: one invariant is catalogued and proved and four are
restated and proved, none encoded as an expected failure; 1314 of 1314 mutants are killed (the 105
new ones). No gap is registered: explorer sub-runs were the last later step of the coding agent's
plan (016 M13, T081), not a flaw. The counts are 165 invariants, 1080 invariant test cases, 1713
without the mutants, 3027 collected, 1314 mutants and 58 gaps (1 open, 57 closed). Every later
step of the coding agent's plan is built.

## Phase 38: The owner's network credentials (constitution 6.0.0)

- [X] T130 HIGH [US4] Let an owner store a credential for a host and let the egress proxy add it to the downloads of their coding sessions from that host (016: T047, research E61, D90, O38, M21 and R22). Catalogue INV-COD-29 in `coding` (a new aggregate, NetworkCredential): an owner stores with their own key at most one credential for an exact host name, as a bearer token, as basic credentials or as one header of their naming (never a header that frames, routes or tunnels a request, a cookie, a range or a condition), at most as many as the operator's `CODING_EGRESS_CREDENTIALS` allows (default 0, which turns them off), only while the operator permits the owner network and the owner is not being erased, and never with a read-only key (INV-AUT-11); it is kept encrypted in the credentials table under an id derived from the owner and the host, shown to its owner as the host, the kind and the times and never its value (the body is read by hand and bounded, so no refusal repeats it), found by its owner alone (another tenant is told what a missing one tells), dropped at once from the proxy's live sessions when it is replaced or deleted or its owner's erasure begins, and deleted with the account; a Run's snapshot names the hosts whose requests carry it (`"credentials": [hosts]`, at most 8 exact names, only with the allow-list, each on the session's list), Core's admission reads those rows after its transaction and hands them to the egress proxy on its control socket and to nothing else, and the model is told only which hosts carry the owner's credential. And INV-COD-30 in `coding` (aggregate WorkspaceSession): the egress proxy adds exactly one header, for the tunnel's own host, after every check of the request, replacing the session's own header of that name, never to a refused request, a redirect or another name, still refusing the session's own credential headers and forwarding nothing but a download with one; it checks each credential again, keeps them in memory for the session's life, and logs that a request carried one, never what it was. Restate INV-COD-01 (the declaration's `credentials` among its refusals and in the snapshot only when it names a host), INV-COD-14 (Core's open request carries the credentials and a kept socket takes the call's) and INV-COD-16 (no credential from the session; the proxy's own only under INV-COD-30). Prove it in `tests/invariants/test_coding_credentials.py` (41 test functions, 130 cases, which drive the real routes over the suite's database with real encryption, the real declaration and admission, and the real egress proxy on real Unix sockets with a local upstream over TLS), exempt the route walk's path parameter `host` in `tests/invariants/test_iam.py` (a credential has no identifier to guess; INV-COD-29 proves its owner's answer) and add the required mutants M-COD29-01 to M-COD29-62, M-COD30-01 to M-COD30-29, M-COD01-15 to M-COD01-19 and M-COD14-30 (97) [done in `apps/core`, `packages/sdk` and the three `.env` examples, 2026-12-20, with constitution v6.0.0 (MAJOR: principle IX's "with no credential" is relaxed for the owner's own credential at its own host, and principle V's release of a credential gains the egress proxy; 016 plan, step 5): a proxy that holds and adds a secret is a weaker guarantee than one that adds none, so the change is MAJOR as steps 1 to 4 were (016 research D90, M21 and R22); found on the way (016 research E61): an exception that h11 raises for a header value holds the whole value, so a value is checked when it is stored and again before a header is made and no error holds one; a validation error of FastAPI repeats the input, so the route reads the body itself; a deny list cannot cut one name out of an operator's wildcard, so the declaration and the policy test it for each name; a kept socket would keep a credential that changed, so a kept socket's `open` replaces them and a replacement or a deletion makes the proxy forget the host; and the credentials table's ids are free text and the table also holds provider keys and git links, so the id is derived and the cap counts the kind `network` only] (INV-COD-29, INV-COD-30, INV-COD-01, INV-COD-14, INV-COD-16) [context tasks: 016: T047; 002: T019; 009: T018; 011: T013; 012: T018; 013: T040; 015: T046]
- [X] T131 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the constitution check and the version in `plan.md` and `gap-report.md`, the context map and the coding aggregates in `data-model.md`, the specs of 002, 009, 011, 012, 013, 015 and 016, the rendered contracts, and the kill list's time limit in `.github/workflows/_invariants.yml` [done 2026-12-20]

**Checkpoint (2026-12-20, network credentials)**: two invariants are catalogued and proved and three
are restated and proved, none encoded as an expected failure; 1411 of 1411 mutants are killed (the
97 new ones). No gap is registered: credentials for private registries were a later step of the
coding agent's plan (016 T047), not a flaw. The counts are 167 invariants, 1210 invariant test
cases, 1877 without the mutants, 3288 collected, 1411 mutants and 58 gaps (1 open, 57 closed). The
cache of anonymous downloads (016 T083) followed the same day, as the next phase.

## Phase 39: The cache of anonymous downloads (no amendment)

- [X] T132 MEDIUM [US4] Let the egress proxy keep what the sessions of an owner downloaded anonymously and give it again to that owner's later sessions (016: T083, research E62, D91, O39, M22 and R23). Catalogue INV-COD-31 in `coding` (aggregate WorkspaceSession): with a cache of the operator's size (`CODING_EGRESS_CACHE_MB`, whole megabytes from 0 to 4,096, 0 by default, which keeps nothing; read by the proxy alone and named in the proxy's environment by every compose file) the proxy keeps only a `GET` for a host of the session's list that is neither one of the operator's private origins nor one for which the session carries the owner's credential, whose request asks nothing of a cache (no `Authorization`, `Proxy-Authorization`, `Cache-Control`, `Pragma`, `Range` or conditional header, and at most one `Accept` and one `Accept-Encoding`), and whose answer is a 200 that its host gave a lifetime (`s-maxage`, else `max-age`, less its `Age`; never guessed, and an hour at most), that is not marked `no-store`, `no-cache` or `private`, varies by nothing but `Accept`, `Accept-Encoding` and `Authorization`, is ended by its own length or its own chunks and is no larger than an object may be; the cookie it sets is neither kept nor given. The key begins with the owner's hash and holds the host, the target and the two headers, so an answer is never given to another owner, host, target or representation. A kept answer is given only to a request that has passed the tunnel's checks, the request's rules and the session's bounds, before the name is resolved; it counts its bytes against the session's budget and is refused as the download is once they would pass it, says its `Age`, and is one log line with the outcome `cached` and no path, query, header or body. The cache is memory alone, never a file or a volume, bounded (an owner may hold a quarter of it, the answers still arriving count too, expired ones are swept each minute), and Core's `forget` of an owner, sent when the account is erased, drops the owner's answers at once. Restate INV-COD-16 (what a request must be to be looked up or kept and the outcome of a hit), INV-COD-17 (the bounds and the log line of a hit) and INV-COD-30 (a host for which the session carries the owner's credential is neither answered from the cache nor kept in it). Prove it in `tests/invariants/test_coding_egress_cache.py` (37 test functions, 149 cases, which drive the real proxy on real Unix sockets with a local upstream over TLS, and the cache's own rules), add the required mutants M-COD31-01 to M-COD31-110 (110) [done in `apps/core`, `packages/platform` and the three `.env` examples, 2026-12-20, with no change of the constitution (6.0.0): the cache holds no secret and sends nothing to any address; found on the way (016 research E62): two of the default list's registries (npm's and Maven Central) set a cookie on every answer, so an answer that sets one is kept without it instead of not at all, and an answer that varies by `Authorization` (GitHub's raw files) is kept too, because no request that is kept or served has one; the headers of the default list's hosts were read (016 research O39); the proxy writes a cache entry just after the guest has read the last byte of the answer, so the tests wait for it instead of reading the cache at once] (INV-COD-31, INV-COD-16, INV-COD-17, INV-COD-30) [context tasks: 016: T083; 002: T020; 011: T014]
- [X] T133 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the constitution check in `plan.md`, the context map and the coding aggregates in `data-model.md`, the specs of 002, 011 and 016, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, the cache of anonymous downloads)**: one invariant is catalogued and
proved and three are restated and proved, none encoded as an expected failure; 1521 of 1521 mutants
are killed (the 110 new ones). No gap is registered: the caching mirror was a later step of the
coding agent's plan (016 T047's split, T083), not a flaw. The counts are 168 invariants, 1359
invariant test cases, 2033 without the mutants, 3554 collected, 1521 mutants and 58 gaps (1 open,
57 closed). Every step of the coding agent's plan that waits for nothing but this repository is
built; what is left waits for the maintainer's decisions (M1, M20), an operator's step (T043) or a
release (T073).

## Phase 40: The outbound gateway (the maintainer's request, constitution 6.1.0)

- [X] T134 MEDIUM [US4] Give the platform one outbound gateway module with separate planes (017: T005 to T023, research D1 to D18). Catalogue the context `gateway` (spec 017; aggregates EgressPlane, EgressTunnel and NetworkPlacement) and its invariants: every connection of Core whose destination a tenant or a model chooses (MCP calls and discovery, a web read and every request of its page, the SERP read, favicons) is a tunnel of the agent egress plane to the address that Core's policy pinned, the modules that open outbound clients are a closed list, a call fails as an unreachable destination does when the plane is missing, and only `AGENT_EGRESS_UNSAFE_DIRECT=true`, which no shipped configuration sets, connects directly, with a log line at start and for each connection (INV-GWY-01); the plane checks the address again for the tunnel's purpose and origin, resolves no name for Core, adds nothing to a tunnel and reads nothing in it (INV-GWY-02); it serves only on its two Unix sockets, puts its routing rules in place and checks them (passing over its own addresses and nothing else), then holds no root, no capability and no credential (INV-GWY-03); it bounds tunnels per owner, per Run and in all, and each tunnel's bytes, life and idle time, and records each tunnel once with no path, query, header or body (INV-GWY-04); SearxNG reaches only port 443 of the listed engines' hosts, through a relay in its namespace and the plane's search socket, which resolves the names itself (INV-GWY-05); the browser and SearxNG share an internal network only with Core's API, in every compose file and generator that the repository ships (INV-GWY-06). Catalogue INV-ARC-04 in `platform`: the coding egress proxy, the git proxy and the agent plane share one core package (`outbound/`) and import nothing of one another. Restate PI-06 and INV-TOL-04 and INV-TOL-05 (a web read's requests and an MCP connection go through the plane) and INV-AUT-18 (SearxNG's key is the deployment's own). Register and close GAP-59 (medium: Core's own policy was the only wall of those connections), GAP-60 (medium: the browser on the platform's shared network, with a route out), GAP-61 (medium: SearxNG on the shared network, reaching its engines directly, with its cache in the platform's Redis), GAP-62 (low: no bound or record of those connections per owner or per Run), GAP-63 (low: the git proxy imported the coding egress proxy's modules) and GAP-64 (low: SearxNG's fixed secret key, the generated one passed under a name it does not read). Prove it in `tests/invariants/test_outbound_gateway.py` (32 test functions, over the real plane and Core's real clients with stand-in destinations) and add the required mutants M-GWY01-01 to M-GWY06-09, M-TOL-23, M-TOL-24, M-AUT18-03 to M-AUT18-05 and M-ARC04-01 to M-ARC04-04 (79) [done in `apps/core`, `packages/platform` and `tools/deploy`, 2026-12-20, with constitution 5.1.0 (principle VI gains a paragraph); also proven on a real kernel (`apps/core/tests/sandbox_isolation/test_agent_egress_rules.py`) and on a real engine (`agent_egress_network.py`, in the image job of the sandbox-isolation workflow), which found that the plane did not start beside the operator's MCP server, because a neighbour of the server's exception was the plane's own address, fixed; the measurements found a wait of up to 40 ms on each MCP request (Nagle's algorithm on the plane's connections), fixed (017 research, sections 10 and 11)] (INV-GWY-01 to INV-GWY-06, INV-ARC-04, PI-06, INV-TOL-04, INV-TOL-05, INV-AUT-18) [context tasks: 017: T005 to T023; 009: T018; 011: T013; 013: T039; 015: T045; 016: plan.md, source layout]
- [X] T135 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the constitution, its check and its version in `plan.md` and `gap-report.md`, the context map in `data-model.md`, the specs of 009, 011, 013, 015, 016 and 017, and the rendered contracts [done 2026-12-20]

**Checkpoint (2026-12-20, the outbound gateway)**: seven invariants are catalogued and proved and
four are restated and proved, none encoded as an expected failure; 1600 of 1600 mutants are killed
(the 79 new ones). Six gaps are registered and closed (GAP-59 to GAP-64). The counts are 175
invariants in 17 contexts, 1391 invariant test cases, 2110 without the mutants, 3710 collected,
1600 mutants and 64 gaps (1 open, 63 closed). Left for later (017 tasks): a closed API (T024) and
an MCP-aware plane for untrusted clients (T025).

## Phase 41: What a client needs from Core before a workbench (no amendment)

- [X] T136 MEDIUM [US4] Build the five tasks of the coding agent's phase 5 (016: T084 to T088, research E63, E64, D92 to D96) and catalogue their rules. In `coding` (aggregate WorkspaceSession): INV-COD-32, `GET /v1/coding/capabilities` tells its caller, and no one else, what a declaration may use and within which limits, each switch being what Core's own rule accepts for the caller's owner, each number the bound at which it refuses, the limits those that the sandbox service reads, and no secret, private origin or other owner's data in it; INV-COD-33, the sandbox service holds at most `CODING_SESSIONS_TOTAL` live sessions (8, the ones being opened and explorers' counted, whatever the number of calls at once) and an owner at most `CODING_WORKSPACES_PER_OWNER` workspaces (10, none counted twice, no two creations passing together, refused before a transfer and again where it lands), in fixed words and with 429 on every route; INV-COD-34, the quarantine of an erasure cancels the account's coding Runs that have not ended, through the Run service, and no other Run, a failure of one Run's cancel or of the listing stopping neither the quarantine nor the others and leaving a fixed log line only. In `accounting`: INV-INF-17, the policy that the platform ships to the billing service bounds each model's completion at Core's cap and its prompt at no less than the window, names every public model and no unknown one. Tests: `test_coding_capabilities.py` (27 cases), the INV-COD-33 block of `test_coding_agent.py` (9 functions) and `test_managed_bridge_policy.py` (3); 70 required mutants M-COD32-01 to M-COD32-30, M-COD33-01 to M-COD33-24, M-COD34-01 to M-COD34-10 and M-INF17-01 to M-INF17-06 in the new `kill_list_limits.yaml`, all killed; the finds of M-COD29-30 and M-COD29-31 follow the refactored count. The SDK's frame ids and client (5 and 5 tests). No gap: the fourth item of E63 was a missing feature, not a flaw [done 2026-12-21]
- [X] T137 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the kill list's files, the specs of 007 and 016 (the contract `capabilities.md`, the limits, the texts, the decisions of 2026-12-21), the env examples and every compose file and generator that passes the sandbox's settings, and the rendered contracts [done 2026-12-21]

**Checkpoint (2026-12-21, phase 5 of the coding agent)**: four invariants are catalogued and proved,
none encoded as an expected failure; 1670 of 1670 mutants are killed (the 70 new ones). No gap is
registered. The counts are 179 invariants in 17 contexts, 1431 invariant test cases, 2167 without
the mutants, 3837 collected, 1670 mutants and 64 gaps (1 open, 63 closed).

## Phase 42: the eight minor points of an independent review (no amendment)

- [X] T138 MEDIUM [US4] Fix the eight minor points that a review of the coding agent's pull request with a fresh context named on 2026-12-21 (016: T089 to T095) and restate the rules they touch, with no new invariant: INV-COD-23 (the git link's permission check counts only an answer that names the linked account's id, so a login that passed to another account lends nothing), INV-COD-29 (a credential's removal that the proxy does not answer is tried three times and then said in one fixed log line), INV-INF-14 (the route of a reply that is sent whole looks for its caller at least once in every keepalive, and a caller who left or a request that was cancelled ends a call to a local model and gives its slot back; a managed call is never cut short; 007: T016), INV-GWY-01 (Core builds one client of each kind when it starts and says in its log when a pool cannot take the plane's backend; 017: T026), INV-COD-03 (an archive that cannot be unpacked is refused in a fixed code and never ends the guest with an error), INV-COD-05 (the sessions that are being opened count in an owner's Runs and in a Run's explorers) and PI-20 (a take-in that fails for any reason puts the steering messages back). Tests: 41 new cases (4 functions of 24 cases in `test_openai_compat.py`, 3 functions of 8 cases, 1 and 1 of 2 cases in `test_coding_agent.py`, 2 functions each in `test_coding_git.py`, `test_coding_credentials.py` and `test_outbound_gateway.py`); 49 required mutants in the new `kill_list_review.yaml` (M-COD23-17 to M-COD23-24, M-COD29-63 to M-COD29-70, M-INF14-03 to M-INF14-16, M-GWY01-13 to M-GWY01-19, M-COD03-03 to M-COD03-06, M-COD05-13 to M-COD05-17, M-PI20-27 to M-PI20-29), all killed, and the finds of M-GWY01-10, M-COD28-75, M-COD33-07 and M-COD33-08 follow the refactored code. No gap: none of the eight was a rule that the code broke where the catalogue says it holds [done 2026-12-21]
- [X] T139 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the kill list's files, the contracts of 016 (the git link, the credentials, the three dialects, the workspace session, the coding tools) and of 017 (the agent egress client), the tasks of 007, 016 and 017, and the rendered contracts [done 2026-12-21]

**Checkpoint (2026-12-21, the independent review)**: no invariant is added and none is encoded as an
expected failure; 1719 of 1719 mutants are killed (the 49 new ones). No gap is registered. The counts
are 179 invariants in 17 contexts, 1472 invariant test cases, 2210 without the mutants, 3929
collected, 1719 mutants and 64 gaps (1 open, 63 closed).

## Phase 43: what a second reading of the merged coding agent found (no amendment)

- [X] T140 HIGH [US2] [US4] Evaluate the merged code of the coding agent (016) and the outbound gateway (017) once more, on the maintainer's request of 2026-12-21, as it stands on `dev` and with the real application started and asked at its routes, and close what it found: GAP-65 (high, INV-HRN-01 and INV-COD-01: no Run that was asked for at the completions route got its Agent Mode attempt or its coding tool; 014: T029, 016: T096), GAP-66 (high, INV-COD-12: a call that was never answered made every later coding Run of its thread fail; 016: T097), GAP-67 (high, INV-COD-04 to INV-COD-07: a workspace could be emptied or removed while it was in use; 016: T098), GAP-68 (medium, INV-COD-16 and INV-COD-21: one request of a guest could stop a proxy that every session shares; 016: T099), GAP-69 (low, INV-COD-31: the cache could keep an answer to a credential and an erased owner's download; 016: T100), GAP-70 (low, INV-INF-11, INV-INF-15, INV-INF-16 and INV-COD-29: an unexpected JSON value answered a plain 500; 007: T017, 016: T101), GAP-71 (medium, INV-HRN-08: a worker that had lost its Run could still write into its thread; 014: T030) and GAP-72 (medium, INV-COD-04: with the coding tool switched off nothing deleted the workspaces that were kept, and an erasure said that it had; 016: T105), with INV-COD-28 and PI-21 restated for two loops that did more work than their input asks for (016: T102). Tests: 44 new cases (2 new functions of 11 cases in `test_agent_harness.py`, 10 of 16 in `test_coding_agent.py`, 3 of 6 in `test_coding_condensation.py`, 1 in `test_coding_egress.py`, 2 in `test_coding_egress_cache.py`, 3 of 4 in `test_coding_git.py`, 1 of 3 in `test_openai_compat.py` and 1 case more in `test_coding_credentials.py`), each of which fails on the code before its fix; 52 required mutants in `kill_list_review.yaml` (M-HRN01-07, M-HRN08-29 to M-HRN08-34, M-COD04-15 to M-COD04-24, M-COD05-18, M-COD06-06, M-COD06-07, M-COD07-03, M-COD07-04, M-COD12-09 to M-COD12-18, M-COD16-09, M-COD16-10, M-COD21-15 to M-COD21-19, M-COD28-96, M-COD29-71, M-COD31-111 to M-COD31-113, M-PI21-43 to M-PI21-45, M-INF11-10, M-INF11-11, M-INF15-22, M-INF16-38 and M-INF16-39), all killed, and the finds of M-COD07-02, M-COD31-87, M-COD31-91, M-PI21-10 and M-PI21-11 follow the code [done 2026-12-22]
- [X] T141 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the kill list's files, the contracts and the data model of 016, the tasks of 007, 014 and 016, and the rendered contracts [done 2026-12-22]

**Checkpoint (2026-12-22, the second reading)**: no invariant is added and none is encoded as an
expected failure but GAP-53's; GAP-65 to GAP-72 are registered and closed; 1771 of 1771 mutants are
killed (52 of them new). The counts are 179 invariants in 17 contexts, 1516 invariant test cases,
2273 without the mutants, 4044 collected, 1771 mutants and 72 gaps (1 open, 71 closed).

## Phase 44: the same Runs on a MySQL server (no amendment)

- [X] T142 HIGH [US2] [US4] Run Agent Mode on MySQL, the server that Core uses, since T140 made every Agent Mode Run of a deployment enter the harness for the first time and no proof had ever shown its row locks at work (the suite's SQLite has none): two parties at a time on one Run, then all of them at once, then the application with a scripted model, on a server set up as its official image runs it. Close what it found: GAP-73 (high, PI-22 and INV-HRN-06: a cancel, a takeover, a decision or an answer failed when it met a write of the Run's worker; 006: T015, 014: T031), GAP-74 (high, PI-22, INV-HRN-03, INV-HRN-06, INV-HRN-08 and PI-15: a writer that had waited for a Run decided from what it had read before, so that two workers could execute one Run, a cancelled Run got an attempt that nothing ended and one answer was recorded twice; 006: T016, 014: T031) and GAP-75 (medium, PI-22: the first writes of different Runs refused each other; 006: T017, 007: T018), under the new rule PI-22, owned by the ledger and spanning runs, harness, coding and accounting: a Run's writers take its rows in one order, ask for what is committed first and decide once the Run's row is theirs. Rejected: a retry of what MySQL ended, READ COMMITTED for the whole engine and a lock in Redis (014 research D12). Tests: 12 functions of 51 cases in the new `test_run_record_locks.py`, which reads the locks off the statements that Core sends for each of 36 writers, lets another writer commit where one would wait, and scans Core's code for a transaction that writes to a Run's record without the request; 40 of them fail on the code before the change. 32 required mutants in `kill_list_review.yaml` (M-PI22-01 to M-PI22-32), all killed, and the finds of M-HRN01-05, M-HRN08-15, M-HRN08-20 and M-HRN08-21 follow the code. No table, column, route, setting or frame changes [done 2026-12-22]
- [X] T143 LOW Bring the documents in line: what the lock sections of 001, 005, 006, 007 and 014 say, the coverage limits of `research.md`, the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the kill list's files, the tasks of 005, 006, 007, 014 and 016, and the rendered contracts [done 2026-12-22]

**Checkpoint (2026-12-22, a MySQL server)**: PI-22 is added and enforced; GAP-73 to GAP-75 are
registered and closed; none but GAP-53 is encoded as an expected failure; 1803 of 1803 mutants are
killed (32 of them new). The counts are 180 invariants in 17 contexts, 1567 invariant test cases,
2335 without the mutants, 4138 collected, 1803 mutants and 75 gaps (1 open, 74 closed). A MySQL
server in CI is left to T043.

## Phase 45: a cancel that the engine meets at its own write (no amendment)

- [X] T144 LOW [US2] Close what the same Runs also showed: GAP-76 (low, INV-RUN-04: a cancel that came between the engine's check and its write was stored as a failure of the cancelled Run; 005: T056), with INV-RUN-04 restated, 2 test functions of 4 cases that fail on the code before the change, and the required mutants M-RUN-43 and M-RUN-44. Every scenario of the application over a scripted model (a coding Run, its explorers, approve mode, steering, a Run that keeps running, a cancelled Run and the next one on its thread, two drivers, a client's function, research delegation, recovery after a killed worker) was run on SQLite and on a MySQL 8.0 server, with the same results. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md`, `tests/invariants/README.md` and the documents of 005, 006 and 014, and the rendered contracts, follow [done 2026-12-22]

**Checkpoint (2026-12-22, a cancel at the engine's own write)**: no invariant is added and none but
GAP-53 is encoded as an expected failure; 1805 of 1805 mutants are killed (2 of them new). The counts
are 180 invariants in 17 contexts, 1571 invariant test cases, 2340 without the mutants, 4145
collected, 1805 mutants and 76 gaps (1 open, 75 closed).

## Phase 46: the check of an API key, and a MySQL server in CI (no amendment)

- [X] T145 MEDIUM [US1] Take the check of an API key off the event loop, on the maintainer's request of 2026-12-22: GAP-77 (medium, INV-IAM-11, a new invariant: while Core computed the hash of a key, a quarter of a second, it served no other request and no stream; 002: T021). `get_api_key` stays the one check, with the same answers, and hands what waits or computes to a worker thread behind a limit of its own (research D12). Rejected: a plain dependency in the pool that the routes and the Runs share, and a cache of verified keys. Tests: 4 functions of 7 cases in `test_iam.py`, which fail on the code before the change; the required mutants M-IAM11-01 to M-IAM11-06 [done 2026-12-22]
- [X] T146 MEDIUM [US1] [US2] [US4] Run the meetings of T142 in CI, on a MySQL server, with every change (T043), and let the requests that write to no Run's record meet too: 156 cases in the new `test_mysql_meetings.py`, over `mysql_server.py`, which stops one party at each of its points, lets the other run until it ends or waits, and compares what the two leave with what they leave in turns (research D11). Close what it found: GAP-78 (medium, PI-22, PI-02, INV-IAM-06, INV-INF-05 and INV-CNV-01, in seven places: two accounts asked for with a key, two account deletions, the revocation of a provider key beside a model call and of an API key beside the account's deletion, a tool's answer and a delegation beside another worker, a thread deleted twice; 002: T022, 003: T029, 006: T019, 007: T019). 14 required mutants in the new `kill_list_mysql.yaml`, which `run_kill_list.py --mysql` runs. The writers of a Run move from `test_run_record_locks.py` to `run_writers.py`, which both modules use. No table, column, route or setting changes; a second request to delete a thread is answered 404 instead of 500 [done 2026-12-22]
- [X] T147 LOW Bring the documents in line: what the lock sections of 001, 002, 003, 005, 006, 007 and 014 say, decisions D11 and D12 and the coverage limits of `research.md`, the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, how to run the tests that need the server, the tasks of 002, 003, 005, 006, 007, 014 and 016, and the rendered contracts [done 2026-12-22]

**Checkpoint (2026-12-22, MySQL in CI)**: INV-IAM-11 is added and enforced; GAP-77 and GAP-78 are
registered and closed; none but GAP-53 is encoded as an expected failure; 1825 of 1825 mutants are
killed (20 of them new, 14 on MySQL). The counts are 181 invariants in 17 contexts, 1734 invariant
test cases, 2509 without the mutants (156 of them on MySQL), 4334 collected, 1825 mutants and 78 gaps
(1 open, 77 closed).

## Phase 47: pull requests in private repositories (no amendment)

- [X] T148 MEDIUM [US4] Close what the coding agent's first task on GitHub itself showed: GAP-79 (medium, INV-COD-25: the token of a pull request could not read the two branches that it names, so GitHub refused every one in a private repository; 016: T107), with INV-COD-25 restated. The suite's scripted GitHub refuses now what GitHub refuses there. Tests: 1 new function of 2 cases and 2 extended in `test_coding_git.py`, which fail on the code before the change; the required mutant M-COD25-22, and the finds of M-COD25-04 and M-COD25-05 follow the code. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` (whose table also lacked GAP-50, GAP-77 and GAP-78) and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-22]

**Checkpoint (2026-12-22, pull requests in private repositories)**: no invariant is added and none but
GAP-53 is encoded as an expected failure; GAP-79 is registered and closed; 1826 of 1826 mutants are
killed (1 of them new). The counts are 181 invariants in 17 contexts, 1736 invariant test cases, 2511
without the mutants (156 of them on MySQL), 4337 collected, 1826 mutants and 79 gaps (1 open, 78
closed).

## Phase 48: what the coding agent's first trials beside another harness showed (no amendment)

- [X] T149 MEDIUM [US4] Close three faults of the coding agent's own that its first trials on a task of a public benchmark showed: GAP-80 (medium, INV-COD-35, a new invariant: the words that a model writes beside its calls were dropped from the thread; 016: T108), GAP-81 (medium, INV-COD-36, a new invariant: one model answer that broke off ended the Run; 016: T109) and GAP-82 (low, INV-COD-01 restated: the instructions named a folder that the Run's environment did not have; 016: T110). Tests: 14 functions of 30 cases in the new `test_coding_model_calls.py`, over the real workers, the real engine and scripted providers, and 1 in `test_coding_agent.py`; 51 required mutants in the new `kill_list_model_calls.yaml`. No table, column, route or setting changes. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, trials beside another harness)**: INV-COD-35 and INV-COD-36 are added and
enforced; GAP-80 to GAP-82 are registered and closed; none but GAP-53 is encoded as an expected
failure; 1877 of 1877 mutants are killed (51 of them new). The counts are 183 invariants in 17
contexts, 1767 invariant test cases, 2555 without the mutants (156 of them on MySQL), 4432 collected,
1877 mutants and 82 gaps (1 open, 81 closed).

## Phase 49: the coding agent's own time for a step, and the steps of a task (no amendment)

- [X] T150 MEDIUM [US4] Close what the records of the same trials showed when they were read again: GAP-83 (medium, INV-COD-37 and INV-IAM-12, two new invariants: a coding Run lost a second of the platform's own at every call; 016: T111, 002: T023), GAP-84 (medium, INV-COD-38, a new invariant: the model was told neither how many steps it has nor how a task ends, and the owner's `max_turns` bound no coding Run; 016: T112) and GAP-85 (medium, INV-COD-37: the first line of every context was the time of the call, so no prompt cache could serve a coding Run; 016: T111), with INV-COD-36 restated (the number of steps that are left is the one thing that a further try may be told anew). Tests: 8 functions of 14 cases in `test_coding_model_calls.py` and 3 of 6 in `test_iam.py`; 36 required mutants (M-COD37-01 to -12, M-COD38-01 to -16, M-IAM12-01 to -08), and M-IAM-03 follows the check of a key to its new place. The nightly kill list, which had come close to its limit of 90 minutes, runs in three parts (`run_kill_list.py --part K/N`), and `test_harness.py` checks that the parts are the whole list. No table, column, route or setting changes. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, the time and the steps of a coding task)**: INV-IAM-12, INV-COD-37 and
INV-COD-38 are added and enforced; GAP-83 to GAP-85 are registered and closed; none but GAP-53 is
encoded as an expected failure; 1913 of 1913 mutants are killed (36 of them new). The counts are
186 invariants in 17 contexts, 1787 invariant test cases, 2594 without the mutants (156 of them on
MySQL), 4507 collected, 1913 mutants and 85 gaps (1 open, 84 closed).

## Phase 50: an import after the Files service's new storage (no amendment)

- [X] T151 MEDIUM [US4] Close what showed when the storage of spec 018 was read against what the coding agent keeps in the Files service: GAP-86 (medium: the import of an archive still took its connection to the Samba share from the Files service, which no longer holds one, so every import failed; 016: T113), with INV-COD-04 restated. Tests: 1 new function of 2 cases in `test_coding_agent.py`, which stores the archive with the real Files service and fails on the code before the change, and 1 of 9 cases in Core's own `test_coding_tool.py`, for each storage that a record can name; the required mutants M-COD04-25 and M-COD04-26. The inventory of spec 018 names the import. No table, column, route or setting changes. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, an import after the new storage)**: no invariant is added and none but GAP-53
is encoded as an expected failure; GAP-86 is registered and closed; 1915 of 1915 mutants are killed (2
of them new). The counts are 186 invariants in 17 contexts, 1789 invariant test cases, 2597 without
the mutants (156 of them on MySQL), 4512 collected, 1915 mutants and 86 gaps (1 open, 85 closed).

## Phase 51: prompt caching (constitution v6.2.0)

- [X] T152 MEDIUM [US4] Build what prompt caching needs, which the maintainer asked for, and close what it showed: GAP-87 (medium, INV-RUN-08, a new invariant, with INV-COD-37 and INV-COD-38 restated: a chat's calls and those of a coding Run's second half did not begin like the call before, so no prompt cache could serve them; 005: T057, 016: T114), GAP-88 (medium, INV-INF-18, a new invariant: all owners of a deployment share the cache of a managed model's host, and nothing told them apart there; 007: T020), GAP-89 (medium, INV-CNV-10, a new invariant: the first message after an hour's pause was sent to the model as the whole conversation; 003: T030) and GAP-90 (low, INV-INF-18: the callers of the compatible routes were not shown what a host had stored; 007: T020). Amend the constitution (v6.2.0, MINOR): principle I names the caches that owners share beneath the platform, principle X says that what a Run sends its model grows at its end and that what a cache served and stored is recorded and shown. The new contract [prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md) says why it matters, what a host reuses, which managed models save money by it and which do not, and what is not built. Tests: 15 functions of 41 cases in the new `test_prompt_cache.py` and 3 new ones in `test_coding_model_calls.py`; 52 required mutants in the new `kill_list_prompt_cache.yaml` (M-RUN08-01 to -20, M-CNV10-01 to -06, M-INF18-01 to -20, M-COD38-17 to -22), and the finds of fifteen older ones follow the code. With them the rendered kill list would have passed the 500 KB that the pre-commit check allows a file, so the coding context's mutants stand in its own contract alone, and the registry checks that every mutant is listed in one of the two. No table, column, route or setting changes. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, prompt caching)**: INV-RUN-08, INV-CNV-10 and INV-INF-18 are added and
enforced; GAP-87 to GAP-90 are registered and closed; none but GAP-53 is encoded as an expected failure;
1967 of 1967 mutants are killed (52 of them new). The counts are 189 invariants in 17 contexts, 1833
invariant test cases, 2657 without the mutants (156 of them on MySQL), 4624 collected, 1967 mutants and
90 gaps (1 open, 89 closed).

## Phase 52: a model is asked for its calls in the form that is read (no amendment)

- [X] T153 MEDIUM [US4] Close what five tasks of a public benchmark on Ergo showed: GAP-91 (medium, INV-RUN-09, a new invariant, and PI-13 restated: Ergo's model was told to write its calls as text, which its worker never reads, and a turn of its reasoning alone completed a Run, so a Run could be completed with nothing done; 005: T058). Tests: 6 functions of 19 cases in `test_run_completion.py`, over the real engine, workers and transport of the four managed families, of which 14 cases fail on the code before the change; 23 required mutants (M-RUN09-01 to -19, M-PI13-22 to -25). No table, column, route or setting changes. The counts in `spec.md`, `plan.md`, `data-model.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the documents of 005, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, calls in the form that is read)**: INV-RUN-09 is added and enforced; GAP-91 is
registered and closed; none but GAP-53 is encoded as an expected failure; 1990 of 1990 mutants are killed
(23 of them new). The counts are 190 invariants in 17 contexts, 1852 invariant test cases, 2680 without
the mutants (156 of them on MySQL), 4670 collected, 1990 mutants and 91 gaps (1 open, 90 closed).

## Phase 53: how a model's reply ended (no amendment)

- [X] T154 HIGH [US4] Close what every kind of worker did with every end that a model's reply can have: GAP-92 (medium, INV-COD-39, a new invariant, with INV-COD-11, INV-COD-13, INV-COD-28 and INV-COD-36 to INV-COD-38 restated: a reply that was cut off or broke off could end a coding Run as completed; 016: T116), GAP-93 (medium, INV-RUN-10, a new invariant, and PI-13 restated: a call to the model that failed could end a Run as completed; 005: T059) and GAP-96 (high, INV-COD-12 restated: the results of calls that a worker keeps as text never reached a coding Run's model). GAP-81's record had said of the workers of GAP-93 that their Runs ended at the first fault, which was wrong, and is corrected. Tests: 18 functions of 104 cases in the new `test_coding_reply_ends.py`, over the real engine, workers and clients of eleven kinds and a scripted server, of which 72 cases fail on the code before the change, and 1 in `test_coding_condensation.py`; 91 required mutants (M-COD39-01 to -28, M-COD36-24 to -31, M-RUN10-01 to -24, M-COD12-19 to -25, M-COD13-12 and -13, M-COD28-97 and M-PI13-26 to -46) in the new `kill_list_reply_ends.yaml`, and 41 older ones follow the code. No table, column, route, setting or event type changes; `reply_cut_off` joins the reason codes of a Run (014: T032) [done 2026-12-23]

## Phase 54: an answer of the terminal tells the end of its own command (no amendment)

- [X] T155 HIGH [US4] Close what the calls of the terminal in those Runs showed when they were read one by one: GAP-94 (medium, INV-COD-40, a new invariant: a command that had been silent for 30 seconds held up the terminal of its session, also when it had long ended, and the time that a call had asked for was not given) and GAP-95 (high, INV-COD-40: after such a command an answer could give the exit code of the command before it, so that a test run that had failed was told as one that had passed; 016: T117). Tests: 16 functions of 26 cases in `test_coding_agent.py` for INV-COD-40, over the real guest helper on real terminals, and 1 of 3 cases for INV-COD-06 (a timeout that no clock can measure starts nothing), and 1 on a real gVisor sandbox in Core's own `test_coding_sessions.py`, which fails on the code before the change; 32 required mutants (M-COD40-01 to -30, M-COD06-08 and M-COD06-09) in the new `kill_list_terminal.yaml`. No table, column, route or setting changes, and `CODING_NO_OUTPUT_SECONDS` means what it meant for a call that gives no timeout. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` (whose counts of medium and low gaps had not followed since GAP-77) and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, the answers of the terminal)**: INV-COD-40 is added and enforced; GAP-94 and
GAP-95 are registered and closed; none but GAP-53 is encoded as an expected failure; 2022 of 2022 mutants
are killed (32 of them new). The counts are 191 invariants in 17 contexts, 1881 invariant test cases, 2716
without the mutants (156 of them on MySQL), 4738 collected, 2022 mutants and 93 gaps (1 open, 92 closed).

## Phase 55: a coding session's requests are held against what a download is (no amendment)

- [X] T162 HIGH [US3] Close what the rule of the egress proxy promised and its check did not: GAP-107 (high, INV-COD-16 restated, with INV-COD-30 and INV-COD-31: the proxy asked less of a request than its rule says; 016: T131). A request with a body leaves a coding session only as git's fetch, from a repository that its host offered to that session; a credential of the guest's is refused in a header or in the query; of the other headers only those that a download uses reach a host. Tests: 9 new functions of 75 cases and 13 more rows of an old one in `test_coding_egress.py`, among them the machine's own git in protocol versions 0 and 2, and 1 in `test_coding_egress_cache.py`, all over the real proxy; 42 required mutants (M-COD16-11 to -52) in the new `kill_list_downloads.yaml`, and the finds of eight older ones follow the code. No table, column, route, setting or fixed text changes. The counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, and the rendered contracts, follow [done 2026-12-23]

**Checkpoint (2026-12-23, what a download is)**: INV-COD-16, INV-COD-30 and INV-COD-31 are restated;
GAP-107 is registered and closed; none but GAP-53 is encoded as an expected failure; 2064 of 2064
mutants are killed (42 of them new). The counts are 191 invariants in 17 contexts, 1971 invariant test
cases, 2811 without the mutants (156 of them on MySQL), 4875 collected, 2064 mutants and 94 gaps
(1 open, 93 closed).

## Phase 56: the command-line client's settings are its user's (no amendment)

- [X] T163 HIGH [US3] Close what an independent reading of the released code showed of the command-line client: GAP-108 (high, INV-SDK-01, a new invariant: the settings of the command were not held to its user's; 012: T019, 016: T132). It starts beside the SDK's package now and opens no `.env` file; what importing the SDK does for a library's users is unchanged. Tests: 4 functions of 5 cases in the new `test_coding_cli.py`; 5 required mutants (M-SDK01-01 to -05) in the new `kill_list_second_reading.yaml` [done 2026-12-23]

## Phase 57: what that reading found of the calls to a model (no amendment)

- [X] T164 MEDIUM [US3] [US4] Close what the same reading showed of the calls that a Run or a caller makes to a model:
  - GAP-109 (medium, INV-INF-09 restated: a GPT-OSS reply that ended inside of its reasoning was charged and answered with an error; 016: T133, 007: T021). 2 new test functions of 4 cases; 8 required mutants (M-INF09-08 to -12, M-COD39-29, M-COD36-32 and -33) in `kill_list_second_reading.yaml` [done 2026-12-23]
  - GAP-110 and GAP-111 (medium, INV-COD-13 restated: on Ergo no summary could be made of a long coding task, and one that could not be made was asked for, and paid, at every later step; 016: T134). 4 new test functions of 6 cases; 11 required mutants (M-COD13-14 to -24) in the same file [done 2026-12-23]
  - GAP-112 (medium, INV-INF-09 restated: credit stayed held for calls that the provider had turned away or never received; 016: T135, 007: T022). 2 new test functions of 14 cases; 6 required mutants (M-INF09-13 to -18) in the same file [done 2026-12-23]
  - GAP-113 (medium, INV-COD-28 restated: a Run that its owner cancelled while it explored went on until its explorers had ended, and they called their model for nobody; 016: T136). 2 new test functions of 3 cases; 4 required mutants (M-COD28-98 to -101) in the same file [done 2026-12-23]
  - GAP-114 (medium, INV-INF-09 and INV-INF-11 restated: a completion of the compatible routes was paid for and then answered with a plain 500; 016: T137, 007: T023). 3 new test functions of 9 cases; 13 required mutants (M-INF09-19 to -23, M-INF11-12 to -19) in the same file [done 2026-12-23]
  - GAP-115 (medium, INV-INF-11 restated: Chat Completions refused its own reply when a client sent it back with its reasoning; 016: T138, 007: T024). 1 new test function of 2 cases; 5 required mutants (M-INF11-20 to -24) in the same file [done 2026-12-23]
  - GAP-116 (medium, INV-COD-12 and INV-INF-12 restated: what Core itself does not send a vision model ended as an internal error or a failure of its provider; 016: T139, 007: T025). 4 new test functions of 7 cases and 2 stronger ones; 19 required mutants (M-COD12-26 to -31, M-COD13-25 and -26, M-INF12-05 to -15) in the same file [done 2026-12-23]
  - GAP-117 (high, INV-RUN-09 restated: on Llama models a call that came as data was lost, and the Run was completed after its first reply; found when the whole stack ran one coding task on every kind of model; 005: T061). 1 new test function of 3 cases, and 14 more cases of three others; 6 required mutants (M-RUN09-20 to -24, M-COD11-11) in the same file [done 2026-12-23]
  - GAP-121 (medium, INV-HRN-08 restated: when the client of a coding Run went away, the last steps of the Run were cut short, so that its lease was renewed until the process ended; found in Core's log after the same runs; 016: T147, 014: T033). 1 new test function of 3 cases and a stronger one; 5 required mutants (M-HRN08-35, M-PI20-30, M-COD28-102 to -104) in the same file [done 2026-12-23]

**Checkpoint (2026-12-23, how a reply ends, and an independent reading)**: INV-COD-39, INV-RUN-10 and INV-SDK-01
are added and enforced; GAP-92, GAP-93, GAP-96 and GAP-108 to GAP-117 are registered and closed; none but GAP-53
is encoded as an expected failure; 2235 of 2235 mutants are killed (171 of them new). The counts are 194
invariants in 17 contexts, 2171 invariant test cases, 3041 without the mutants (156 of them on MySQL), 5276
collected, 2235 mutants and 107 gaps (1 open, 106 closed).


## Phase 58: what a long coding task needs of its tools (no amendment)

- [X] T160 MEDIUM [US4] Give the coding agent four things that it lacked in long tasks, without a new tool or right (016: T125 to T130): INV-COD-45 (a long output stays whole in the session, in a file that the answer names), INV-COD-46 (a slow command goes on in the background, and its end is told once, with its own exit code), INV-COD-47 (the model says what a call is for, which nobody has to believe) and INV-COD-48 (the repository's `AGENTS.md` or `CLAUDE.md` is told to the model as data that widens nothing); INV-COD-03, INV-COD-10, INV-COD-12, INV-COD-27 and INV-COD-40 are restated. Tests: 25 functions of 32 cases in the new `test_coding_terminal.py`, over the real guest helper on real terminals, the real sandbox service and the real engine, and 15 of 19 cases in the new `test_coding_guide.py`; 97 required mutants (M-COD45-01 to -20, M-COD46-01 to -40, M-COD47-01 to -09, M-COD48-01 to -28) in the new `kill_list_tools.yaml`, and the finds or tests of 15 older ones follow the code. The SDK's command line client and editor mode show the new fields. GAP-102 (medium, INV-COD-27) is registered and closed with them: the client asked for a yes without showing the command that it would run (012: T020); 1 test function of 4 cases, 2 required mutants (M-COD27-32 and -33). One setting is new and optional (`CODING_GUIDE_CHARS`); no table, column, route or compose file changes [done 2026-12-23]
- [X] T161 LOW Bring the documents in line: the counts in `spec.md`, `plan.md`, `quickstart.md`, `gap-report.md` and `tests/invariants/README.md`, the coding row in `spec.md`, the spec, plan, research, data model, quickstart, tasks and contracts of 016, and the rendered contracts [done 2026-12-23]

**Checkpoint (2026-12-23, the tools of a long task)**: INV-COD-45 to INV-COD-48 are added and enforced; GAP-102
is registered and closed; none but GAP-53 is encoded as an expected failure; 2334 of 2334 mutants are killed (99 of
them new). The counts are 198 invariants in 17 contexts, 2222 invariant test cases, 3122 without the
mutants (156 of them on MySQL), 5456 collected, 2334 mutants and 108 gaps (1 open, 107 closed).

**Checkpoint (2026-12-23, the end of a Run whose client went away)**: GAP-121 is registered and closed; none but
GAP-53 is encoded as an expected failure; 2339 of 2339 mutants are killed (5 of them new). The counts are 198
invariants in 17 contexts, 2225 invariant test cases, 3126 without the mutants (156 of them on MySQL), 5465
collected, 2339 mutants and 109 gaps (1 open, 108 closed).

## Phase 59: a coding Run's work is proven before it ends, and its reads run together (constitution v6.3.0)

- [X] T156 HIGH [US4] Let no coding Run be completed on its model's word: GAP-97 (medium; INV-COD-41, INV-COD-42 and INV-COD-43, new invariants; principle X gains the sentence; 016: T118 to T120). When a Run that may have changed its workspace would end, the platform runs the project's own tests on the work and holds them against the state that the task began with; work that does not pass goes back to the model at most five times, and then the Run ends as failed with `Not verified` and the reason code `unverified`; what a Run leaves without such a check stays open for the next Runs of the thread. Tests: 94 functions of 200 cases in the new `test_coding_check.py`, over the real guest program, the real sandbox service and the real engine; 227 required mutants (M-COD41-01 to -67, M-COD42-01 to -133, M-COD43-01 to -27) in the new `kill_list_check.yaml`; six probes in gVisor. The sandbox image gains Node.js with npm and pytest. One setting is new and optional (`CODING_CHECK_SECONDS`, the sandbox's; the shipped compose files pass it on); no table, column, Run status, public route or service changes [done 2026-12-23]
- [X] T157 MEDIUM [US4] Tell a coding Run how to work, and when many steps have changed nothing: INV-COD-38 restated (016: T121). 8 test functions of 27 cases in `test_coding_model_calls.py`; 8 required mutants (M-COD38-31 to -38) in `kill_list_check.yaml` [done 2026-12-23]
- [X] T158 LOW [US4] Run neighbouring calls of one reply at the same time when Core proves that they only read: GAP-98 (low; INV-COD-44, a new invariant; 016: T122). Tests: 47 functions of 81 cases in the new `test_coding_together.py`; 127 required mutants (M-COD44-01 to -127) in the new `kill_list_together.yaml`; three probes in gVisor. One setting is new and optional (`CODING_CALLS_TOGETHER`, the API's) [done 2026-12-23]
- [X] T159 LOW [US4] Say of an empty file or folder that it is empty, and not that the session is not available: GAP-99 (low; INV-COD-07 restated; 016: T123). Tests: one function in `test_coding_agent.py`, and the first one in `test_coding_together.py` that joins Core's engine with the sandbox's route and service without a double between them; two required mutants (M-COD07-05 and -06). And let the SDK say why a Run failed: GAP-100 (low; INV-COD-41 restated; 016: T124), one required mutant (M-COD41-43) [done 2026-12-23]
- [X] T167 LOW Give the jobs of a change and of the night room for these tests: the fast suite had come close to its limit of 25 minutes and runs in three parts beside each other (`python -m pytest --part K/N`), the nightly kill list, in three since T150, in five. `test_harness.py` checks for both that the parts together are the whole. No production code changes [done 2026-12-23]

- [X] T168 HIGH [US4] Charge a gVisor sandbox for the memory that it really holds: GAP-101 (high; INV-SBX-06 restated; 013: T042). The memory limit was held to what the host shows of the runtime's processes, which is no measure of what the programs hold; the watchdog asks the runtime's own file now. Tests: one function in `test_sandbox.py`, six required mutants (M-SBX06-12 to -17) in `kill_list.yaml`, two probes for every runtime. No setting changes [done 2026-12-23]
- [X] T172 MEDIUM [US4] Give `localhost` an address in a coding session: GAP-125 (medium; INV-COD-02 restated; 016: T151). A session has no resolver, and its environment had no hosts file or an empty one, so no program and no test of a project could reach by that name what it serves itself. Tests: two functions in `test_coding_check.py`, 13 required mutants (M-COD02-05 to -17) in `kill_list_check.yaml`, one probe in the real gVisor. No setting changes [done 2026-12-23]

**Checkpoint (2026-12-23, proven work and reads together)**: INV-COD-41 to INV-COD-44 are added and enforced;
GAP-97 to GAP-101 are registered and closed; none but GAP-53 is encoded as an expected failure; 2620 of 2620 mutants
are killed (281 of them new). The counts are 202 invariants in 17 contexts, 2466 invariant test cases, 3411 without
the mutants (156 of them on MySQL), 6031 collected, 2620 mutants and 113 gaps (1 open, 112 closed). Whether a real
model solves more tasks, or ends sooner, is not measured here.

## Phase 60: what a coding Run asks outside its session, what the log says of it, and sessions that end (no amendment)

- [X] T165 MEDIUM [US4] Send a coding Run's web searches, pages and calls to MCP servers the way of its commands: GAP-119 (medium; INV-COD-49, INV-COD-50 and INV-COD-51, new invariants; 016: T141 to T144, T146). An owner may switch these tools on for an Assistant that declares the coding tool; each call is now shown with all that it asks, asked about in approve mode (a server's tool in plan mode too) and recorded by its operation; what comes back reaches the model marked as others' words; a page opens only at an address that the owner, a search or a page that was read named. INV-COD-10 and INV-COD-27 are restated. Tests: 21 functions of 44 cases in the new `test_coding_outside.py`, over the platform's real web tools, page reader and MCP client, and 4 of 7 cases in the SDK's own; 74 required mutants (M-COD49-01 to -21, M-COD50-01 to -26, M-COD51-01 to -17, M-COD10-05 to -10, M-COD27-34 to -37) in the new `kill_list_outside.yaml`, and the finds of 9 older ones follow the code. The SDK's events, command line client and editor mode show the new fields. No setting, table, column, route or compose file changes [done 2026-12-23]
- [X] T166 MEDIUM [US4] Keep what a Run searched the web for, which pages it opened and the key in the address of an MCP server out of Core's log, and end a Run's sessions with MCP servers when the Run ends, both for every Run: GAP-118 (medium; INV-TOL-06, a new invariant; 009: T020; 016: T145) and GAP-120 (medium; INV-TOL-07, a new invariant; 009: T021), the second found when the whole platform had run and its open connections were counted. 8 test functions of 19 cases in `test_coding_outside.py`; 26 required mutants (M-TOL06-01 to -16, M-TOL07-01 to -10) [done 2026-12-23]

**Checkpoint (2026-12-23, what a Run asks outside its session)**: INV-COD-49 to INV-COD-51, INV-TOL-06 and
INV-TOL-07 are added and enforced; GAP-118 to GAP-120 are registered and closed; none but GAP-53 is encoded as
an expected failure; 2720 of 2720 mutants are killed (100 of them new). The counts are 207 invariants in 17
contexts, 2529 invariant test cases, 3498 without the mutants (156 of them on MySQL), 6218 collected, 2720
mutants and 116 gaps (1 open, 115 closed).

## Phase 61: what Core's log holds of a Run (no amendment)

- [X] T169 MEDIUM [US4] Keep what is said in a Run out of Core's log, on every worker: GAP-122 (medium; INV-RUN-11, a new invariant; 005: T062), found when the log was read after the whole platform had run one task on every kind of model. 5 test functions of 27 cases in `test_coding_reply_ends.py` and `test_tooling.py`, and Core's own test of the workers' log calls reads every worker; 20 required mutants (M-RUN11-01 to M-RUN11-20) [done 2026-12-23]

**Checkpoint (2026-12-23, what the log holds of a Run)**: INV-RUN-11 is added and enforced; GAP-122 is registered
and closed; none but GAP-53 is encoded as an expected failure; 2734 of 2734 mutants are killed (14 of them new).
The counts are 208 invariants in 17 contexts, 2549 invariant test cases, 3522 without the mutants (156 of them on
MySQL), 6256 collected, 2734 mutants and 117 gaps (1 open, 116 closed).

## Phase 62: who pays for asking a model again (no amendment)

- [X] T170 MEDIUM [US4] Let nobody pay for more than one further reply of a coding Run in a row: INV-COD-11, INV-COD-36, INV-COD-39 and PI-13 restated by the maintainer's decision, no gap (016: T149; 005: T063); INV-HRN-05 names `reply_broken` and `unverified` among its reason codes (014: T034). 5 test functions of 57 cases in `test_coding_reply_ends.py` and `test_coding_model_calls.py`; 13 required mutants (M-COD36-35 to -44, M-COD11-12 to -14), and 13 older ones follow the engine's new lines [done 2026-12-23]

**Checkpoint (2026-12-23, one more reply in a row)**: four invariants are restated and none is added; no gap is
registered; none but GAP-53 is encoded as an expected failure; 2747 of 2747 mutants are killed (13 of them new).
The counts are 208 invariants in 17 contexts, 2606 invariant test cases, 3581 without the mutants (156 of them on
MySQL), 6328 collected, 2747 mutants and 117 gaps (1 open, 116 closed).

## Phase 63: a call that nobody can read (no amendment)

- [X] T171 MEDIUM [US4] Ask again for a tool call that could not be read, instead of ending a coding Run as completed: GAP-123 (medium; INV-COD-39 restated; 016: T150). 6 test functions of 45 cases in `test_coding_reply_ends.py`, one of four cases in `test_coding_model_calls.py`, and three more endings of a reply in the tests of every worker; 31 required mutants (M-COD39-32 to -62), and 5 older ones follow the engine's new lines [done 2026-12-23]

**Checkpoint (2026-12-23, a call that nobody can read)**: INV-COD-39 is restated; GAP-123 is registered and closed;
none but GAP-53 is encoded as an expected failure; 3011 of 3011 mutants are killed (27 of them new). The counts are
208 invariants in 17 contexts, 2808 invariant test cases, 3796 without the mutants (156 of them on MySQL), 6739
collected, 2943 mutants and 120 gaps (1 open, 119 closed).

## Phase 64: what an independent reading of the whole change found (no amendment)

- [X] T173 MEDIUM [US4] Ask a managed model again when it writes its call into its words: GAP-123 completed (INV-COD-39 restated; 016: T156). 3 test functions of 25 cases in `test_coding_reply_ends.py`; 3 required mutants (M-COD39-63 to -65), in a list of their own, `kill_list_second_check.yaml` [done 2026-12-23]
- [X] T174 MEDIUM [US4] Hold the egress proxy's rules against the form of a request that its host is sent: GAP-107 completed (INV-COD-16 restated; 016: T160). One test function of 7 cases and 4 cases more of another in `test_coding_egress.py`; 4 required mutants (M-COD16-53 to -56) [done 2026-12-23]
- [X] T175 HIGH [US4] Let the results of one reply be more than a coding Run's model can be sent at once: GAP-124 (high; INV-COD-12, INV-COD-13 and INV-COD-49 restated; 016: T154). A call is sent at most half of its budget of any one exchange, the longest results shorter and the same in every call, and what an earlier Run left never ends the next one. 10 test functions of 14 cases in the new `test_coding_context_room.py`, all of which fail on the state before; 22 required mutants (M-COD12-32 to -49, M-COD13-27, M-COD13-28, M-COD49-22, M-COD49-23) in the new `kill_list_context.yaml`, and 3 older ones follow the new lines [done 2026-12-23]
- [X] T176 MEDIUM [US4] Show an owner all of the call that they are asked about, or do not ask: GAP-127 (medium; INV-COD-27 restated, INV-COD-50 follows; 016: T157; 012: T022). Core cuts no text of a call that waits and refuses one that is too long to be shown; the command-line client shows every line, says how many there are, writes out what nobody would see and puts the call beside its question; the editor mode does the same, and both say why a call was refused. Tests: 6 functions of 15 cases in `test_coding_agent.py`, `test_coding_outside.py`, `test_coding_terminal.py` and `test_coding_check.py`, on the real engine and the real client, and 11 in the SDK's own; 19 required mutants (M-COD27-38 to -54, -74, M-COD50-27), and 5 older ones follow the code. No setting, column, route, event field or compose file changes [done 2026-12-23]
- [X] T177 MEDIUM [US4] Run an approved command only in the shell for which it was written: GAP-128 (medium; INV-COD-27 restated; 016: T158). Core names the last command that ran before to the sandbox, whose session refuses the command when that one did not run in it, and refuses those behind it in the same reply without a question; the model is told that the shell is new and asks again. Tests: 4 functions of 25 cases in `test_coding_agent.py` and `test_coding_together.py`, one of them on Core's engine with the sandbox's own route, service and shell; 19 required mutants (M-COD27-55 to -73). No setting, column, public route, event field or compose file changes; the sandbox's internal call has one optional field more, which an older sandbox ignores [done 2026-12-24]
- [X] T178 MEDIUM [US4] Quote every model's server in the log by one function, briefly and without the key: GAP-122 completed (INV-RUN-11 restated; 005: T064). One test function of 12 cases in `test_coding_reply_ends.py`; 7 required mutants (M-RUN11-21 to -27) [done 2026-12-23]
- [X] T179 MEDIUM [US4] Let a coding Run's explorers have as many steps as their Run and no more: INV-COD-28 restated, no gap, for no released version holds a coding Run to its Assistant's `max_turns` (016: T161). One test function of 4 cases in `test_coding_agent.py`; 2 required mutants (M-COD28-105, -106) [done 2026-12-23]
- [X] T180 HIGH [US4] Hold coding sessions to their memory limit every half second, and imports, clones and exports at all: GAP-131 (high; INV-SBX-06 and INV-COD-03 restated; 013: T043; 016: T162). 3 test functions of 4 cases in `test_sandbox.py` and `test_coding_agent.py`; 7 required mutants (M-SBX06-18 to -22, M-COD03-07, -08), and 3 older ones follow the watchdog's new lines [done 2026-12-23]
- [X] T181 HIGH [US4] Let a stop of Core in order leave no Run behind: GAP-132 (high; INV-RUN-12, a new invariant; 005: T065). 3 test functions of 5 cases in `test_coding_agent.py`; 5 required mutants (M-RUN12-01 to -05) [done 2026-12-23]
- [X] T184 MEDIUM [US4] Pay for a summary of a coding Run's thread when its work has grown: GAP-126 (medium; INV-COD-12, INV-COD-13 and INV-COD-36 restated; 016: T155). The next summary waits until as much has come as the last one made room for, old outputs are masked before that, and a summary that was paid for and is of no use counts as a reply of no use. 14 test functions of 33 cases more in `test_coding_context_room.py`, all of which fail on the state before; 35 required mutants (M-COD12-50 to -55, M-COD13-29 to -50, M-COD36-45 to -51) in `kill_list_context.yaml`, and 3 older ones follow the new lines [done 2026-12-24]
- [X] T185 MEDIUM [US4] Let a coding Run that has no try left say what its last call met, and an agent Run whose last turn is empty say that: INV-COD-36, INV-COD-38, INV-COD-39, INV-HRN-05 and PI-13 restated, no gap (016: T164; 014: T035). 4 new test functions of 48 cases and 12 cases more of two others in `test_coding_model_calls.py`, `test_coding_reply_ends.py` and `test_agent_harness.py`; 9 required mutants (M-COD36-60 to -67, M-PI13-47) [done 2026-12-23]
- [X] T186 MEDIUM [US4] Know the end of a reply by every word that servers have for it: INV-COD-36 and INV-COD-39 restated, no gap, for the released versions ended a coding Run with every reply that was cut off (GAP-92, GAP-117; 016: T165). 2 test functions of 7 cases in `test_coding_reply_ends.py`, 2 cases more in `test_coding_model_calls.py`; 9 required mutants (M-COD36-68 to -75, M-COD39-66), and 5 older ones follow the code [done 2026-12-24]
- [X] T187 MEDIUM [US4] Give the hold of a call back when its provider failed before a reply: GAP-133 (medium; INV-INF-09 restated; 007: T026; 016: T166). A server error before any reply releases the hold once the attempt is recorded; the operator bears such a call if it is charged for. 5 required mutants [done 2026-12-23]
- [X] T188 MEDIUM [US4] Use a whole reply whose settlement the billing service did not take: GAP-134 (medium; INV-INF-09, INV-INF-14, INV-INF-15, INV-INF-16 and INV-COD-36 restated; 007: T027; 016: T166). The reply goes out, its hold stays, and it is settled from the attempt's record [done 2026-12-23]
- [X] T189 MEDIUM [US4] Show the client of a coding Run the reply that ends it: INV-COD-41 restated, no gap, for the check before the end that had left the words of a managed model's last reply out of the stream is in no release (016: T166) [done 2026-12-23]
- [X] T190 MEDIUM [US4] Leave installed packages and caches out of a download of the changes: GAP-135 (medium; INV-COD-03 restated; 016: T167). 2 test functions; 5 required mutants (M-COD03-09 to -13) [done 2026-12-24]
- [X] T191 MEDIUM [US4] Keep only hosts that serve what was published to them on the default list: GAP-136 (medium; INV-COD-15 restated; 016: T169). 1 test function [done 2026-12-24]
- [X] T192 MEDIUM [US4] Refuse the coding tool together with deep research: GAP-137 (medium; INV-COD-01 restated; 016: T171). 1 test function [done 2026-12-24]
- [X] T196 MEDIUM [US4] Run an approved command in no shell that took its shell's place unsaid: GAP-140 (medium; INV-COD-27 restated; 016: T183). 7 test functions of 10 cases in `test_coding_terminal.py` and `test_coding_agent.py`, and 6 cases more of another; 10 required mutants (M-COD27-80 to -89), and one older one follows the engine [done 2026-12-24]
- [X] T197 LOW [US4] Let the platform's check set one command more aside than the background holds, and never a second: INV-COD-46 restated, no gap, for background commands are in no release (016: T184). 1 test function in `test_coding_terminal.py`; 3 required mutants (M-COD46-60 to -62), and one older one follows the check [done 2026-12-24]
- [X] T198 MEDIUM [US4] Join dev's change by which a Run holds instructions only when its request gave them: Ergo keeps the one clock of its Run (INV-RUN-08), blank instructions count as none, the older Llama, ServiceNow and Ollama workers take the Run's instructions like the others, and a Run may open the addresses named in the instructions its model is told (INV-COD-51). 1 test function in `test_coding_outside.py` and 3 in Core's own suite; 1 required mutant (M-COD51-18), and M-COD51-08 follows the change [done 2026-12-24]
- [X] T199 LOW [US4] Ask again for two kinds of Llama call that were taken for final answers: one that ends with the token with which Llama ends its calls, and a function call that ends with its closing tag (INV-COD-39). 2 cases of 1 test in `test_coding_reply_ends.py`; 2 required mutants (M-COD39-77, -78) [done 2026-12-24]
- [X] T200 HIGH [US4] Let honest builds, search paths and renamed tests through the check before "done", and pass no work that no test ran on (INV-COD-41, INV-COD-42 restated; 016: T200 to T204). 11 test functions in `test_coding_check.py`, two of them in place of older ones; 15 required mutants (M-COD41-151, -152, M-COD42-269 to -281) in place of two, and 7 older ones follow the check [done 2026-12-24]
- [X] T201 HIGH [US4] Hold the steps that only build again, let a test go only where a second look saw it pass, pass no work whose tests stopped at a failure, and let jest, vitest, mocha and ava say which tests are left (INV-COD-41, INV-COD-42 restated; 016: T205 to T208). 7 new test functions in `test_coding_check.py`, 3 older ones replaced; 11 required mutants (M-COD42-282 to -291, M-COD43-43), 4 removed (M-COD42-273 to -276), and 6 older ones follow the check [done 2026-12-24]
- [X] T202 HIGH [US4] Refuse no honest work for what the earlier tests did not run: look behind a stop with the tests as they were, let a module that cannot be loaded stop no other, and call a check one in part where the tests as they were before the work stopped (INV-COD-41, INV-COD-42; 016: T209 and T210). 4 new test functions in `test_coding_check.py`; 5 required mutants (M-COD41-153, M-COD42-292 to -295) [done 2026-12-24]
- [X] T203 MEDIUM [US4] Count only the tests that ran where Python's own runner stands in for pytest, and give the model a check's result as the platform's word: name the test files that did not run, pass no check where none of the project's ran, let only a test that ran on the work show a change, and send the model no call of the platform's as its own (GAP-141, GAP-142; INV-COD-41, INV-COD-42; 016: T211 and T212). 8 new test functions in `test_coding_check.py`; 26 required mutants (M-COD41-154 to -157, M-COD42-296 to -317) [done 2026-12-25]

**Checkpoint (2026-12-23, what an independent reading of the whole change found)**: INV-RUN-12 and INV-CNV-11
are added and enforced; INV-COD-01, INV-COD-03, INV-COD-12, INV-COD-13, INV-COD-15, INV-COD-16, INV-COD-27, INV-COD-28,
INV-COD-36, INV-COD-37, INV-COD-38, INV-COD-39, INV-COD-41, INV-COD-42, INV-COD-44, INV-COD-46, INV-COD-49,
INV-COD-50, INV-HRN-05, INV-INF-09, INV-INF-14, INV-INF-15, INV-INF-16, INV-RUN-08, INV-RUN-11, INV-SBX-06,
PI-13 and PI-21 are restated; GAP-124, GAP-126, GAP-131, GAP-132, GAP-127, GAP-128, GAP-133, GAP-134, GAP-135,
GAP-136, GAP-137 and GAP-140 to GAP-142 are registered and closed; none but GAP-53 is encoded as an expected failure; 3367 of 3367
mutants are killed (425 of them new). The counts are 210 invariants in 17 contexts, 3384 invariant test cases, 4404
without the mutants (156 of them on MySQL), 7771 collected, 3367 mutants and 134 gaps (1 open, 133 closed).

## Phase 65: workload identity and metadata isolation (the operator's P0 story, no amendment)

- [X] T204 HIGH [US4] Give each workload of a cloud deployment its own short-lived credentials from a host broker, close the metadata service to every container, keep erasure complete through a purge service, and refuse a release that breaks these rules (019: T001 to T012; context `workload`, INV-WLD-01 to INV-WLD-07, spec [019](../019-workload-identity/spec.md)); the cutover is the operator's (019: T013 to T016)

## Phase 66: Convergence (2026-12-26)

Found against `dev` at e0e16e4 by the reverse engineering of that day. The gap ids and invariant
ids marked "proposed" are not registered yet.

- [X] T205 CRITICAL [US1] Publish no data store that asks for no credential. The shipped stacks publish Redis on every interface with no password, so whoever reaches the host reads and writes every tenant's cached thread messages and the training queue, whose messages name the user that a job acts for; the development stack and Core's generator publish Qdrant (every tenant's vectors, no key) the same way; MySQL is published on every interface and falls back to the password `default` when `.env` sets none (`packages/platform/docker-compose.yml:47-59`, `:82-88` and its packaged copy; `apps/core/docker-compose.dev.example.yml:15-16`, `:30-31`, `:45-46`; `apps/core/src/api/entities_api/cli/generate_docker_compose.py:28-29`, `:42-44`, `:58-59`). Done when: no shipped compose file or generator publishes Redis, Qdrant or MySQL beyond the loopback interface; Redis requires a password that the generator makes and Core presents; a published Qdrant requires a key; no fallback password is left; a check of the suite finds every shipped compose file and generator by itself and fails on a planted publication; and the release notes give a deployment with its own compose file the change, read-only checks, the rollback and the credentials to rotate (FR-021, proposed INV-ARC-05, proposed GAP-214). Verified: every shipped compose file parsed and the packaged one rendered with `docker compose config` (published ports carry no host address; no Redis password anywhere). That the official Redis image runs with protected mode off is its documented behaviour, not run here. [done 2026-12-26: every shipped compose file and the generator publish MySQL, Redis, Qdrant and Samba on 127.0.0.1 only, give each a credential of the deployment with no fallback, and hand it to each client; both setup tools generate the Redis password and the Qdrant key, `pdavid` adds them to an existing runtime without locking it out (`projectdavid_platform/runtime_exposure.py`; Qdrant's key waits there until the runtime's images are the release's own); INV-ARC-05 and `test_platform_exposure.py` find the files by themselves; migration notes in [plan.md](plan.md). Not run: a stack on a Docker engine]
- [X] T206 CRITICAL [US4] Publish no compute interface that asks for no credential. With the `vllm` or `training` profile the Ray dashboard (8265) and client server (10001) are published on every interface: both run whatever code they are sent, inside a container that holds the database URL and the Hugging Face token; Ray Serve (8002) answers anyone with the loaded model, a tenant's fine-tune included, because it uses the only loaded adapter for any unknown model name; the overlays publish vLLM (8001) and Ollama (11434) the same way (`packages/platform/docker-compose.yml:665-668`, `docker-compose.gpu.yml:38`, `:61`, `docker-compose.ollama.yml:34`, `docker-compose.vllm.yml:43`, `docker-compose.training.yml:104-106`; `apps/core/docker-compose.ollama.yml:34`; `generate_docker_compose.py:161-162`, `:283-286`; `apps/core/src/api/training/inference_worker.py:585-593`). Done when: none is published beyond the loopback interface by default; a cluster of several hosts joins over an interface that the operator names, with Ray's own authentication or a private overlay; Ray Serve serves an adapter only under its own id; the check of T205 covers these ports; and the migration notes say what to rotate (FR-021, proposed INV-ARC-05, proposed GAP-214). Verified: by reading and `docker compose config`; no Ray cluster was run. [done 2026-12-26: every shipped compose file and overlay, the generator and the dev example publish Ray, Ray Serve, vLLM, Ollama, Jaeger and the OTLP collector on 127.0.0.1 only; 10001 alone takes the operator's `RAY_BIND_ADDRESS`; the shipped proxy serves only the API and the training API; `platform-api`'s Ollama container and `pdavid worker --join` publish on this host (`--bind-address`); the model server serves an adapter only under its id or the deployment's (INV-TRN-03); `pdavid` closes an existing runtime through its overlay (`runtime_exposure.py`: ports, proxy configuration, running profile services); migration notes in [plan.md](plan.md). Ray 2.40 has no authentication of its own: a cluster of several hosts joins over a private overlay (Tailscale). Not run: a Ray cluster or a stack on a Docker engine]
- [X] T207 HIGH [US1] The inference image holds a fixed SSH public key for `root`, permits root login and starts `sshd` in every container: whoever holds the private key and reaches port 22 (the stack's network, the operator's tailnet when `TAILSCALE_AUTH_KEY` is set, or a host that publishes it) is root beside the database URL (`apps/core/docker/inference/Dockerfile:25-32`, `entrypoint.sh`). The cluster moved to Tailscale, and the compose file says the SSH tunnel was removed. Done when: the image installs no SSH server and no key (or only a key that the operator mounts, off by default), the published images are rebuilt, the release notes tell operators to replace running containers and to rotate what they held, and a check fails on an `authorized_keys` line or `PermitRootLogin yes` in any shipped image file (FR-022, proposed INV-ARC-06, proposed GAP-215). Verified: by reading the image file and its entrypoint. [repository done 2026-12-26: the image installs and starts no SSH server, holds no key and exposes no port 22 (no operator-mounted option either); INV-ARC-06 and `test_platform_images.py` check every image file; GAP-215; migration notes in [plan.md](plan.md). Published 2026-12-28 with the inference image of Core 1.93.0 and `projectdavid-platform` 1.60.0; release notes are made of commit subjects and did not carry the instructions, so the platform package's `docs/UPDATING.md`, which `pdavid` names when images change, carries them since 2026-12-30 (T220)]
- [X] T208 MEDIUM [US4] Give the training and inference containers no more than they use: the training worker mounts the Docker socket, which is root on the host, and the whole `.env`, and no line of it calls Docker; the inference worker adds `NET_ADMIN`, `SYS_MODULE` and `/dev/net/tun` although its Tailscale runs in userspace mode (`packages/platform/docker-compose.yml:631-635`, `:698-699`, `:716`, `:739-740`; `docker-compose.training.yml:107-109`). Done when: the socket, the capabilities and the device are gone, each service receives only the settings it reads, and the compose check of T205 covers them (FR-023). Verified: by reading (the `docker` package is installed and imported nowhere). [done 2026-12-26: the socket, the capabilities and the device are gone from every compose file and the generator; the training and inference services name the settings they read; the training overlay runs the same images as the base file; INV-ARC-07 in `test_platform_exposure.py`, M-ARC07-01 to -05; migration notes in [plan.md](plan.md)]
- [X] T209 LOW [US4] The inference image is not reproducible: its base image has no digest, it installs Tailscale by piping a script from the network into a shell, and it installs the shared packages unpinned (`apps/core/docker/inference/Dockerfile:7`, `:20`, `:38-39`). Done when: the base is pinned by digest, Tailscale is installed from a signed repository at a stated version, and the packages are pinned as the other images pin them (FR-024). Verified: by reading. [done 2026-12-26: the base and Tailscale by digest (Tailscale's static binaries from its official image at v1.106.6, in place of a signed apt repository, which this work could not reach to check), exact versions for every package the Dockerfile installs (huggingface_hub is the base's), INV-ARC-08 with M-ARC08-01 to -05. The image was not built: no Docker engine here]

## Phase 67: superseded images after a deployment (2026-12-29, no amendment)

- [X] T210 MEDIUM [US4] Keep releases from filling the production host's disk (compute and disk hardening): after a deployment that replaced an image and passed its checks, the deploy script removes the images of earlier releases from the four repositories that it deploys, keeping what runs, what ran before (the rollback), and whatever a container holds or the configuration names; it uses no force, touches no volume and no other repository, and never fails a deployment. A refusal for lack of space says how much is free and what Docker holds. 4 new test functions in `tools/tests/test_core_deployment.py` and 2 older ones extended; tried on a real Docker daemon with the containerd image store [done 2026-12-29: `tools/deploy/core-production.py`; the host runs the new script only once it is installed there, by hand]

## Phase 68: the web stack of the Core images (2026-12-29, no amendment)

- [X] T211 MEDIUM [US4] Upgrade the libraries of the Core images to current releases (FastAPI and Starlette, PyJWT, cryptography, and the smaller ones) and keep what Core did before: FastAPI 0.118 and later end a dependency's `yield` after the answer is sent, so a stream would hold its database session for as long as it lasts; 0.132 refuses a JSON body without a Content-Type; and Starlette 1.0 removed the application's event handlers. Every `Depends(get_db)` says `scope="function"`, the three applications read such a body as before, and the handlers are registered on the router. FR-026, INV-ARC-09: 2 test functions in `test_request_handling.py`; 2 required mutants (M-ARC09-01, -02) [done 2026-12-29]


## Phase 69: browser security headers on the Core API (2026-12-29, no amendment)

- [X] T212 MEDIUM [US4] Give every answer of the Core API the same browser security headers as the rest of the platform (`nosniff`, `Referrer-Policy: same-origin`) and let the operator of a Core that HTTPS fronts ask browsers for HTTPS only with `HSTS_MAX_AGE`: a pure ASGI middleware around the other middlewares, and the same 500 answer for an unhandled failure, which Starlette sends outside all of them. HSTS was unset by default (since T225 it is five minutes); the env examples say how to stage it. FR-027, INV-ARC-10: 3 test functions in `test_security_headers.py`; 7 required mutants (M-ARC10-01 to -07) [done 2026-12-29]
- [X] T213 LOW [US4] Have the Core deployment (`tools/deploy/core-production.py`) check the security headers of the running API, HTTPS only among them, before it calls a release done: the headers had been proved by the test suite alone. Once the new containers are healthy, `require_security_headers` reads them in an answer of the host's port 80, so that a proxy which drops one counts too, and compares HTTPS only with the `HSTS_MAX_AGE` that the deployment hands to the API (300 where it names none; nothing is asked where the operator turned it off); where one is missing or says otherwise, the deployment fails and takes the release back as after any other failed check. 2 test functions in `tools/tests/test_core_deployment.py` and one extended; 8 faults put into the script by hand were all found; tried against a running stack [done 2026-12-30; the host runs the new script only once it is installed there, by hand]

## Phase 70: the specs held against the code (2026-12-30, constitution v8.3.0)

Found by comparing each change that reached `dev` since 2026-12-26 with the artifacts of its context, at
`dev` 4607329. What the comparison found in the code was repaired in the same change, each with a gap, a
test and mutants; the counts are in [plan.md](plan.md).

- [X] T214 MEDIUM [US1] [US2] Keep access that an owner takes away on record until the proxy that holds it confirms that it is gone, a replaced git link and the erasure of the account included, and delete the record afterwards: GAP-246, GAP-247 (INV-COD-59, INV-COD-23 and INV-COD-29 restated; 016: T253, T254; 002: T042). 7 test functions in `test_coding_revocations.py`; 20 required mutants (M-COD59-01 to -20) [done 2026-12-30]
- [X] T215 MEDIUM [US3] Write down that an operator can replace the key that encrypts stored credentials and the key that fingerprints provider keys without losing what is stored, which was built on 2026-12-29 outside Spec Kit: INV-INF-31, no gap (007: T044). 3 test functions in `test_credentials.py`; 8 required mutants (M-INF31-01 to -08) [done 2026-12-30]
- [X] T216 MEDIUM [US4] Remove what a computer shell left on the host when its server ended first (GAP-252, INV-SBX-07 restated; 013: T058, T059), and keep the names of a Run's files out of the sandbox service's log (GAP-251, low, INV-RUN-11 restated; 005: T098). 2 test functions in `test_sandbox.py` and one extended; 6 required mutants (M-SBX07-12 to -16, M-RUN11-28) [done 2026-12-30]
- [X] T217 MEDIUM [US4] Let the API image name the migration that it expects without a setting, a database or a network (FR-028; GAP-249, INV-ARC-11): a release asks the new image for it before anything changes, and two migrations opened the database by importing the service whose table they make. The repair came with public pull request 171; its rule, test and mutants are this change's. 1 test function in `test_process_start.py`; 3 required mutants (M-ARC11-01 to -03) [done 2026-12-30]
- [X] T218 LOW [US4] Set the API's log up once and let the operator's `LOG_LEVEL` decide it (FR-029; GAP-248, INV-ARC-12): the first module that configured logging won, so the lines had no time, level or name and `LOG_LEVEL` did nothing. A level under INFO counts as INFO, because Core's DEBUG lines may quote a Run (INV-RUN-11). 2 test functions in `test_process_start.py`; 4 required mutants (M-ARC12-01 to -04) [done 2026-12-30]
- [X] T219 LOW [US4] Let Core's package ask for the web framework that its images install (FR-026; GAP-250, INV-ARC-09 restated): `apps/core/pyproject.toml` still named the version before the upgrade of T211, so whoever installed the package to work on it ran another framework than production. 1 test function in `test_request_handling.py`; 1 required mutant (M-ARC09-03) [done 2026-12-30]
- [X] T220 MEDIUM Bring the artifacts themselves up to date: the plans, data models, contracts, checklists and task lists of the contexts that changed since 2026-12-26, this overview (its context table had stopped at the numbers of 2026-12-23 and left workload identity out), the constitution (v8.3.0), and the plan, data model, contract, quickstart and checklists that durable object storage ([018](../018-durable-object-storage/spec.md)), workload identity ([019](../019-workload-identity/spec.md)) and memory ([020](../020-agent-memory/spec.md)) lacked. The platform package's `docs/UPDATING.md` tells an operator what the API's log and the inference images since Core 1.93.0 ask of them, and the nightly kill list runs in six parts instead of five, because a part had come within minutes of its limit [done 2026-12-30]
- [ ] T221 LOW [US4] Build every other image from stated inputs as well, per FR-024: the API, ingestion worker, router, sandbox and training images name their bases by tag (`python:3.11-slim`, `python:3.12-slim`, `node:24-slim`, `rust:1.88-slim-bookworm`, `debian:bookworm-slim`), and some of their packages float; name each base by digest, pin what is installed, extend INV-ARC-08's check to every image file, and have the dependency updates renew the digests, since a pinned base gets no security fix by itself. (`apps/core/docker/db/Dockerfile`, which named `mysql:latest` and which nothing built, was removed on 2026-12-30: T230. This repository's own packages are exact in every image since 2026-12-31: T244)
- [X] T222 MEDIUM [US4] Refuse a value that its column cannot hold by the field's name, per FR-032 (GAP-253, INV-ARC-13): MySQL refused the row, and the caller of a route that writes an Assistant, a Run, a message, an Action or an upload got a bare 500. One check, `services/storable_values.py::refuse_unstorable`, reads the limits from the models and is asked at each of these writes. 5 test functions in `test_storable_values.py` and 2 on MySQL in `test_mysql_storable_values.py`; 23 required mutants (M-ARC13-01 to -23) [done 2026-12-30]
- [X] T223 MEDIUM [US3] Keep a client from clearing the engine's keys of a Run with a null (GAP-254, INV-AUT-03 restated; 015: T054). 1 test function in `test_execution_authority.py`; 2 required mutants (M-AUT03-13, M-AUT03-14) [done 2026-12-30]

**Checkpoint (2026-12-30, the specs held against the code)**: INV-COD-59, INV-INF-31, INV-ARC-11, INV-ARC-12 and
INV-ARC-13 are added and enforced; INV-COD-23, INV-COD-29, INV-SBX-07, INV-RUN-11, INV-ARC-09 and INV-AUT-03 are
restated; GAP-246 to GAP-254 are registered and closed; T221 is open; GAP-53 and GAP-223 are encoded as expected failures and GAP-97 is accepted by
the maintainer. The counts are 324 invariants in 19 contexts, 3963 invariant test cases, 5337 without the mutants
(227 of them on MySQL), 9200 collected, 3863 mutants (47 of them on MySQL) and 225 gaps (3 open, 222 closed).

## Phase 71: two protections on by default, and the overview checked by a program (2026-12-30, constitution v8.3.0)

The maintainer asked that the two settings which Core 1.97.0 left off be on, and the constitution's list of rules
turned out to have holes.

- [X] T224 MEDIUM [US4] Cap the sandbox service's memory and CPUs without a word from the operator, and let a run go before the service where memory runs out (GAP-255, INV-SBX-20 restated; 013: T060, T061). The compose files and the generator name 8 GB and 2 CPUs; `pdavid` gives half of the machine's memory and three quarters of its CPUs where `.env` sets none, because no fixed number fits a laptop and a server. Trying the cap on the sandbox's own image showed that the kernel could end the service, and with it every run, and that supervisord gave it up after a few quick ends. 4 test functions in `test_sandbox.py` and one against the real runtime (`sandbox_isolation/test_limits.py`); 9 required mutants (M-SBX20-05 to -13), two re-anchored (M-SBX20-03, M-SBX06-06) [done 2026-12-30]
- [X] T225 MEDIUM [US4] Ask browsers for HTTPS without a word from the operator (FR-027, INV-ARC-10 restated): `HSTS_MAX_AGE` is five minutes where nothing sets it, so a host whose certificate lapses is locked out for no longer than that; an empty value sends no header and `0` makes browsers forget it. A browser takes the header over HTTPS only, so a stack that is reached by plain HTTP is as before. The env examples and the platform's `docs/UPDATING.md` say how an operator raises it in stages. 3 test functions in `test_security_headers.py` extended; 2 required mutants (M-ARC10-08, -09), one re-anchored (M-ARC10-01) [done 2026-12-30]
- [X] T226 LOW Let the suite hold the overview against the catalogue: `test_registry.py` fails when the constitution names a rule that does not exist or leaves one out, and when this spec's context table or the data model's context map differs from the catalogue in a context's rules or aggregates. It found 72 rules that no principle named, which the constitution names now, and an aggregate that the map had left out (BaseModel). 2 test functions [done 2026-12-30]

**Checkpoint (2026-12-30, two protections on by default)**: INV-SBX-20 and INV-ARC-10 are restated; GAP-255 is
registered and closed; T213 stays open (the deployment's own look at the headers). The counts are
324 invariants in 19 contexts, 3968 invariant test cases, 5347 without the mutants (227 of them on MySQL), 9221
collected, 3874 mutants (47 of them on MySQL) and 226 gaps (3 open, 223 closed).

## Phase 72: an owner's own AWS account behind AWS's MCP server (2026-12-30, constitution v8.4.0)

- [X] T227 MEDIUM [US1] [US4] Let an owner open their own AWS account, to read, to the MCP server that AWS runs, with a role that AWS gives the platform for that owner alone (009: User Story 7, T037 to T039; 019: T021; principle V). No gap: nothing that existed fell short of a rule. 8 test functions of 15 cases in `test_aws_account.py`, three extended (`test_workload_identity.py`, `test_outbound_gateway.py`, whose closed list of outbound clients knows AWS's client library now, and `test_tooling.py`); 29 required mutants, one re-anchored (M-GWY04-17). One whole call with a real AWS account is open (009: T040) [done 2026-12-30]

**Checkpoint (2026-12-30, an owner's own AWS account)**: INV-TOL-18 and INV-TOL-19 are added and enforced; INV-TOL-16
and INV-WLD-02 are restated; the counts are 326 invariants in 19 contexts, 3983 invariant test cases, 5372 without the
mutants (227 of them on MySQL), 9275 collected, 3903 mutants (47 of them on MySQL) and 226 gaps (3 open, 223 closed).

## Phase 73: what the protocol asks of a call (2026-12-30, constitution v8.4.0)

- [X] T228 MEDIUM [US1] [US4] Call the tools of a server that speaks MCP 2026-07-28 or later as that version asks: such a server refuses a call that does not repeat in headers the arguments which the tool's schema marks, and the MCP SDK knows the marks only from a listing on the same connection, which a Run never made (009: FR-023, T041; GAP-256, INV-TOL-20; principle VII). Found by a trial with GitHub's own server, built from its source. 3 test functions in `test_tooling.py`; 6 required mutants (M-TOL20-01 to -06) [done 2026-12-30]

**Checkpoint (2026-12-30, what the protocol asks of a call)**: INV-TOL-20 is added and enforced; GAP-256 is registered and
closed. The counts are 327 invariants in 19 contexts, 3986 invariant test cases, 5377 without the mutants (227 of them
on MySQL), 9286 collected, 3909 mutants (47 of them on MySQL) and 227 gaps (3 open, 224 closed).

## Phase 74: small repairs that the comparison had left (2026-12-30, constitution v8.5.0)

Holding the specs against the code (Phase 70) had left a list of things too small to stop for, and the maintainer
asked for them next. T213 is one of them.

- [X] T229 MEDIUM [US3] Keep one answer to a call of the client's own function (GAP-257; INV-RUN-23 and INV-SDK-04, new invariants; principle III; 005: T099; 012: T027). Core stored every answer, and a second program could run an answered call again; the SDK itself sent an error as a second answer where the reply to its first one was lost. Found by asking what the specs say of two programs that answer the same call. 7 test functions in `test_run_execution.py`, 5 in `test_sdk.py` with the SDK's helpers against Core's own routes, and 2 on MySQL in `test_mysql_meetings.py`; 32 required mutants (M-RUN23-01 to -21, one of them on MySQL, M-SDK04-01 to -11), three re-anchored (M-CNV-28, M-AUT15-03, M-PI22-09) [done 2026-12-30]
- [X] T230 LOW Remove what nothing uses: the modules `services/search_service.py`, `services/searxng_service.py`, `platform_tools/handlers/web/web_search_handler.py`, `platform_tools/handlers/platform_tool_service.py` and `utilities/count_tokens.py` of Core, and the image files `apps/core/docker/db/Dockerfile` and `apps/core/docker/api/Dockerfile.agent-summaries` with what belonged to them alone. Two of the modules would have sent addresses that a model chose to a crawler, past the outbound policy, had anything called them. No behaviour changes; one required mutant re-anchored (M-SBX11-10) [done 2026-12-30]
- [X] T231 MEDIUM [US3] [US4] Leave the SDK's log to the program that uses it (GAP-258; INV-SDK-05, a new invariant, and INV-ARC-12 restated; principle V; 012: T028). The SDK and the file service logged through a helper that had a handler and a level of its own: it printed into the caller's program, wrote whole conversations at INFO, and replaced an error whose text held a percent sign by another. Found while that helper was to be taken out. 3 test functions of 7 cases in `test_sdk.py` and one extended in `test_process_start.py`; 19 required mutants (M-SDK05-01 to -17, M-ARC12-05, -06) [done 2026-12-30]
- [X] T232 LOW [US3] Repair two of the SDK's ways to answer a call that never did (GAP-259; INV-SDK-04; 012: T029): the helper that listens for a Run's calls never saw one, and the entity's shortcut handed in the Assistant's id. Found when the repairs of T229 were read once more. 1 test function in `test_sdk.py`, and the helper runs in three others; 3 required mutants (M-SDK04-12 to -14) [done 2026-12-30]
- [X] T233 MEDIUM [US4] Let Kimi's host keep a Run's history (GAP-175; INV-RUN-08 restated; principle X; 005: T100; 007: T040). A Run's requests to Kimi named a cache point behind the instructions, so its host kept those alone and charged the whole history as new input at every call. Read on 2026-12-26 and left for a measurement, which 20 calls to both models gave (016 research O52). 1 test function in `test_prompt_cache.py`, and the two of a chat's Runs hold for Kimi as for every such host; 3 required mutants (M-RUN08-21 to -23) [done 2026-12-30]

**Checkpoint (2026-12-30, small repairs that the comparison had left)**: INV-RUN-23, INV-SDK-04 and INV-SDK-05 are added
and enforced; INV-ARC-12 and INV-RUN-08 are restated; GAP-175 and GAP-257 to GAP-259 are registered and closed; T213 is
done; T221 stays open. The counts are 330 invariants in 19 contexts, 4060 invariant test cases, 5470 without the mutants
(229 of them on MySQL), 9436 collected, 3966 mutants (48 of them on MySQL) and 231 gaps (3 open, 228 closed).

**Checkpoint (2026-12-31, the work of Phases 71 to 74 read with a fresh context)**: another model read it before its
release, and then the repairs that followed from that. Every finding that could be repeated is repaired in the context that
it belongs to, whose `tasks.md` has the task: 009 T051 (GAP-270, high, in the released Core too), T052, T053, T054 (GAP-271,
medium, in the released Core too) and T055, 005 T121, and 012 T041 to T044. GAP-270 and GAP-271 are registered and closed;
INV-TOL-07, INV-TOL-18 to INV-TOL-20, INV-RUN-23, INV-SDK-04 and INV-SDK-05 are restated; no rule is new, and the
constitution stays as it is. The counts are 330 invariants in 19 contexts, 4113 invariant test cases, 5534 without the
mutants (229 of them on MySQL), 9544 collected, 4010 mutants (48 of them on MySQL) and 233 gaps (3 open, 230 closed).

## Phase 75: how long information is kept, and what a deletion reaches (2026-12-31, constitution v8.6.0)

The maintainer asked for rules on how long information is kept, on what a deletion reaches and on how the access of one
account is stopped.

- [X] T234 MEDIUM [US3] Let evidence go after a year, and let a person hold it (GAP-261; INV-LED-09, a new invariant, INV-LED-05 and INV-LED-06 restated; principle IV; 006: T021 to T024). Every event carried a date from which it may go, and nothing looked at it. The anchors, which prove that nobody changed the ledger, last as long now: in a volume, a file a month. Writing this down showed that a stack which was installed before would have been told of the volume and not have mounted it, so `pdavid` mounts a volume that a release brings. 15 test functions in `test_evidence_retention.py`, 2 on MySQL, 2 in `test_execution_ledger.py`, 2 in `test_log_retention.py` and 2 in the platform package; 41 required mutants (M-LED-37 to M-LED-77, one of them on MySQL) [done 2026-12-31]
- [X] T235 MEDIUM [US2] Take a deleted conversation out of the records of its Runs (GAP-260; INV-RUN-24, a new invariant, INV-RUN-19 restated; principle II; 005: T101, T102). 10 test functions in `test_evidence_retention.py` and on MySQL; 24 required mutants (M-RUN24-01 to -24) [done 2026-12-31]
- [X] T236 MEDIUM [US2] Keep what was deleted deleted when a backup is restored, per FR-034 (GAP-262; INV-ARC-14, a new invariant; principle II): `services/deletion_journal.py`, `daemons/replay_deletions.py` and the operator's guide `apps/core/docs/restoring-a-backup.md`. 10 test functions in `test_deletion_journal.py`; 23 required mutants (M-ARC14-01 to -23) [done 2026-12-31]
- [X] T237 MEDIUM [US1] Let an administrator stop the access of one account and give it back (GAP-263; INV-IAM-18, a new invariant; principle V; 002: T044). 3 test functions in `test_iam.py`; 14 required mutants (M-IAM-95 to -108) [done 2026-12-31]
- [X] T238 MEDIUM [US4] Give logs and traces an end, per FR-033 (GAP-264; INV-ARC-15, a new invariant): the deployment limits the logs of its host by their age, and every shipped stack keeps a trace for three days. The two stacks of `apps/core` (the development example and the generator) had been left out at first; the check that finds every compose file by itself found them. 4 test functions in `test_log_retention.py`, 2 in `tools/tests/test_core_deployment.py`; 9 required mutants (M-ARC15-01 to -09) [done 2026-12-31]
- [X] T239 LOW Say in the six commercial licence notices and in the SDK's README that the hosted service needs no commercial licence, as its terms say; the notices asked every company for one [done 2026-12-31]
- [X] T240 HIGH [US3] Let another model read T234 to T239 and what was repaired after it, and repair what it proves: 17 points, then 5 more in the repairs, and in a third reading one step for operators that came too late, none of them in a release. The worst: a Run that never told its end was deleted under a conversation that was still there; a key that its owner revoked, or an administrator replaced, while the access was closed worked again once it was opened; repeating the deletions took the files that a coding task had made since; a lawful deletion after a year was reported as a break in the ledger; and a log limit that had not taken effect looked as if it were in place for ever. 48 required mutants (M-LED-78 to -87, M-RUN24-25 to -35, M-ARC14-24 to -37, M-IAM-109 to -114, M-ARC15-10 to -16) (002: T045; 005: T103; 006: T025) [done 2026-12-31]

**Checkpoint (2026-12-31, how long information is kept)**: INV-RUN-24, INV-LED-09, INV-IAM-18, INV-ARC-14
and INV-ARC-15 are added and enforced; INV-RUN-19, INV-LED-05 and INV-LED-06 are restated; GAP-260 to GAP-264 are registered
and closed; T221 stays open.

## Phase 76: what a client installs (2026-12-31, constitution v8.6.0)

The maintainer asked what the users of the SDK download, and then for this repair.

- [X] T241 LOW [US3] Let an installation of the SDK bring nothing of the server (GAP-265; INV-SDK-06, a new invariant; principle VII; 012: T045). One function of the shared package looked up in the database who is an administrator, and brought the definitions of the server's tables, a database toolkit, its driver and two packages that hash passwords into every application that uses the SDK. The function and the two requirements are gone, the API and the training application ask by their own code, and CI no longer runs the clients' checks for a change of the tables. An installation has 26 packages instead of 31. 4 test functions in `test_package_floors.py`; 7 required mutants (M-SDK06-01 to -07) [done 2026-12-31]

**Checkpoint (2026-12-31, what a client installs)**: INV-SDK-06 is added and enforced; GAP-265 is registered and closed. It
reaches everybody who installs any release of the SDK with the next release of `projectdavid_common`; Core's images keep the
release of that package that they name until its release flow moves it. The counts are 336 invariants in 19 contexts, 4231 invariant test cases, 5697 without
the mutants (249 of them on MySQL), 9873 collected, 4176 mutants (49 of them on MySQL) and 239 gaps (3
open, 236 closed).

## Phase 77: open work, finished in one change (2026-12-31, constitution v8.7.0)

The maintainer asked for the open work that could be finished here, in one change.

- [X] T242 MEDIUM [US4] Tell a host of a coding session's list which download the session asks for, and nothing beside it (GAP-266; INV-COD-60, a new invariant, INV-COD-16 restated; principle VI; 016: T255). 11 test functions in `test_coding_egress.py`; 32 required mutants (M-COD60-01 to -32) and two more of INV-COD-16 (M-COD16-57, -58) [done 2026-12-31]
- [X] T243 LOW Hold the whole repository to one lint rule: one `ruff.toml` at the root for every file, the findings that a run without a verdict had let pile up repaired, and the same check, with a verdict, before a commit, on a pull request and on a push. `tools/tests/test_lint_baseline.py` [done 2026-12-31]
- [X] T244 MEDIUM [US4] Let every image of Core contain this repository's packages at the versions of its release, per FR-035 (GAP-267; INV-ARC-16, a new invariant). Two images copied two lists of packages over each other, the versions of our packages stood in the files of each image, and somebody edited them after a release. One program, `docker/siblings/image_packages.py`, fills every image in one order and checks it. A candidate releases what an image contains and moves the versions by itself (`tools/release/propagate_internal.py`); a release publishes the libraries, compares the wheels with its own source, builds, pulls each image again and starts it, and only then gives it its version (`siblings.py`, `start_image.py`, `release.yml`). The services package names what it uses and nothing else, and is tested at the lowest and at the newest versions that it allows. A trial of the real API image, sandbox and training image showed what the lists alone had not: `pip` keeps a package that the base image brought, and rebuilds the compiled files of one that it removes. 16 test functions in `test_image_packages.py`, five more files of tests for the release's own programs; 31 required mutants (M-ARC16-01 to -31), two re-anchored (M-ARC08-03, -05) [done 2026-12-31]
- [X] T245 MEDIUM [US4] Carry out a tool call that a model writes in the form of its own family, and show its marks to nobody (GAP-268; INV-RUN-25, a new invariant, INV-RUN-22 and INV-COD-39 restated; principle XI; 005: T122). 28 test functions in `test_native_tool_calls.py`, five in `test_coding_reply_ends.py`, one in `test_openai_compat.py`; 94 required mutants (M-RUN25-01 to -94), 16 re-anchored, two dropped (M-COD39-54, whose place is another's now, and M-COD39-56, whose line nothing reached any more) [done 2027-01-01]
- [X] T246 MEDIUM [US4] Serve the models of DeepSeek's own API on their caller's key, by a worker of the engine, with their reasoning brought back as the API demands (INV-RUN-26, a new invariant, PI-13, INV-RUN-17 and INV-INF-22 restated; GAP-269, low, found on the way: the call of a cancelled Run went on until its model's server said its next word; principle X; 005: T123). 20 test functions in `test_deepseek_provider.py`, two in `test_coding_reply_ends.py`; 56 required mutants (M-RUN26-01 to -56), eight re-anchored, one dropped with its file (M-ARC03-18). No live model was asked [done 2027-01-01]
- [X] T247 LOW [US4] Let an owner choose a coding workspace's repository and branch from lists (INV-COD-61, a new invariant, INV-COD-23 restated; principles I and V; 016: T256). Nothing tells an account of which nothing may be shown from one without the operator's app; the lists' tokens are revoked before the answer, and no name of a list is stored or logged. 20 test functions in `test_coding_repositories.py`; 60 required mutants (M-COD61-01 to -60). No real app was asked [done 2027-01-01]
- [X] T248 LOW [US3] Keep one Assistant of the command-line client for each declaration in its user's account (GAP-272; INV-SDK-07, a new invariant; principle III; 012: T046). 6 test functions in `test_sdk.py`; 21 required mutants (M-SDK07-01 to -21) [done 2027-01-01]
- [X] T249 MEDIUM [US2] Give each owner a second protected assistant, for the Playground's coding tasks (INV-AGT-02 restated; principle I; 004: T014). 5 test functions in `test_assistants.py`; 13 required mutants (M-AGT02-01 to -13) [done 2027-01-01]
- [X] T250 MEDIUM [US4] Answer every search of several at the same moment (GAP-273; INV-KNW-23, a new invariant; principle XII; 008: T044). 4 test functions in `test_knowledge_search_turns.py`; 7 required mutants (M-KNW23-01 to -07) [done 2027-01-01]
- [X] T251 LOW [US2] Say in an assistant's summary whether it has the coding tool, without reading its tools (INV-AGT-01 extended; principle I; 004: T015). 1 test function in `test_assistants.py` and 1 on MySQL in `test_mysql_assistants.py`; 4 required mutants (M-AGT01-03 to -06) [done 2027-01-01]
- [X] T252 MEDIUM [US4] Let an owner sign in to an MCP server that acts for a person, such as Google's for Gmail, Drive and Calendar, and keep that sign-in alive without them (INV-TOL-21, INV-TOL-22 and INV-TOL-23, new invariants, INV-TOL-16 restated; principle V; 009: T056 to T060). 36 test functions in `test_mcp_sign_in.py`, one in `test_aws_account.py`, 2 on MySQL in `test_mysql_meetings.py`, 2 in the SDK's unit tests; 101 required mutants (M-TOL21-01 to -43, M-TOL22-01 to -40, M-TOL23-01 to -15, M-TOL16-03, M-TOL19-20 and -21), fourteen re-anchored. No real account was signed in (009: T060, open) [done 2027-01-01]
- [X] T253 MEDIUM [US2] Let an administrator end the protected key that a Portal holds for an account, so that a Portal can replace it after its own secrets may have been read (INV-IAM-03 restated; principle V; 002: T046). 2 test functions in `test_iam.py`; 10 required mutants (M-IAM-115 to -124), one re-anchored [done 2027-01-01]
- [X] T254 MEDIUM [US4] Say in one reference how inference runs, for callers and for operators, and hold it and the READMEs to the code: every example runs, every table is compared (INV-INF-32, a new invariant; principle VII; 007: T045). 12 test functions in `test_inference_docs.py`; 12 required mutants (M-INF32-01 to -12) [done 2027-01-01]
- [X] T255 MEDIUM [US4] End a Run on a managed model whose reply reached its limit with the words that it has, as on every other model, and name the limit where it cut off a call (GAP-274; INV-RUN-17 and INV-COD-11 restated; principle V; 005: T124). 1 required mutant (M-RUN17-07), one re-anchored [done 2027-01-01]
- [X] T256 MEDIUM [US4] Give the API a reference that says what it does, per FR-036 (INV-ARC-17, a new invariant; principle VII): words, an example and an answer for each of the 161 operations, a page of Core's own at `/mydocs`, and the same words in `/openapi.json` and in the file for the documentation site. Playing the examples found a request for a Run that asked for an id and two times nobody needed (005: T125) and an erased account that the SDK reported as a failure. 25 of the 161 calls need something beyond Core and are left out of the play by name, with the reason; the models of the application check their examples. 16 test functions in `test_api_reference.py`, three in Core's `test_public_openapi.py`; 31 required mutants (M-ARC17-01 to -31) [done 2027-01-01]
- [X] T257 HIGH [US3] Let another model read T242 to T256 before their release, and repair what it proves, each finding repeated first. In this repository 26 points, nothing of them in a release. The worst: the erasure of an account left its sign-ins at the services that it had signed in to; the lists of repositories did not count what they ask of the code host; a call that a reply shows as an example, in an indented block, was carried out, and one that came as data and in the text was carried out twice; `go` got no module whose sums it has to check; seven workers saw a cancel only with their server's next word; and a release that stopped after its tags left the next one without the images that were last tagged (`tools/release/tagged_images.py`). 79 required mutants, 36 of them on the lists and on the calls in a model's text (002: T046, T047; 005: T126; 007: T046; 009: T061; 012: T047; 016: T257, T258) [done 2027-01-01]
