# src/api/training/services/dataset_service.py
import asyncio
import json
import os
import time
from typing import List, Optional

from fastapi import HTTPException
from projectdavid_common import UtilsInterface
from projectdavid_common.schemas.enums import StatusEnum
from projectdavid_common.utilities.identifier_service import IdentifierService
from projectdavid_orm.projectdavid_orm.models import File as FileModel
from projectdavid_orm.projectdavid_orm.models import FileStorage
from sqlalchemy.orm import Session

from src.api.training.models.models import Dataset, TrainingJob
from src.api.training.services import limits
from src.api.training.services.file_service import SambaClient
from src.api.training.services.job_state import move
from src.api.training.services.liveness import Heartbeat
from src.api.training.services.safe_errors import (
    JOB_FAILED,
    SafeError,
    internal_error,
    public_text,
)

logging_utility = UtilsInterface.LoggingUtility()

SUPPORTED_FORMATS = {"chatml", "alpaca", "sharegpt", "jsonl"}
BLOCKING_JOB_STATUSES = (
    StatusEnum.queued,
    StatusEnum.in_progress,
    StatusEnum.cancelling,
)


# ---------------------------------------------------------------------------
# Module-level privates (stateless helpers)
# ---------------------------------------------------------------------------


def _get_samba_client() -> SambaClient:
    """Instantiate a Samba client for background prep (download from share)."""
    return SambaClient(
        server=os.getenv("SMBCLIENT_SERVER", "samba"),
        share=os.getenv("SMBCLIENT_SHARE", "cosmic_share"),
        username=os.getenv("SMBCLIENT_USERNAME", "samba_user"),
        password=os.getenv("SMBCLIENT_PASSWORD"),
    )


def _split_and_validate(
    file_bytes: bytes,
    fmt: str,
    eval_ratio: float = 0.1,
) -> tuple[int, int]:
    """
    Validate file is well-formed for the given format.
    Returns (train_samples, eval_samples). Raises SafeError (words for the dataset's owner)
    on malformed input. One record is held at a time.
    """
    try:
        text = file_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SafeError("Dataset file is not valid UTF-8 text.") from exc

    required = {
        "chatml": "messages",
        "alpaca": "instruction",
        "sharegpt": "conversations",
    }.get(fmt)
    total = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        total += 1
        if total > limits.MAX_DATASET_RECORDS:
            raise SafeError(
                f"A dataset may hold at most {limits.MAX_DATASET_RECORDS} records."
            )
        try:
            record = json.loads(line)
        except json.JSONDecodeError as e:
            raise SafeError(f"Line {total} is not valid JSON: {e}")
        if required and required not in record:
            raise SafeError(f"{fmt} record {total} missing '{required}' field.")

    if not total:
        raise SafeError("Dataset file is empty.")

    eval_samples = max(1, int(total * eval_ratio))
    train_samples = total - eval_samples
    return train_samples, eval_samples


def _too_large(size: Optional[int]) -> Optional[str]:
    """What the owner of a dataset file larger than a preparation reads is told, else None
    (INV-TRN-08)."""
    if size is None or size <= limits.MAX_DATASET_BYTES:
        return None
    return f"A dataset file may be at most {limits.MAX_DATASET_BYTES} bytes."


# ---------------------------------------------------------------------------
# A dataset's file (INV-TRN-04)
# ---------------------------------------------------------------------------


def owned_file(db: Session, file_id: str, user_id: str) -> Optional[FileModel]:
    """The live file ``file_id`` of ``user_id``; None for a deleted one, one that does not exist
    and anyone else's, so the three cannot be told apart. A file is never shared."""
    return (
        db.query(FileModel)
        .filter(
            FileModel.id == file_id,
            FileModel.user_id == user_id,
            FileModel.deleted_at.is_(None),
        )
        .first()
    )


def dataset_storage(db: Session, file_id: str, user_id: str) -> Optional[FileStorage]:
    """Where the bytes of the dataset of ``user_id`` over ``file_id`` are: None unless that file
    is live and theirs. Preparation and the worker read a dataset's bytes through this alone, so
    a row that names another owner's file is refused."""
    if owned_file(db, file_id, user_id) is None:
        return None
    return db.query(FileStorage).filter(FileStorage.file_id == file_id).first()


# ---------------------------------------------------------------------------
# DatasetService
# ---------------------------------------------------------------------------


class DatasetService:
    """
    Service layer for dataset lifecycle: create, list, retrieve, prepare, delete.

    Delete supports two modes:
      - soft (default): sets deleted_at and flips status to StatusEnum.deleted.
        DB rows preserved. Listed queries exclude it.
      - hard (hard=True): soft-delete + cascade remove of File + FileStorage
        DB rows. Physical bytes on Samba are reaped later by the existing
        purge daemons (purge_expired_files, purge_soft_deleted_files).

    Both modes share race guards:
      - Refuse if dataset is mid-preparation (status=processing)
      - Refuse if dataset is referenced by any non-terminal training job
        (queued, in_progress, cancelling)
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def create(
        self,
        user_id: str,
        name: str,
        fmt: str,
        file_id: str,
        description: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> Dataset:
        if fmt not in SUPPORTED_FORMATS:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported format '{fmt}'. Must be one of: {sorted(SUPPORTED_FORMATS)}",
            )

        source = owned_file(self.db, file_id, user_id)
        if source is None:
            raise HTTPException(status_code=404, detail="File not found.")
        if _too_large(source.bytes):
            raise HTTPException(status_code=413, detail=_too_large(source.bytes))

        dataset_id = IdentifierService.generate_prefixed_id("ds")
        now = int(time.time())

        dataset = Dataset(
            id=dataset_id,
            user_id=user_id,
            name=name,
            description=description,
            format=fmt,
            file_id=file_id,
            storage_path=None,
            status=StatusEnum.pending,
            created_at=now,
            updated_at=now,
        )

        try:
            self.db.add(dataset)
            self.db.commit()
            self.db.refresh(dataset)
            logging_utility.info(
                "Dataset %s registered — file_id=%s user=%s",
                dataset_id,
                file_id,
                user_id,
            )
        except Exception as e:
            self.db.rollback()
            raise internal_error(
                f"Registering dataset {dataset_id}", e, detail="Database error."
            ) from e

        return dataset

    def get(self, dataset_id: str, user_id: str) -> Dataset:
        dataset = (
            self.db.query(Dataset)
            .filter(
                Dataset.id == dataset_id,
                Dataset.user_id == user_id,
                Dataset.deleted_at.is_(None),
            )
            .first()
        )
        if not dataset:
            raise HTTPException(
                status_code=404, detail=f"Dataset '{dataset_id}' not found."
            )
        return dataset

    def list(
        self,
        user_id: str,
        status: Optional[StatusEnum] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dataset]:
        query = self._listed(user_id, status)
        return (
            query.order_by(Dataset.created_at.desc()).offset(offset).limit(limit).all()
        )

    def count(self, user_id: str, status: Optional[StatusEnum] = None) -> int:
        """How many datasets of the owner a list with ``status`` pages through."""
        return self._listed(user_id, status).count()

    def _listed(self, user_id: str, status: Optional[StatusEnum]):
        query = self.db.query(Dataset).filter(
            Dataset.user_id == user_id,
            Dataset.deleted_at.is_(None),
        )
        if status:
            query = query.filter(Dataset.status == status)
        return query

    # ------------------------------------------------------------------
    # Delete — soft + hard
    # ------------------------------------------------------------------

    def delete(
        self,
        dataset_id: str,
        user_id: str,
        hard: bool = False,
    ) -> dict:
        """
        Delete a dataset. Default is soft-delete; hard=True cascades to File
        and FileStorage DB rows. Physical bytes are reaped by purge daemons.

        Race guards (applied to both modes):
          - 409 if dataset is mid-preparation
          - 409 if referenced by any non-terminal training job
        """
        dataset = self.get(dataset_id, user_id)
        self._assert_deletable(dataset)

        if not hard:
            return self._soft_delete(dataset, user_id)
        return self._hard_delete(dataset, user_id)

    def _assert_deletable(self, dataset: Dataset) -> None:
        """Apply race guards. Raises HTTPException(409) on violation."""
        if dataset.status == StatusEnum.processing:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Dataset '{dataset.id}' is currently being prepared. "
                    f"Wait for preparation to complete before deleting."
                ),
            )

        active_jobs = (
            self.db.query(TrainingJob.id, TrainingJob.status)
            .filter(
                TrainingJob.dataset_id == dataset.id,
                TrainingJob.status.in_(BLOCKING_JOB_STATUSES),
                TrainingJob.deleted_at.is_(None),
            )
            .all()
        )
        if active_jobs:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": f"Dataset '{dataset.id}' is in use by active training jobs.",
                    "blocking_jobs": [
                        {"job_id": job_id, "status": str(status)}
                        for job_id, status in active_jobs
                    ],
                    "hint": "Cancel or wait for these jobs before deleting the dataset.",
                },
            )

    def _soft_delete(self, dataset: Dataset, user_id: str) -> dict:
        now = int(time.time())
        dataset.deleted_at = now
        dataset.status = StatusEnum.deleted
        dataset.updated_at = now
        try:
            self.db.commit()
            logging_utility.info(
                "Dataset %s soft-deleted by user %s", dataset.id, user_id
            )
        except Exception as e:
            self.db.rollback()
            raise internal_error(
                f"Soft-deleting dataset {dataset.id}", e, detail="Database error."
            ) from e
        return {"deleted": True, "dataset_id": dataset.id}

    def _hard_delete(self, dataset: Dataset, user_id: str) -> dict:
        """
        Cascade hard-delete: Dataset row, FileStorage rows, File row.
        Physical bytes on Samba are reaped later by purge_soft_deleted_files
        once the File row's deleted_at passes the retention window.

        For immediate hard-delete semantics, we mark the File as deleted
        (sets deleted_at on the File row), which the purge daemon sweeps.
        """
        dataset_id = dataset.id
        file_id = dataset.file_id
        now = int(time.time())

        try:
            # Mark the backing File row as soft-deleted so the purge daemon
            # reaps the physical bytes on its next pass. Only the dataset owner's
            # own file: a row that names another's leaves it as it is.
            file_row = owned_file(self.db, file_id, dataset.user_id)
            if file_row:
                file_row.deleted_at = now

            # Hard-remove the Dataset row from the table — not a soft flip.
            self.db.delete(dataset)
            self.db.commit()
            logging_utility.info(
                "Dataset %s hard-deleted by user %s (file_id=%s, File marked for purge)",
                dataset_id,
                user_id,
                file_id,
            )
        except Exception as e:
            self.db.rollback()
            raise internal_error(
                f"Hard-deleting dataset {dataset_id}", e, detail="Database error."
            ) from e

        return {"deleted": True, "dataset_id": dataset_id, "hard": True}

    # ------------------------------------------------------------------
    # Prepare
    # ------------------------------------------------------------------

    def prepare(self, dataset_id: str, user_id: str) -> dict:
        """Trigger background preparation. Ownership is verified via self.get."""
        dataset = self.get(dataset_id, user_id)

        if dataset.status == StatusEnum.active:
            return {"status": "active", "dataset_id": dataset_id}

        # An owner's preparations are bounded (INV-TRN-08); the owner's row is held, so that two
        # requests cannot both pass the count.
        limits.lock_owner(self.db, user_id)
        running = (
            self.db.query(Dataset.id)
            .filter(Dataset.user_id == user_id, Dataset.status == StatusEnum.processing)
            .with_for_update()
            .all()
        )
        if len(running) >= limits.MAX_PREPARATIONS:
            self.db.rollback()
            raise HTTPException(
                status_code=429,
                detail=f"At most {limits.MAX_PREPARATIONS} datasets may be prepared at once.",
            )

        # Only one preparation at a time: it starts from a dataset that none is working on.
        try:
            started = move(
                self.db,
                Dataset,
                dataset_id,
                (StatusEnum.pending, StatusEnum.failed),
                StatusEnum.processing,
            )
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise internal_error(
                f"Starting the preparation of dataset {dataset_id}",
                e,
                detail="Database error.",
            ) from e
        if not started:
            return {"status": "processing", "dataset_id": dataset_id}
        self.db.refresh(dataset)

        task = asyncio.create_task(
            _run_preparation(dataset.id, dataset.file_id, dataset.format)
        )
        # Held until it ends, so that the running task is not collected.
        _PREPARATIONS.add(task)
        task.add_done_callback(_PREPARATIONS.discard)

        return {"status": "processing", "dataset_id": dataset_id}


_PREPARATIONS: set = set()
_SPLITS = asyncio.Semaphore(limits.MAX_CONCURRENT_SPLITS)


# ---------------------------------------------------------------------------
# Background prep coroutine
# ---------------------------------------------------------------------------
# Stays module-level: manages its own DB session lifecycle, not tied to a
# request-scoped DatasetService instance.


async def _run_preparation(
    dataset_id: str,
    file_id: str,
    fmt: str,
) -> None:
    """
    Background task: query shared DB for storage path, fetch from Samba,
    validate, compute splits.
    """
    from src.api.training.db.database import SessionLocal

    db_bg = SessionLocal()
    try:
        bg_dataset = db_bg.query(Dataset).filter(Dataset.id == dataset_id).first()
        if not bg_dataset:
            logging_utility.error("Background prep: dataset %s not found.", dataset_id)
            return
        config = dict(bg_dataset.config or {})

        try:
            # The bytes are read only for the file that the dataset names, live and its owner's.
            source = (
                owned_file(db_bg, file_id, bg_dataset.user_id)
                if bg_dataset.user_id and bg_dataset.file_id == file_id
                else None
            )
            if source is None:
                raise SafeError("Dataset source file is unavailable.")
            storage_record = dataset_storage(db_bg, file_id, bg_dataset.user_id)
            if not storage_record:
                raise SafeError(f"No storage record found for file_id {file_id}")

            refused = _too_large(source.bytes)
            if refused:
                raise SafeError(refused)

            logging_utility.info(
                "🚀 Internal Prep: Fetching %s from storage (%s)",
                storage_record.storage_path,
                storage_record.storage_system,
            )

            from projectdavid_services.storage import get_storage_backend

            backend = get_storage_backend(
                storage_record.storage_system,
                samba_client_factory=_get_samba_client,
            )
            loop = asyncio.get_event_loop()
            # The sweeper gives up a preparation that stops beating (INV-TRN-06).
            with Heartbeat(SessionLocal, Dataset, dataset_id, (StatusEnum.processing,)):
                async with _SPLITS:
                    try:
                        file_bytes = await loop.run_in_executor(
                            None, backend.get_bytes, storage_record.storage_path
                        )
                    finally:
                        backend.close()

                    refused = _too_large(len(file_bytes))
                    if refused:
                        raise SafeError(refused)
                    # Off the event loop, which also answers requests and renews the lease.
                    train_samples, eval_samples = await asyncio.to_thread(
                        _split_and_validate, file_bytes, fmt, 0.1
                    )
                    del file_bytes
            outcome = StatusEnum.active
            values = {"train_samples": train_samples, "eval_samples": eval_samples}
            logging_utility.info(
                "✅ Dataset %s prepared: %d train / %d eval samples",
                dataset_id,
                train_samples,
                eval_samples,
            )
        except Exception as e:
            logging_utility.error("❌ Dataset %s preparation failed: %s", dataset_id, e)
            db_bg.rollback()
            outcome = StatusEnum.failed
            values = {
                "config": {
                    **config,
                    "preparation_error": public_text(e, JOB_FAILED),
                }
            }

        # A preparation that was given up meanwhile writes nothing (INV-TRN-02).
        if move(
            db_bg, Dataset, dataset_id, (StatusEnum.processing,), outcome, **values
        ):
            db_bg.commit()
        else:
            db_bg.rollback()
    except Exception as e:
        logging_utility.error(
            "Failed to commit preparation result for %s: %s", dataset_id, e
        )
        db_bg.rollback()
    finally:
        db_bg.close()
