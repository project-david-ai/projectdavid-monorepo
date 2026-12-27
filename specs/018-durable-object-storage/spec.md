# Durable Object Storage (S3 + Local Abstraction)

Status: In implementation (Phase 1 — single-file durable storage `FileStorage`).
Date: 2026-12-22.

## Decisions Locked

1. **Scope (Phase 1):** Single-file durable storage (`FileStorage`) covering Core file API, ingestion source download/deletion, account erasure, purge daemons, training dataset download, and sandbox artifact registration (which already posts over HTTP to Core). Training LoRA adapter directories (`models/{ftm_id}` in `worker.py` and `inference_worker.py`) are a separate follow-up story.
2. **Backend semantics:** `STORAGE_BACKEND=local` reads/writes `STORAGE_LOCAL_ROOT` directly on POSIX disk (making `dperson/samba` optional/legacy for self-hosted deployments). `STORAGE_BACKEND=s3` is the production durable store. Existing `storage_system="samba"` rows remain readable and deletable during migration via the legacy `SambaStorageBackend` compatibility adapter.
3. **Signed URLs:** Keep Core's existing HMAC-SHA256 `/v1/files/download` streaming proxy. This preserves the API/portal contract, instant revocation on soft-delete (`INV-KNW-02`), erasure admission tracking, and bounded lifetime (`PI-10`) with zero external presigned-URL leaks.
4. **IaC:** Parameterized, secret-free Terraform templates live in `apps/core/deploy/storage-s3/` (no account IDs, bucket names, ARNs, or static credentials committed).

## Consumer Inventory

### In scope (durable `FileStorage` objects)
| Consumer | File | Prior Behavior | Phase 1 Behavior |
|---|---|---|---|
| Core file service | `packages/services/src/projectdavid_services/services/file_service.py` | Eager `SambaClient`; hard-coded `storage_system="samba"` | Lazy per-row dispatch via `StorageBackend`; writes `config.backend` |
| Files router | `apps/core/src/api/entities_api/routers/files_router.py` | `remove_samba_replicas` on hard delete | `remove_storage_replicas` (validates keys, confirms absence, fails closed) |
| Workspaces router | `apps/core/src/api/entities_api/routers/workspaces_router.py`, `services/coding_workspaces.py` | Exports via `FileService`; an import read the share with `FileService.samba_client` | Exports: unchanged call site, automatically use the configured backend. An import dispatches via `get_storage_backend(storage_system).download_to_path(...)` ([016](../016-coding-agent/tasks.md) T113, GAP-86) |
| Message & execution hydration | `apps/core/src/api/entities_api/services/message_service.py`, `native_execution_service.py` | Via `FileService` | Unchanged call site; automatically uses per-row backend |
| Knowledge ingestion download | `apps/core/src/api/entities_api/services/ingestion/execution.py` | Hard-required `storage_system == "samba"` | Dispatches via `get_storage_backend(storage_system).download_to_path(...)` |
| Knowledge source deletion | `apps/core/src/api/entities_api/services/ingestion/source_deletion.py` | Hard-required `storage_system == "samba"` | Allows `local`, `s3`, `samba`; adds `remove_storage_replicas` |
| Account erasure | `apps/core/src/api/entities_api/services/user_service.py` | Hard-required `storage_system == "samba"` (`409` for `s3`) | Supports `local`, `s3` (with versioned purge option), and `samba`; `409` for unknown |
| Purge daemons | `apps/core/src/api/entities_api/daemons/purge_expired_files.py`, `purge_soft_deleted_files.py` | Direct `Path(SHARED_PATH).unlink()` | Routes through `remove_storage_replicas` |
| Training dataset prep & download | `apps/core/src/api/training/services/dataset_service.py`, `apps/core/src/api/training/worker.py` | Direct `SambaClient` | Dispatches dataset reads via `get_storage_backend(storage_system)` |
| App startup & health | `apps/core/src/api/entities_api/app.py`, `routers/routers.py` | No storage check | Startup config validation (fails fast, no fallback); `GET /v1/health?check_storage=true` |

### Already decoupled / ephemeral working storage
- **Sandbox execution workspaces:** Ephemeral local disk under account/run hash; durable outputs published over HTTP to `/v1/internal/sandbox/artifacts` and `/v1/internal/sandbox/execution-artifacts`.
- **Portal & SDK:** HTTP `/v1/...` only (no direct share/S3 access).
- **Legacy router:** the unmounted `apps/core/src/api/entities_api/routers/samba_router.py` was removed on 2026-12-26 (001 T044).

### Deferred (Phase 2 follow-up)
- **Training LoRA adapter directories:** `models/{ftm_id}` written directly to `SHARED_PATH` by `apps/core/src/api/training/worker.py` and read directly as a filesystem directory by `apps/core/src/api/training/inference_worker.py` (`disk_preflight.py` checks `SHARED_PATH`).

## Configuration Contract

| Variable | Default | Notes |
|---|---|---|
| `STORAGE_BACKEND` | `local` | `local`, `s3`, or legacy `samba`. Invalid values fail startup; never silently falls back to `local`. |
| `STORAGE_LOCAL_ROOT` | `SHARED_PATH` or `./shared_data` | Root directory for `local` backend. |
| `STORAGE_S3_BUCKET` | required when `s3` | Deployment-specific bucket name. |
| `STORAGE_S3_PREFIX` | `""` | Optional key namespace (normalized, traversal-free). |
| `STORAGE_S3_REGION` | required when `s3` | AWS region. |
| `STORAGE_S3_ENDPOINT_URL` | optional | S3-compatible endpoint; HTTPS enforced unless `STORAGE_S3_ALLOW_INSECURE_ENDPOINT=true`. |
| `STORAGE_S3_HARD_DELETE_VERSIONS` | unset | When `true`, `delete()` removes all object versions and delete markers. Unset, only an account erasure does ([002](../002-identity-access/spec.md), INV-IAM-17). When `false`, nothing does. |

No AWS credentials, access keys, or secret keys are accepted in application settings; production uses the standard workload IAM credential chain.

## POSIX vs. S3 Semantics

- **Atomic publish (`local`):** write to a temp file in the destination directory, `fsync()`, then `os.replace()` (and clean up temp file on failure).
- **Atomic download staging:** `download_to_path()` writes to a temp file in the target directory, `fsync()`, then `os.replace()`.
- **No multipart ETag hashing:** Integrity uses streaming SHA-256 (`pd-sha256` user metadata + S3 `ChecksumSHA256` where applicable). Migration/reconciliation computes full SHA-256 on both source and target.
- **No silent fallback or cross-tenant keys:** `normalize_storage_key()` rejects traversal, wildcards, control chars, backslashes, and absolute paths. Authorization and tenant ownership stay strictly DB-enforced via `File.user_id` before any storage access (`INV-IAM-08`, `INV-KNW-01`, `INV-KNW-02`).
- **Ambiguous write/commit outcomes:** `FileService.upload_file()` deletes newly uploaded bytes only when upload succeeded and DB commit was not attempted. If `db.commit()` raises ambiguously, bytes are preserved for reconciliation rather than risking dangling DB rows.
- **Versioned erasure:** Bucket versioning protects against accidental loss; lifecycle expires noncurrent versions and aborts incomplete multipart uploads. An account erasure removes every version of the files the account still has, unless `STORAGE_S3_HARD_DELETE_VERSIONS=false`; versions of files deleted before it go when the lifecycle rule removes them (GAP-223). `STORAGE_S3_HARD_DELETE_VERSIONS=true` removes all versions at every deletion.

## Migration & Rollback Runbook

1. **Inventory live Samba share** (read-only): record file counts, total bytes, and DB `file_storage` rows where `storage_system = 'samba'`.
2. **Provision S3 + IAM** using `apps/core/deploy/storage-s3/` Terraform templates.
3. **Dry-run migration:**
   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --dry-run \
     --manifest-out migration-dryrun.jsonl
   ```
4. **Canary copy & verify** (no source deletion, no DB flip yet):
   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --limit 25 \
     --manifest-out migration-canary.jsonl
   ```
5. **Cutover window (approved):** pause/drain uploads (or run final delta pass), copy remaining objects with `--update-db`, then run `--verify-only` to confirm 100% count, size, and SHA-256 parity.
6. **Switch active backend:** set `STORAGE_BACKEND=s3` (+ bucket/region/prefix) across API, ingestion, purge daemons, and training workers; restart and check `GET /v1/health?check_storage=true`.
7. **Rollback protection:** keep the legacy Samba share mounted/read-only during the rollback window. Before reverting `STORAGE_BACKEND` or flipping rows back with `--rollback-manifest`, reconcile any new `storage_system='s3'` rows created after cutover so no data is stranded (zero split-brain).
8. **Retirement:** only remove the Samba share after explicit operator approval and recorded verification evidence.
