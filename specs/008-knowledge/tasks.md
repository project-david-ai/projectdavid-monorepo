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
