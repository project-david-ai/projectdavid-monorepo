# Tasks: Durable object storage

**Input**: [spec.md](spec.md), [plan.md](plan.md), [data-model.md](data-model.md),
[contracts/storage-backend.md](contracts/storage-backend.md)

The list was written on 2026-12-30, from the history and the code. Phases 1 to 3 were built between
2026-12-22 and 2026-12-27; where another spec's task did the work, it is named.

## Phase 1: the backends and their settings (US1, US2)

- [X] T001 [US2] The contract, the errors and the check of a key in `packages/services/src/projectdavid_services/storage/base.py`; the local, S3 and share backends beside it, with the package's own tests on a directory and on an object store in memory
- [X] T002 [US1] The settings and their validation (`storage/config.py`), the check at the API's start (`app.py`) and `GET /v1/health?check_storage=true`
- [X] T003 [US1] The choice in every shipped Compose file, and the launcher's check that the API and the ingestion worker agree and that a local directory is mounted for both (`runtime_storage.py`; `packages/platform/tests/test_runtime_storage.py`)
- [X] T004 Terraform for a private, versioned, encrypted bucket with a lifecycle rule and a policy for one prefix, without names or accounts (`apps/core/deploy/storage-s3/`)

## Phase 2: every consumer asks the backend of the record (US3)

- [X] T005 [US3] The file service, the deletion routes, ingestion, account erasure, the purge programs and the training services ([plan.md](plan.md), the table of consumers)
- [X] T006 [US3] What the first change had missed: the import of an archive ([016](../016-coding-agent/tasks.md) T113, GAP-86), and purge programs that looked for every file below the mounted share ([008](../008-knowledge/tasks.md) T026, GAP-182, INV-KNW-07)
- [X] T007 [US3] Versions: an account's erasure removes them (INV-IAM-17), and with workload identities the purge service does ([019](../019-workload-identity/tasks.md) T005, INV-WLD-04, INV-WLD-05)
- [X] T008 [US2] Bytes of uploads that stopped before their commit can be found and removed ([008](../008-knowledge/tasks.md) T041, INV-KNW-17); local files are readable by the ingestion worker ([008](../008-knowledge/tasks.md) T042, INV-KNW-18)

## Phase 3: moving files (US4)

- [X] T009 [US4] The migration program with a dry run as its default, read-back verification, a manifest and a way back (`cli/migrate_storage.py`; `tests/unit/test_migrate_storage.py`)
- [X] T010 [US4] `--source-local-root` was accepted and ignored: a backend made from a configuration takes its root from there alone, so files of an earlier directory were reported missing. The program now makes the source's configuration with that root (`test_the_program_reads_the_source_root_it_is_given`) [done 2026-12-30]

## Phase 4: documents

- [X] T011 This spec in the form of the others: stories, requirements with the rule that proves each, plan with the constitution check, data model, contract, quickstart and checklist. The runbook's copy step lacked `--execute` and its verification stood after the step that leaves nothing to verify [done 2026-12-30]

## Phase 5: what training writes (US5, not started)

- [ ] T012 [US5] Decide how a trained adapter, a directory of files, is kept and read in a deployment without a shared path: as one archive object that the inference worker stages before it loads a model, or as objects below one key. `training/worker.py`, `training/inference_worker.py`, `training/services/artifacts.py` and `training/services/disk_preflight.py` change together, and the erasure of [010](../010-training/spec.md) with them. Waits for a deployment that trains without a shared path
