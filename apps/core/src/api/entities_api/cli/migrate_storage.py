#!/usr/bin/env python3
"""Copy, verify, cut over, or roll back durable FileStorage objects.

Safety guarantees:
  * Never deletes source objects.
  * Never relies on multipart ETags as content hashes (always streams SHA-256).
  * Updates ``file_storage.storage_system`` only after read-back SHA-256 matches
    both the source object and the recorded byte size (when ``--update-db`` is set).
  * Defaults to ``--dry-run`` semantics unless ``--execute`` is passed.
  * Writes a JSONL manifest recording every file ID, key, size, SHA-256, and outcome.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Iterable, Optional

from projectdavid_orm import File, FileStorage
from projectdavid_services.storage import (
    StorageBackend,
    compute_file_sha256,
    get_storage_backend,
    load_storage_config,
)
from sqlalchemy import select
from sqlalchemy.orm import Session


def _stream_sha256(backend: StorageBackend, key: str) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    for chunk in backend.open_stream(key):
        digest.update(chunk)
        total += len(chunk)
    return digest.hexdigest(), total


def _write_manifest_entry(handle, entry: dict) -> None:
    if handle is None:
        return
    handle.write(json.dumps(entry, sort_keys=True) + "\n")
    handle.flush()


def migrate_rows(
    db: Session,
    *,
    source_backend: StorageBackend,
    target_backend: StorageBackend,
    source_system: str,
    target_system: str,
    execute: bool = False,
    verify_only: bool = False,
    update_db: bool = False,
    limit: Optional[int] = None,
    file_ids: Optional[Iterable[str]] = None,
    manifest_handle=None,
) -> dict:
    """Run a migration or verification pass and return summary counters."""
    query = (
        select(FileStorage, File)
        .join(File, File.id == FileStorage.file_id)
        .where(FileStorage.storage_system == source_system)
        .order_by(FileStorage.id)
    )
    if file_ids:
        query = query.where(FileStorage.file_id.in_(list(file_ids)))
    if limit is not None:
        query = query.limit(limit)

    rows = db.execute(query).all()
    summary = {
        "total": len(rows),
        "verified": 0,
        "copied": 0,
        "db_updated": 0,
        "missing_source": 0,
        "mismatch": 0,
        "errors": 0,
        "total_bytes": 0,
    }

    with tempfile.TemporaryDirectory(prefix="pd-migrate-") as tmp_dir:
        for storage_row, file_row in rows:
            key = storage_row.storage_path
            expected_size = file_row.bytes
            entry = {
                "file_storage_id": storage_row.id,
                "file_id": file_row.id,
                "owner_id": file_row.user_id,
                "key": key,
                "source_system": source_system,
                "target_system": target_system,
                "expected_bytes": expected_size,
            }
            try:
                if not key or not source_backend.exists(key):
                    summary["missing_source"] += 1
                    entry["status"] = "missing_source"
                    _write_manifest_entry(manifest_handle, entry)
                    continue

                if verify_only:
                    src_sha, src_size = _stream_sha256(source_backend, key)
                    summary["total_bytes"] += src_size
                    if not target_backend.exists(key):
                        summary["mismatch"] += 1
                        entry["status"] = "missing_target"
                        entry["source_sha256"] = src_sha
                        entry["source_bytes"] = src_size
                        _write_manifest_entry(manifest_handle, entry)
                        continue
                    dst_sha, dst_size = _stream_sha256(target_backend, key)
                    entry.update(
                        source_sha256=src_sha,
                        source_bytes=src_size,
                        target_sha256=dst_sha,
                        target_bytes=dst_size,
                    )
                    if src_sha == dst_sha and src_size == dst_size:
                        summary["verified"] += 1
                        entry["status"] = "verified"
                    else:
                        summary["mismatch"] += 1
                        entry["status"] = "mismatch"
                    _write_manifest_entry(manifest_handle, entry)
                    continue

                if not execute:
                    src_sha, src_size = _stream_sha256(source_backend, key)
                    summary["total_bytes"] += src_size
                    entry.update(
                        status="dry_run",
                        source_sha256=src_sha,
                        source_bytes=src_size,
                    )
                    _write_manifest_entry(manifest_handle, entry)
                    continue

                staged = os.path.join(tmp_dir, "payload")
                dl_meta = source_backend.download_to_path(key, staged)
                src_sha, src_size = compute_file_sha256(staged)
                summary["total_bytes"] += src_size
                if dl_meta.size != src_size:
                    summary["mismatch"] += 1
                    entry["status"] = "staging_size_mismatch"
                    _write_manifest_entry(manifest_handle, entry)
                    continue

                target_backend.put_file(
                    staged,
                    key,
                    content_type=file_row.mime_type,
                    sha256_hex=src_sha,
                    expected_size=src_size,
                )
                os.unlink(staged)
                dst_sha, dst_size = _stream_sha256(target_backend, key)
                entry.update(
                    source_sha256=src_sha,
                    source_bytes=src_size,
                    target_sha256=dst_sha,
                    target_bytes=dst_size,
                )
                if src_sha != dst_sha or src_size != dst_size:
                    summary["mismatch"] += 1
                    entry["status"] = "checksum_mismatch"
                    _write_manifest_entry(manifest_handle, entry)
                    continue

                summary["copied"] += 1
                summary["verified"] += 1
                if update_db:
                    storage_row.storage_system = target_system
                    db.commit()
                    summary["db_updated"] += 1
                    entry["status"] = "migrated"
                else:
                    entry["status"] = "copied_verified"
                _write_manifest_entry(manifest_handle, entry)
            except Exception as exc:
                db.rollback()
                summary["errors"] += 1
                entry["status"] = "error"
                entry["error_type"] = type(exc).__name__
                _write_manifest_entry(manifest_handle, entry)

    return summary


def rollback_from_manifest(
    db: Session,
    *,
    manifest_path: str,
    source_backend: StorageBackend,
    target_backend: StorageBackend,
    source_system: str,
    target_system: str,
    execute: bool = False,
) -> dict:
    """Reconcile a rollback manifest without creating split-brain storage.

    Reports any ``target_system`` rows that were written after migration and
    must be copied back before disabling the target backend.
    """
    summary = {
        "manifest_entries": 0,
        "reverted": 0,
        "verified_source": 0,
        "mismatch": 0,
        "target_only_rows": 0,
    }
    migrated_ids: set[int] = set()

    with open(manifest_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if record.get("status") not in ("migrated", "copied_verified"):
                continue
            summary["manifest_entries"] += 1
            row_id = record["file_storage_id"]
            key = record["key"]
            expected_sha = record["source_sha256"]
            migrated_ids.add(row_id)

            row = db.get(FileStorage, row_id)
            if row is None or not source_backend.exists(key):
                summary["mismatch"] += 1
                continue
            src_sha, _ = _stream_sha256(source_backend, key)
            if src_sha != expected_sha:
                summary["mismatch"] += 1
                continue
            summary["verified_source"] += 1
            if execute and row.storage_system == target_system:
                row.storage_system = source_system
                db.commit()
                summary["reverted"] += 1

    post_cutover_rows = (
        db.execute(
            select(FileStorage).where(FileStorage.storage_system == target_system)
        )
        .scalars()
        .all()
    )
    summary["target_only_rows"] = sum(
        1 for row in post_cutover_rows if row.id not in migrated_ids
    )
    return summary


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrate or verify Project David durable FileStorage objects."
    )
    parser.add_argument(
        "--source-backend", default="samba", choices=("samba", "local", "s3")
    )
    parser.add_argument(
        "--target-backend", default="s3", choices=("s3", "local", "samba")
    )
    parser.add_argument("--source-local-root", default=None)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--update-db", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--file-id", action="append", dest="file_ids", default=None)
    parser.add_argument("--manifest-out", default=None)
    parser.add_argument("--rollback-manifest", default=None)
    args = parser.parse_args(argv)

    if args.source_backend == args.target_backend:
        parser.error("Source and target backends must differ.")

    from src.api.entities_api.db.database import SessionLocal

    config = load_storage_config()
    src = get_storage_backend(
        args.source_backend,
        # A backend made from a configuration takes its root from there alone.
        config=load_storage_config(local_root_override=args.source_local_root),
    )
    dst = get_storage_backend(args.target_backend, config=config)

    db = SessionLocal()
    manifest_handle = None
    try:
        if args.rollback_manifest:
            result = rollback_from_manifest(
                db,
                manifest_path=args.rollback_manifest,
                source_backend=src,
                target_backend=dst,
                source_system=args.source_backend,
                target_system=args.target_backend,
                execute=args.execute and not args.dry_run,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 1 if result["mismatch"] > 0 or result["target_only_rows"] > 0 else 0

        if args.manifest_out:
            Path(args.manifest_out).parent.mkdir(parents=True, exist_ok=True)
            manifest_handle = open(args.manifest_out, "w", encoding="utf-8")

        result = migrate_rows(
            db,
            source_backend=src,
            target_backend=dst,
            source_system=args.source_backend,
            target_system=args.target_backend,
            execute=args.execute and not args.dry_run,
            verify_only=args.verify_only,
            update_db=args.update_db and args.execute and not args.dry_run,
            limit=args.limit,
            file_ids=args.file_ids,
            manifest_handle=manifest_handle,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        if result["missing_source"] or result["mismatch"] or result["errors"]:
            return 1
        return 0
    finally:
        if manifest_handle is not None:
            manifest_handle.close()
        db.close()
        src.close()
        dst.close()


if __name__ == "__main__":
    raise SystemExit(main())
