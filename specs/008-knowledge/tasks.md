# Tasks: Knowledge (files, vector stores, ingestion)

**Input**: Design documents from `/specs/008-knowledge/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. AGENTS.md forbids edits under `apps/` and
`packages/` until the cutover, so each fix lands in the legacy repository in brackets and
reaches this monorepo through the catch-up import; its gap test then passes unexpectedly and the
task ends by flipping the catalogue entry. The same work is ordered across contexts in
[001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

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

- [ ] T008 [US1] GAP-06 (high): filter `deleted_at` on the metadata, base64 and signed download routes in `routers/files_router.py`, so links minted before the deletion stop working too [legacy: projectdavid-core] (001: T029)
- [ ] T009 [P] [US2] GAP-14 (medium): remove the `"default_secret_key"` fallback and the incompatible signers in `FileService.get_file_as_signed_url` and `SambaClient.get_file_as_signed_url`, or make them share Core's signer [legacy: projectdavid-services] (001: T037)
- [ ] T010 [P] [US2] GAP-07 (medium): bound `expires_in` in `generate_signed_url` (for example 1 to 3600 seconds) [legacy: projectdavid-core] (001: T036)

## Dependencies and execution order

- Phase 1 is complete.
- T009 before T010 if the signers are unified, so that one bound applies to every signer.
- The GAP-10 fix ([002 tasks](../002-identity-access/tasks.md), T008) moves this context's 403
  assertions for strangers in `test_knowledge.py` to 404 where the file's existence must not be
  revealed.
