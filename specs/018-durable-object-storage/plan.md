# Implementation Plan: Durable object storage

**Branch**: `018-durable-object-storage` | **Date**: 2026-12-22, written out 2026-12-30 | **Spec**: [spec.md](spec.md)

## Summary

`projectdavid-services` has one contract for a place that keeps bytes under keys (`StorageBackend`)
and three implementations: a directory, an object store, and the share that came before. The file
service writes to the backend that the deployment chose and records its name with the file; everything
else in Core that needs a file's bytes asks for the backend of the record. A program moves files
between backends with read-back verification. The rules for the files themselves (who reads them, when
they are gone, what an owner may store) stay in the contexts that own them.

## Technical Context

**Language/Version**: Python 3.10 and later in the package; 3.11 in Core's images.

**Primary Dependencies**: none for `local`; `boto3` for `s3`, an optional extra of
`projectdavid-services` that is imported when the backend is made and is in Core's images; the SMB
client of the package for `samba`.

**Storage**: no table or migration of its own. The `file_storage` table of the ORM package existed;
its `storage_system` column held one value before.

**Testing**: the package's own tests, with an object store in memory; Core's unit tests for erasure,
bounded reads and the migration; the platform's tests for the launcher's check; the invariant suite
for the rules that [spec.md](spec.md) names.

**Target Platform**: Linux containers; any S3-compatible store that takes a `PutObject` with a
SHA-256 checksum.

**Constraints**: no credential in a setting; no silent fallback; no store's link leaves Core; no
change to a route, an answer or an SDK type. The images install the package from the index, so a
change that must reach Core with its own release is made in Core (`services/storage_erasure.py`).

**Scale/Scope**: single objects of up to `FILE_MAX_UPLOAD_BYTES` (500 MiB unless set). One request
stores an object of up to 64 MiB with its checksum; a larger one goes up in parts and its size is
compared afterwards.

## Constitution Check

*Checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md) v8.3.0 on
2026-12-30, at `dev` 4607329.*

| Principle | Status | Evidence |
|---|---|---|
| I Tenant isolation | Passes | ownership is decided in the database before a store is asked; the key is the server's and says nothing of its owner (INV-KNW-01, INV-KNW-02, INV-KNW-10, INV-IAM-08) |
| II Erasure and the ledger | Passes | a deletion is confirmed where the bytes were written, versions included; the record stays until then (INV-KNW-07, INV-IAM-17, INV-WLD-05); the exception for versions of files deleted earlier is GAP-223 |
| III Aggregates own their invariants | Passes | no aggregate here: the file's rules are knowledge's, and this spec names them instead of repeating them |
| IV Evidence and money are exact | Not touched | |
| V Secrets never leave, errors say nothing internal | Passes | no credential among the settings; the launcher prints names, never values; a store's error reaches a client as fixed words (INV-ARC-03) |
| VI Outbound access is governed | Passes | the endpoint is the operator's, over HTTPS unless they allow otherwise for a test; no tenant names one |
| VII One published language | Passes | clients see files by id; no route or SDK type names a backend |
| VIII Invariants are executable | Passes | every rule named has a proof and required mutants in its context; the contract of the backends is tested in the package |
| IX Work after acceptance ends | Not touched | |
| X One owner of a Run | Not touched | |
| XI Authority is decided by the platform | Not touched | |
| XII What a caller sizes is bounded | Passes | the size of an upload, an owner's files and bytes, and what a read holds in memory (INV-KNW-13) |
| Controls in deployment configuration | Passes | the choice is asked for in every shipped Compose file, and the launcher compares the API's settings with the worker's before anything starts |

## Decisions

| Question | Decision | Why not the other way |
|---|---|---|
| Where the choice is stored | In each file's record, beside its key | A deployment-wide switch would lose every older file on the day it changes |
| What happens without a valid choice | The start stops | A fallback writes files where nobody looks for them |
| Downloads | Through Core's own signed route | A store's presigned link works after the file was deleted, and names the bucket |
| Integrity | SHA-256 over the bytes, kept with the object (`pd-sha256`) and sent as the store's checksum | An ETag is not a digest of the content for an upload in parts |
| Order of an upload | Rows flushed, bytes stored, then the commit | The other order would show a file without bytes; the cost is bytes without a row after a crash, which their key makes findable |
| A commit whose outcome is unknown | The bytes stay | Deleting them could leave a committed record that names nothing |
| Old rows on the share | A thin adapter reads and deletes them | Migrating first would make the upgrade a project of its own |
| Infrastructure | A Terraform module without names or accounts | Anything else would put a deployment's facts into the repository |

## Who reads and writes a stored file

| Consumer | File | Before | Since |
|---|---|---|---|
| File service | `packages/services/src/projectdavid_services/services/file_service.py` | one share for everything | writes to the chosen backend and records its name; reads by the record; streams a download |
| Files routes | `apps/core/src/api/entities_api/routers/files_router.py`, `services/ingestion/source_deletion.py` | removed from the share | `remove_storage_replicas`: checks every key first, removes, confirms absence |
| Workspace routes and files | `routers/workspaces_router.py`, `services/coding_workspaces.py` | an import read the share through the file service's client | an import reads the backend of the archive's record (GAP-86); an export goes through the file service |
| Messages | `services/message_service.py`, `services/native_execution_service.py` | through the file service | unchanged |
| Ingestion | `services/ingestion/execution.py` | only `samba` | the backend of the document's record, then its size is compared |
| Account erasure | `services/account_erasure.py`, which calls `services/user_service.py` | only `samba` | every backend, every version (`services/storage_erasure.py`); 409 for a name that Core does not know |
| Purge programs | `daemons/purge_expired_files.py`, `daemons/purge_soft_deleted_files.py` | deleted below the mounted share | the backend of the record under its own settings; only an old `samba` row is looked for below the mounted share (GAP-182) |
| Uploads that stopped | `services/orphaned_uploads.py`, once a day in `purge_soft_deleted_files.py` | nothing found them | counted, and removed with `PURGE_ORPHANED_UPLOADS=true` (INV-KNW-17) |
| Training datasets | `apps/core/src/api/training/services/dataset_service.py`, `training/worker.py` | the share | the backend of the dataset's record |
| Start and health | `apps/core/src/api/entities_api/app.py`, `routers/routers.py` | nothing | the settings are checked at the start; the health route asks S3 for a listing under the deployment's prefix |
| Launcher and deployment | `packages/platform/projectdavid_platform/runtime_storage.py`, `tools/deploy/core-production.py` | nothing | the rendered Compose model is compared with the chosen backend before anything starts |

Not storage of this spec: a session's workspace (local disk of the sandbox service, published over
HTTP as files), and the portal and the SDK, which use `/v1` alone. The unmounted
`routers/samba_router.py` was removed on 2026-12-26 (001 T044).

Not moved yet (US5): `SHARED_PATH/models/<id>`, written by `training/worker.py`, read as a directory by
`training/inference_worker.py`, measured by `training/services/disk_preflight.py` and removed by
`training/services/artifacts.py` ([010](../010-training/spec.md)).

## Project Structure

```text
specs/018-durable-object-storage/   spec, plan, data model, contract, quickstart, checklist, tasks
packages/services/src/projectdavid_services/storage/
    base.py            the contract, its errors, the check of a key
    config.py          the settings and their validation
    factory.py         the backend of a name; the backend for new files; the health question
    local_backend.py   a directory
    s3_backend.py      an object store
    samba_backend.py   the share that came before
apps/core/src/api/entities_api/services/storage_erasure.py   versions, the purge service, presence
apps/core/src/api/entities_api/cli/migrate_storage.py        the migration program
apps/core/deploy/storage-s3/        Terraform for a bucket and its policy
packages/platform/projectdavid_platform/runtime_storage.py   the launcher's check
```

## Complexity Tracking

| Kept although it could be simpler | Why |
|---|---|
| Three backends instead of two | a deployment with old rows on the share must stay readable without a migration |
| `erase_object` in Core beside the package's `delete` | the package is installed from the index; the rule had to reach Core with Core's release |
