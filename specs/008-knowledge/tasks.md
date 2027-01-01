# Tasks: Knowledge (files, vector stores, ingestion)

**Input**: Design documents from `/specs/008-knowledge/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The fixes landed in this monorepo (the
cutover is done and the legacy repositories are archived), each with a regression test in
`tests/invariants/test_knowledge.py`, a required mutant in `mutation/kill_list.yaml` and a closed
entry for its gap in `tests/invariants/invariants.yaml`; the bracketed legacy repository names
record where the code lived when the task was written. The same work is ordered across contexts
in [001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-KNW-01 to INV-KNW-05, PI-08 and PI-10 under context `knowledge` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove owner-only file access and soft deletion (INV-KNW-01, INV-KNW-02), with GAP-06 as a strict expected failure, in `tests/invariants/test_knowledge.py`
- [X] T003 [P] [US2] Prove signed links (PI-10), with GAP-07 and GAP-14 as strict expected failures, in `tests/invariants/test_knowledge.py`
- [X] T004 [P] [US3] Prove store use, search visibility and store admission (INV-KNW-03 to INV-KNW-05) in `tests/invariants/test_knowledge.py`
- [X] T005 [P] [US4] Prove fenced claims and bounded retries (PI-08) in `tests/invariants/test_knowledge.py`
- [X] T006 Required mutants M-KNW-01 to M-KNW-07, M-PI08-01 to M-PI08-03 and M-PI10-01 to M-PI10-04 in `tests/invariants/mutation/kill_list.yaml`
- [X] T007 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 7 invariants proved by 12 test functions, 3 gaps encoded, 14 of 14 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

Order: high, then medium. Each task ends by setting the invariant's status and the gap entry in
`tests/invariants/invariants.yaml`, adding a required mutant for the new guard in
`mutation/kill_list.yaml`, and re-rendering the contracts.

- [X] T008 [US1] GAP-06 (high): filter `deleted_at` on the metadata, base64 and signed download routes in `routers/files_router.py`, so links minted before the deletion stop working too [legacy: projectdavid-core] (001: T029)
- [X] T009 [P] [US2] GAP-14 (medium): remove the `"default_secret_key"` fallback and the incompatible signers in `FileService.get_file_as_signed_url` and `SambaClient.get_file_as_signed_url`, or make them share Core's signer [legacy: projectdavid-services] (001: T037)
- [X] T010 [P] [US2] GAP-07 (medium): bound `expires_in` in `generate_signed_url` (for example 1 to 3600 seconds) [legacy: projectdavid-core] (001: T036)

## Dependencies and execution order

- Phase 1 is complete.
- T009 and T010 landed together. The signers were not unified (Core must not import a new symbol
  from the separately released services package), so each package keeps one signer with its own
  bound, and `test_a_signed_link_has_a_bounded_lifetime` pins both.
- The GAP-10 fix ([002 tasks](../002-identity-access/tasks.md), T008, done 2026-12-12) moved
  this context's 403 assertions for strangers in `test_knowledge.py` to the answer for a missing
  file.

## Phase 3: Convergence

- [X] T011 Update spec.md so that US1/AC3, US2/AC3 and US2/AC4 no longer say "fails today" (GAP-06, GAP-07 and GAP-14 are closed), FR-002 and FR-007 drop "partial", the latent-signer edge case is replaced by the deleted `SambaClient` signers, the storage-error edge case names the closed GAP-16 and the open GAP-18 in 001, the lifetime bound of 86,400 seconds replaces the open assumption, and SC-001 to SC-003 carry the current counts (13 test functions, 28 knowledge mutants, 3 closed gaps) per US1/AC3, US2/AC3, US2/AC4, FR-002, FR-007, SC-001, SC-002 and SC-003 (partial)
- [X] T012 Update plan.md so that the summary, testing, performance and scale lines, the Constitution Check (I fails only through GAP-10 of 002; V and VII pass), the source tree (the deleted `SambaClient.get_file_as_signed_url`, the services and Core unit tests, M-KNW-08 to M-KNW-14 and M-PI10-05 to M-PI10-11) and the structure decision describe the code as it is now, with the two-signer decision recorded, per plan: Summary, Constitution Check and Source Code (partial)
- [X] T013 Update data-model.md so that `File.deleted_at` is unreadable on every path through one live-file lookup, and the signed link states its 1 to 86,400 second lifetime, the services signer in Core's format with no fallback key, and drops the "Today" sentences about GAP-07 and GAP-14 per plan: data model (partial)
- [X] T014 Update the Phase 2 introduction in tasks.md to say that the fixes landed in this monorepo with their regression tests, mutants and closed catalogue entries, instead of in a legacy repository per plan: development workflow (partial)
- [X] T015 Correct the `FileService.get_file_with_metadata` docstring in `packages/services/src/projectdavid_services/services/file_service.py`, which tells callers to pass `user_id=None` to bypass the owner check, although the code refuses it (403); Core passes the file's owner, whose signature already proves the link per FR-001 (partial)

## Phase 4: Convergence

- [X] T016 Extend `test_a_soft_deleted_file_is_unreadable_on_every_path` in `tests/invariants/test_knowledge.py` so that a stranger asks as well as the owner: by id (no file), as base64, as a stream, with its metadata and for a new link from the services signer every answer is 404 like the owner's (never 403), and Core's signing route answers a stranger 404 for the deleted file too; keep M-KNW-08 to M-KNW-14 killed per US1/AC3 (partial)
- [X] T017 Update spec.md so that the SambaClient edge case names both deleted signers (the services package's and Core's own `utilities/samba_client.py`) and the unmounted `routers/samba_router.py`, which was the only caller of the old signer and cannot run (it passes no `user_id`); SC-001 says that a 14th function in `test_knowledge.py` proves INV-ARC-03 for the file service's messages beside the 13 proofs of this context; and the lifetime assumption says that the bound is one constant in Core's files router and one in the services file service, so a tighter bound changes both, and the lifetime test pins 86,400 in both per Edge Cases, SC-001 and Assumptions (partial)
- [X] T018 Update plan.md so that the summary mentions the 14th function (INV-ARC-03, GAP-16) beside the 13 proofs, and the source tree lists Core's `utilities/samba_client.py` (storage only: its signer was deleted) next to the services copy per plan: Summary and Source Code (partial)
- [X] T019 Update data-model.md so that the `deleted_at` row and the signed-link paragraph say where each guard sits: `FileService._live_file` in the services package, the `deleted_at` filters in Core's download, signing and list routes, and the download route (not `_verify_sig`, which returns a boolean) answering 400 for an expired link, 403 for a wrong signature and 404 for a deleted file per plan: data model (partial)
- [X] T020 Update the Dependencies section of tasks.md so that "T009 before T010 if the signers are unified" records the outcome: each package keeps one signer with its own bound, and `test_a_signed_link_has_a_bounded_lifetime` pins both per plan: Complexity Tracking (partial)

## Phase 5: Convergence

- [X] T021 Reword the SambaClient edge case in spec.md so that it says `FileService.get_file_as_signed_url` has no live caller in Core, because `routers/samba_router.py`, the only module that calls it, is not mounted and omits the required `user_id`, instead of saying "no caller" and "the only module that called it" in one sentence per Edge Cases (partial)

**Checkpoint (2026-12-12, GAP-10)**: a stranger's file answers like a missing one on every read
path, in Core's signing route and in the services signer
(`test_a_foreign_file_answers_exactly_like_a_missing_one` carries INV-KNW-01, INV-KNW-02 and
INV-IAM-08, so the file holds 15 test functions and the context 14). M-KNW-01, M-KNW-10 to
M-KNW-12, M-KNW-14, M-KNW-15 and M-PI10-01 were rewritten against `FileService._owned_by` (M-KNW-15
now guards the owner check of the services soft delete), and the identity mutants M-IAM-40 and
M-IAM-41 guard the helper and the signing route. 29 of 29 knowledge mutants killed.

## Phase 6: Convergence (2026-12-26)

Found by reverse-engineering `dev` at e0e16e4 against FR-001 to FR-019. Severity is graded on the
scale of the constitution. GAP-180 to GAP-189 are not yet in the catalogue: the change that takes a
task on registers its gap (`tests/invariants/gaps.yaml`, the gap report) with a strict expected
failure, or closes it with a catalogued invariant, a required mutant and re-rendered contracts.
T022, T024, T026, T028, T029 and T035 were reproduced by probes; the others were read through.

- [X] T022 HIGH [US4] GAP-180: a failed or interrupted source read must not block the owner's erasure for good. `apps/core/src/api/entities_api/services/ingestion/execution.py:79-81` treats the read as a remote effect that cannot be confirmed, so when `download_source` raises (storage down, object missing, size mismatch, no primary storage, or its own fence or heartbeat refusing because the owner asked to be erased or detached the file meanwhile), `worker.py:94` never removes the `ingestion_activities` row, and `activity.py:75-87` answers 409 to that account's erasure for ever. Keep a row only for calls that can still write after they raise (`execution.py:89-91`). Done when: tests raise from the downloader, and detach and quarantine during it, and each leaves no activity row and a passing drain check; `test_worker_uncertain_download_retains_activity` (`apps/core/tests/unit/test_native_ingestion_worker.py:209`), which asserts today's behaviour, is changed with the reason. Per FR-012, US4/AC3, Constitution II (contradicts) [done 2026-12-26: GAP-180, INV-KNW-06; `test_worker_uncertain_download_retains_activity` now asserts that a failed read drains]
- [X] T023 HIGH [US4] GAP-180: a dead process's activity rows need a way out. A killed ingestion worker (`worker.py:73-101`) or query encoder (`query_runtime.py`, `QueryEncoder.encode`) leaves its row for ever and no command or daemon clears it. Clear them only on proof that the process is gone, for example a new single instance that holds an exclusive database lock removes the rows of its predecessors, or an operator command that refuses without that proof; never by age. Done when: a test kills an execution between admission and acknowledgement, shows that nothing clears the row while the old process may live, and that the recovery removes it and erasure proceeds. Per FR-012, Constitution II (missing) [done 2026-12-26: GAP-180, INV-KNW-06: a database lock per process (`ProcessLock`), and the document worker removes the records of a free lock; M-KNW06-01 to 06]
- [X] T024 HIGH [US5] GAP-181: every admitted `file_search` attempt ends settled or released. In `apps/core/src/api/entities_api/orchestration/mixins/file_search_mixin.py` a cancel while `admit` runs (`:229-322`) passes both handlers, so there is no release and the row stays pending; a stream closed at the first status event (`:325`, `GeneratorExit`) is caught by neither `:492` nor `:520`; a cancel while `settle` runs (`:444`) finds `billing_finalized` already true and drops the settlement. Done when: tests cancel during admit, close the generator at the first event and cancel during settle, and each leaves a terminal row and a settle or reject call that completed. Per FR-016, US5/AC3 (partial) [done 2026-12-26: GAP-181 (with 009 T022: GAP-190), INV-TOL-08]
- [X] T025 HIGH [US5] GAP-181: finish the attempts that nothing finished. A failed `settle` or `reject` is only logged (`file_search_mixin.py:447-455, 512-518, 546-551`), a process that dies leaves the row `pending`, and nothing reads the table again (`services/tool_invocation_service.py`). Add a reconciler that finalises attempts older than the longest call as not billable, and repeats settle or reject until the billing service has confirmed it (recorded, which needs a column or a table). Done when: with a bridge that fails and then works, each attempt ends with exactly one confirmed settle or release, and an old pending row is released. Per FR-016 (missing) [done 2026-12-26: GAP-181 (with 009 T023: GAP-191), INV-TOL-09. A pending attempt is closed when its Run or Action has ended or is gone, not by its age (constitution II)]
- [X] T026 HIGH [US1] GAP-182: purge the bytes from where they were written. `apps/core/src/api/entities_api/daemons/purge_soft_deleted_files.py:127-129` and `daemons/purge_expired_files.py:188-190` force `local_root_override=SHARED_PATH` on every backend, so where `STORAGE_LOCAL_ROOT` differs from `SHARED_PATH` (the platform's `runtime_storage.py` allows a folder below it) the object looks absent, the `File` row is deleted and the bytes stay, out of reach of account erasure too. Use the override only for legacy `samba` rows. Done when: a test with two different roots shows both daemons removing the bytes before the row. Per FR-008, US1/AC4, Constitution II (contradicts) [done 2026-12-26: GAP-182, INV-KNW-07; M-KNW07-01, 02]
- [X] T027 HIGH [US3] GAP-185: an administrator is not the owner of a store. `apps/core/src/api/entities_api/routers/vectors_router.py:125-132` lets an administrator through on every attachment, raw-vector and search route, `:278` and `:298` on the reads of a store, and `:338` on its deletion, against INV-KNW-03 and principle I (no file route does this). Remove the exception for a store and its content; keep creating for a user (`:171`) and listing a user's stores (`:258`). First check that the platform's own service callers use the owner's key. Operator access, if wanted, needs a stated exception in the constitution before the code keeps it. Done when: a non-owner administrator gets 404 on each of those routes, with a test and a required mutant of INV-KNW-03. Per FR-003, FR-015, US3/AC4 (contradicts) [done 2026-12-26: GAP-185, INV-KNW-03 extended; creating for a user and listing a user's stores stay; M-KNW-16, 17]
- [X] T028 MEDIUM [US2] GAP-183: serve no active content inline. `apps/core/src/api/entities_api/routers/files_router.py:110-122` sends `text/html`, `image/svg+xml` and `text/javascript`, all accepted uploads that a model can also write, `inline` with no policy, so a link runs them on the API's origin. Send inline only a closed list (PNG, JPEG, GIF, WebP, PDF, plain text) and everything else as an attachment, with `Content-Security-Policy: default-src 'none'; sandbox` on inline answers other than PDF. Done when: tests show HTML, SVG and script files coming as attachments, with a required mutant. Per FR-010, US2/AC5 (contradicts) [done 2026-12-26: GAP-183, INV-KNW-08; M-KNW08-01, 02]
- [X] T029 MEDIUM [US2] GAP-184: keep link signatures out of traces. `apps/core/src/api/entities_api/observability/tracing.py:30` instruments every route, so the span of `GET /v1/files/download` carries `http.url` with `signature=`, and the shipped collector exports each span to its own log and to Jaeger. Exclude the route or rewrite the URL attribute with a request hook, and drop the route's `print` and error-level line (`files_router.py:70-72`). Done when: a test with an in-memory exporter finds no attribute that holds the signature. Per FR-011, Constitution V (contradicts) [done 2026-12-26: GAP-184, INV-KNW-09, the shipped nginx too; M-KNW09-01, 02]
- [X] T030 MEDIUM [US3] GAP-186: bound what one owner can store. Nothing limits the stores an owner creates, each a Qdrant collection (`vectors_router.py:160-213`), the files or bytes uploaded (`files_router.py:131-166`, `packages/services/src/projectdavid_services/services/file_service.py:153-269`; the only upload limit is the shipped nginx's), and `download` and `base64` hold the whole object in memory (`file_service.py:395-423`). Add limits with defaults that refuse with a 4xx, and stream downloads. Done when: tests show each limit refusing, and a download that does not read the object whole. Per FR-017 (missing) [done 2026-12-27: GAP-186, INV-KNW-13]
- [X] T031 MEDIUM [US5] GAP-186: bound what one `file_search` call does. `file_search_mixin.py:173, 368` searches every store id of the Assistant's `tool_resources`, one encoding each on the single encoder slot, which answers 503 to every other tenant while busy, for one price. Cap the number of stores (refused when the Assistant is written and when the tool runs) and encode the query once per model. Done when: a list above the cap is refused and N stores cause one encoding. Per FR-017 (missing) [done 2026-12-27: INV-KNW-11]
- [X] T032 MEDIUM [US4] GAP-186: one document must not stop ingestion for everyone. The worker is one process that parses in its own memory with limits on size, pages and chunks but none on time or memory (`services/ingestion/processor.py:10-13, 175-190`; the shipped compose sets none either), and takes queued files in id order (`lifecycle.py:168-193`), so a slow or pathological file, or one owner's backlog, holds every other owner's. Parse in a child process with a time and a memory limit that fails the file, and take turns by owner. Done when: a test with a parser that never returns ends in a `failed` association and the next owner's file is processed. Per FR-017 (missing) [done 2026-12-27: INV-KNW-12]
- [X] T033 MEDIUM [US6] GAP-187: the inventory's cost must not grow with what is stored. `services/ingestion/visibility.py:171-205` loads and locks every raw point id of a store on every raw search and sends them all to Qdrant in the filter; `inventory.py:63-92` reads and locks every inventory row of the store and runs once for each recorded point (`:489`), so a batch of 500 points on a store of n reads 500 times n rows under the owner's lock. Keep hidden points hidden without listing the visible ones, and keep a running total per store. Done when: a MySQL test shows that the rows read by one search and one upload do not depend on how much is stored. Per FR-017 (contradicts) [done 2026-12-27: INV-KNW-22, `test_mysql_vector_cost.py`. Each hit is checked against its row and the search asks again past hidden points, the store's total is the ledger's last entry, expired files are found by an index on files (migration b3e7c1a9d204), and the records of raw uploads are no longer read. A search still reads one row per processed file of the store, the publication list, bounded by `FILE_MAX_COUNT_PER_OWNER`]
- [X] T034 MEDIUM [US6] Prove the inventory and storage billing in CI: the inventory, entitlement, billing bridge, reconciliation and erasure cut-off have no test that CI runs (only `tools/vector_billing/`, by hand, with a local Docker). Move the proofs, with those of the raw upload receipts (FR-013), into `tests/invariants/test_mysql_*.py` (CI has MySQL for them) and catalogue invariants for FR-018 and FR-019 with required mutants. Done when: CI runs them and the kill list is green with them. Per SC-004, Constitution VIII (missing) [done 2026-12-27: INV-KNW-19 to INV-KNW-21, 16 mutants, `test_mysql_vector_*.py`; `tools/vector_billing/` is gone]
- [X] T035 MEDIUM [US1] GAP-189: names that cannot be stored or sent. `file_service.py:173-206` accepts `: * ? < > "` and names longer than the file system takes, then storage fails and the client reads 500; `files_router.py:120` puts the real name into a Latin-1 header, so `use_real_filename=true` answers 500 for a name outside Latin-1. Build the storage key from the id and a safe suffix or refuse the name with 400, and send `filename*` (RFC 5987). Done when: tests upload such names without a 500 and download a Japanese name. Per FR-009, US1/AC5 (partial) [done 2026-12-27: GAP-189, INV-KNW-10]
- [X] T036 LOW [US3] GAP-188: a chosen id must not say that another tenant holds it. `vectors_router.py:193-196, 219-228` answer 409 when any tenant has the `shared_id`; the raw file record route (`:416-424`) passes the client's `file_id` as the primary key and nothing maps the conflict (`services/vectors_service.py:236-243`), so it answers 500. Make the ids the server's or unique per owner (a schema change), and answer a foreign id like an unused one. Done when: a test gets the same answer for another tenant's id and for a free one. Rated low because the SDK's store ids are random. Per FR-014, US3/AC5, Constitution I (contradicts) [done 2026-12-27: GAP-188, INV-KNW-15; no schema change]
- [X] T037 LOW [US6] An enrolled owner without funds: a search and a raw write answer 503 "funding unavailable" (`services/ingestion/storage_entitlement.py:115-132`, `vectors_router.py:100-107`) where 402 would say what to do, and ingestion embeds the document on all three attempts before it fails it (`lifecycle.py:285-310`). Answer 402 and ask before embedding, leaving the job queued. Done when: tests show 402 and no encode call. Per FR-019 (partial) [done 2026-12-27: INV-KNW-16; a wallet that was only cut off stays 503]
- [X] T038 LOW [US3] The delete route's description (`vectors_router.py:314`) and the purge daemons' texts promise that a soft-deleted store or file can be restored; no route restores one and it is destroyed after 48 hours. Say so, or build the restore. Done when: the published description matches the behaviour. Per US3 and Edge Cases (contradicts) [done 2026-12-27: INV-KNW-14, the texts say that nothing restores]
- [X] T039 LOW [US1] Remove two dead paths that skip the owner or lose bytes: `file_service.py:484-526` reads any file without an owner (its only caller, `services/native_execution_service.py:401-434`, is called by nothing), and `file_service.py:275-323` deletes the row after ignoring a storage error (only the unmounted `routers/samba_router.py` calls it). Done when: neither is in the tree and the tests pass. Per FR-001, FR-008 (unrequested) [done 2026-12-27: both paths and their wrappers are gone; INV-KNW-01. 2026-12-28: dev had meanwhile given the read an owner (PR 144), so that owner-scoped read and its wrappers stay, though nothing calls them; the hard delete stays removed]
- [X] T040 LOW [US6] Say how long ids stay after erasure: account erasure keeps the rows of `tool_invocation_attempts`, `pd_raw_receipts`, `pd_native_events` and `pd_storage_billing_*` with the owner's id. The maintainer decides the period and whether the ids are replaced by the subject hash. Done when: this spec states the rule and erasure or a purge keeps it. Per Constitution II (partial) [done 2026-12-27: decided to keep what the code does, and the spec says it: the ids stay as long as the records do, with no period and no replacement by the subject hash. An operator or a later decision can set a period]
- [X] T041 LOW [US1] A process that dies during an upload leaves bytes that nothing knows of. `file_service.py:206-233` writes the object before it commits the `File` and `file_storage` rows, so a stop between the two keeps the bytes and no row, and neither deletion nor account erasure can find them. Record the upload before the bytes are written, or sweep storage for objects without a row (old enough not to be in flight). Done when: a test stops between the write and the commit and the bytes are later removed. Per FR-008, Constitution II (partial) [done 2026-12-27: INV-KNW-17; the program counts what it finds and removes it only with `PURGE_ORPHANED_UPLOADS=true`; bytes left before this change keep the old keys and are not swept]
- [X] T042 HIGH [US6] With local storage, the default of a new install, no upload could be indexed: the
  API stored each file readable by itself alone and the ingestion worker runs as a user of its own
  (GAP-239; found by a run of the whole stack). Done when: the worker reads what the API stores and no
  other user can, per FR-020. [done 2026-12-27: INV-KNW-18, `test_knowledge.py`, M-KNW18-01 to
  M-KNW18-03; `UPDATING.md` says how to open earlier uploads]

Order: T022 before T023 (same evidence), T024 before T025. T026, T028, T029 and T035 are
independent of each other. T034 is wanted before T033 and T037, which change money code that no CI
test guards today.

## Phase 7: links that save the file (2026-12-29, no amendment)

- [X] T043 MEDIUM [US2] Let the owner ask for a link that saves the file whatever its type, so that a
  download button does not open an image or a PDF in the tab instead. `as_attachment` on the
  signed-URL route and on the download route, inside what the signature covers and only when true,
  so that earlier links stay valid; the SDK takes it too. Done when: tests show every type saved,
  the choice neither added, turned round nor removed by a holder, and a doubled or misspelled value
  refused, with required mutants. Per FR-021, US2/AC7 [done 2026-12-29: INV-KNW-08; M-KNW08-03 to 06]

## Phase 8: searches at the same moment (2027-01-01, no amendment)

- [X] T044 MEDIUM [US5] GAP-273, FR-022: a search must not fail because another one is at work. The encoder's service
  (`services/ingestion/query_runtime.py`) answered a question with 503 while it had another, and `query_client.py` asks
  once. Let it wait for its turn, for less time than its caller waits for the answer, and record its activity only when its
  turn has come, so that a question that waits holds up no erasure. Done when: as many questions as the service takes at
  once are all answered, one after the other, through its real HTTP server. [done 2027-01-01: INV-KNW-23, a new invariant;
  4 test functions in `test_knowledge_search_turns.py`; M-KNW23-01 to -07] (001: T250)
