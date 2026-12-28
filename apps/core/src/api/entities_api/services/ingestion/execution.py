"""One claimed ingestion operation. Not an active worker or public endpoint."""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .embeddings import BATCH_SIZE, VECTOR_SIZE
from .parse_process import parse_apart
from .processor import source_suffix


def download_source(lifecycle, claim, destination):
    """Resolve the trusted storage locator under the existing tenant fence."""
    from projectdavid_orm import File, FileStorage
    from projectdavid_services.storage import (
        SUPPORTED_STORAGE_BACKENDS,
        get_storage_backend,
    )
    from sqlalchemy import select
    from sqlalchemy.orm import object_session

    with lifecycle.fence(claim) as row:
        db = object_session(row)
        source = db.get(File, claim.source_file_id)
        storage = db.execute(
            select(FileStorage).where(
                FileStorage.file_id == claim.source_file_id,
                FileStorage.is_primary.is_(True),
                FileStorage.storage_system.in_(SUPPORTED_STORAGE_BACKENDS),
            )
        ).scalar_one_or_none()
        if storage is None or not storage.storage_path:
            raise ValueError("Primary document storage unavailable.")
        remote_path = storage.storage_path
        storage_system = storage.storage_system
        expected_bytes = source.bytes
    backend = get_storage_backend(storage_system)
    try:
        backend.download_to_path(remote_path, str(destination))
    finally:
        backend.close()
    if destination.stat().st_size != expected_bytes:
        raise ValueError("Downloaded document size mismatch.")
    lifecycle.heartbeat(claim)


@dataclass
class ExecutionDrain:
    """Positive local cleanup evidence; uncertainty is never auto-cleared."""

    local_clean: bool = False
    remote_uncertain: bool = False

    @property
    def confirmed(self):
        return self.local_clean and not self.remote_uncertain


def execute_claim(
    lifecycle, claim, runtime, writer, *, downloader=download_source, drain=None
):
    """Process a claim; caller handles failures, retries and worker drain."""
    if drain is None:
        drain = ExecutionDrain()
    drain.local_clean = True  # No workspace exists yet.
    if runtime.identity != claim.embedding_model:
        raise ValueError("Embedding identity mismatch.")
    suffix = source_suffix(claim.filename)
    count = 0
    shadow = os.environ.get("VECTOR_INVENTORY_SHADOW") == "1"
    logical_bytes = 0
    fingerprint = hashlib.sha256()
    drain.local_clean = False
    workspace = TemporaryDirectory(prefix="pd-ingest-")
    try:
        destination = Path(workspace.name) / ("document" + suffix)
        lifecycle.heartbeat(claim)
        # Reading the source writes nothing outside this process, so a read that fails or is
        # refused leaves nothing that could still write and no record for erasure to wait for.
        downloader(lifecycle, claim, destination)
        batch = []

        def flush():
            nonlocal count, logical_bytes
            lifecycle.heartbeat(claim)
            vectors = runtime.encode([chunk.text for chunk in batch])
            with lifecycle.fence(claim):
                drain.remote_uncertain = True
                writer.write(claim, count, batch, vectors)
                drain.remote_uncertain = False
            if shadow:
                for chunk in batch:
                    encoded = chunk.text.encode("utf-8")
                    logical_bytes += len(encoded) + VECTOR_SIZE * 4
                    fingerprint.update(len(encoded).to_bytes(8, "big"))
                    fingerprint.update(encoded)
            count += len(batch)
            batch.clear()

        for chunk in parse_apart(
            destination, runtime.fits, beat=lambda: lifecycle.heartbeat(claim)
        ):
            batch.append(chunk)
            if len(batch) == BATCH_SIZE:
                flush()
        if batch:
            flush()
    finally:
        workspace.cleanup()
        drain.local_clean = True
    # Delete local source bytes before publishing completion.
    if shadow:
        lifecycle.complete(
            claim,
            count,
            writer.count,
            evidence=(logical_bytes, fingerprint.hexdigest()),
        )
    else:
        lifecycle.complete(claim, count, writer.count)
    return count
