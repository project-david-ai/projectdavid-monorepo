# src/api/entities_api/services/orphaned_uploads.py
"""Bytes that an upload left behind (specs/008-knowledge, FR-008; constitution II).

The file service writes an object before it commits the File and file_storage rows, so a
process that stops between the two leaves bytes that no record names, which neither deletion
nor account erasure can find. Only keys in the form that the upload writes are looked at, so
nothing that another part of the platform stores is touched, and only those of an earlier
day, which no upload in flight still holds.
"""

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.api.entities_api.models.models import FileStorage

UPLOAD_KEY = re.compile(r"pd-up-(\d{8})-file_[A-Za-z0-9]+_[A-Za-z0-9._-]*")
BATCH = 500


def sweep_orphaned_uploads(db, backend, *, now=None, limit=BATCH, dry_run=False) -> int:
    """Remove at most ``limit`` upload objects that no file record names; return how many."""
    moment = now or datetime.now(timezone.utc)
    newest = (moment - timedelta(days=2)).strftime("%Y%m%d")  # over a day old
    keys = []
    for key in backend.list_keys(""):
        found = UPLOAD_KEY.fullmatch(key)
        if found and found.group(1) <= newest:
            keys.append(key)
    removed = 0
    for start in range(0, len(keys), BATCH):
        batch = keys[start : start + BATCH]
        kept = select(FileStorage.storage_path).where(
            FileStorage.storage_path.in_(batch)
        )
        named = set(db.scalars(kept))
        for key in batch:
            if key in named:
                continue
            if removed >= limit:
                return removed
            if not dry_run:
                backend.delete(key, missing_ok=True)
            removed += 1
    return removed
