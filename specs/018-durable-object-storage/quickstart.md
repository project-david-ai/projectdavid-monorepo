# Quickstart: durable object storage

## The proofs (seconds, no network, no cloud)

```bash
cd packages/services && python -m pytest tests/test_storage_backends.py tests/test_file_upload_transaction.py
cd apps/core && python -m pytest tests/unit/test_migrate_storage.py tests/unit/test_user_erasure_storage.py tests/unit/test_managed_vision_storage.py
cd packages/platform && python -m pytest tests/test_runtime_storage.py
cd tests/invariants && python -m pytest test_knowledge.py test_workload_identity.py -k "purge or erasure or upload or storage"
```

## Which backend is in use, and does it answer

```bash
curl -s "$CORE_URL/v1/health?check_storage=true"      # {"backend": "local", "storage": true, ...} or 503
```

## Moving the files to another backend

The program runs in the API's image, which reaches both places. It never deletes a source. Without
`--execute` it copies nothing. The example moves a share's files to S3; the other direction and
`local` work the same way (`--source-local-root` names a directory other than the one in use).

1. **Prepare the target.** `apps/core/deploy/storage-s3/` makes a bucket and a policy. Give the API's
   process its settings (`STORAGE_S3_BUCKET`, `STORAGE_S3_REGION`, `STORAGE_S3_PREFIX`) and rights; keep
   `STORAGE_BACKEND` as it is.
2. **See what there is.** Every file is read once; a source that is missing shows here (exit status 1).

   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --manifest-out dry-run.jsonl
   ```

3. **Copy a few, then all.** Records do not change yet, so nothing that runs notices.

   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --execute --limit 25 --manifest-out canary.jsonl
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --execute --manifest-out copy.jsonl
   ```

4. **Verify, before any record changes.** `verified` must be `total`. The program looks at the records
   that still name the source, so after step 6 it would find none and report nothing wrong.

   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --verify-only
   ```

5. **Change where new files go.** Set `STORAGE_BACKEND=s3` for the API, the ingestion worker, the purge
   programs and the training services, and restart them. Old files are still read from the share.
   Check the health route.
6. **Move the records.** This also copies the files that arrived between steps 3 and 5. Each record
   changes only after its copy was read back. Keep the manifest.

   ```bash
   python -m src.api.entities_api.cli.migrate_storage \
     --source-backend samba --target-backend s3 --execute --update-db --manifest-out moved.jsonl
   ```

   Run step 2 again: a `total` of 0 means that no record names the share any more.

**The way back.** Set `STORAGE_BACKEND` back first, so that new files go to the share again. Then the
same program with the two backends exchanged copies every file back and moves its record:

```bash
python -m src.api.entities_api.cli.migrate_storage \
  --source-backend s3 --target-backend samba --execute --update-db --manifest-out back.jsonl
```

Where no file was written to S3 since step 5, the manifest of step 6 restores the records without
copying, because the share still holds the files. Without `--execute` it only checks; it exits with 1
and counts them (`target_only_rows`) where files exist in S3 alone.

```bash
python -m src.api.entities_api.cli.migrate_storage \
  --source-backend samba --target-backend s3 --rollback-manifest moved.jsonl --execute
```

**Remove the share** only when no record names it, no way back is wanted, and a backup of it exists.

## What was run on 2026-12-30

The tests above. Steps 2 to 6 and both ways back, against a throwaway database with two directories
standing for the share and the bucket: each did what it says here. Two things that the runbook had
wrong showed on the way: a copy without `--execute` copies nothing, and `--verify-only` after
`--update-db` reports a total of 0 with exit status 0. `--source-local-root` was ignored; that is
repaired (T010). No bucket was used.
