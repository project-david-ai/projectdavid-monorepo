# src/api/training/services/liveness.py
"""Every job and every preparation reaches a final state, also when its process dies (INV-TRN-06).

A worker that runs a job and the API while it prepares a dataset touch the row's ``updated_at``
every ``HEARTBEAT_SECONDS``. The sweeper, which the training API runs every ``SWEEP_SECONDS``,
ends what has not been touched for ``STALE_AFTER_SECONDS``: a job in progress fails, a cancelling
one is cancelled, a preparation fails, and what the job had written is removed. The change is
conditional on the same age, so a heartbeat that arrives in between keeps the row, and a worker
that was wrongly given up cannot complete the job (INV-TRN-02). A queue message that was lost with
its worker is put back: a queued job without a message is queued again, and a message that is
delivered twice runs nothing twice.
"""

import json
import logging
import os
import threading
import time
from typing import Callable, Optional

from projectdavid_common.schemas.enums import StatusEnum
from sqlalchemy.orm import Session

from src.api.training.models.models import Dataset, TrainingJob
from src.api.training.services.artifacts import remove_adapter
from src.api.training.services.job_state import move

log = logging.getLogger(__name__)

QUEUE_NAME = "training_jobs"
HEARTBEAT_SECONDS = 30
STALE_AFTER_SECONDS = 300
SWEEP_SECONDS = 60
# A queued job is looked for in the queue only once it has waited this long.
QUEUE_GRACE_SECONDS = 60

STOPPED_JOB = "The training worker stopped before the job ended. Submit the job again."
STOPPED_PREPARATION = "The preparation was interrupted. Prepare the dataset again."


def beat(db: Session, model, row_id: str, statuses: tuple) -> bool:
    """Say that the row is being worked on; False once it has another status."""
    changed = (
        db.query(model)
        .filter(model.id == row_id, model.status.in_(statuses))
        .update({"updated_at": int(time.time())}, synchronize_session=False)
    )
    db.commit()
    return changed == 1


class Heartbeat:
    """Touches one row from a thread of its own while the work on it runs."""

    def __init__(
        self,
        sessions: Callable[[], Session],
        model,
        row_id: str,
        statuses: tuple,
    ) -> None:
        self._sessions = sessions
        self._beat = (model, row_id, statuses)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name=f"heartbeat_{row_id}"
        )

    def _run(self) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                with self._sessions() as db:
                    beat(db, *self._beat)
            except Exception as exc:
                log.warning("Heartbeat of %s failed: %s", self._beat[1], exc)

    def start(self) -> "Heartbeat":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def __enter__(self) -> "Heartbeat":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def queue_message(job: TrainingJob) -> str:
    return json.dumps(
        {"job_id": job.id, "user_id": job.user_id, "target_node": job.node_id}
    )


def _end_stopped_jobs(db: Session, cutoff: int, now: int, shared_root: str) -> list:
    ended = []
    stopped = (
        db.query(TrainingJob.id, TrainingJob.status, TrainingJob.output_path)
        .filter(
            TrainingJob.status.in_((StatusEnum.in_progress, StatusEnum.cancelling)),
            TrainingJob.updated_at < cutoff,
        )
        .all()
    )
    for job_id, status, output_path in stopped:
        if status == StatusEnum.in_progress:
            outcome = StatusEnum.failed
            values = {"failed_at": now, "last_error": STOPPED_JOB}
        else:
            outcome, values = StatusEnum.cancelled, {}
        changed = (
            db.query(TrainingJob)
            .filter(
                TrainingJob.id == job_id,
                TrainingJob.status == status,
                TrainingJob.updated_at < cutoff,
            )
            .update(
                {"status": outcome, "updated_at": now, **values},
                synchronize_session=False,
            )
        )
        db.commit()
        if not changed:
            continue
        ended.append(job_id)
        try:
            remove_adapter(shared_root, output_path)
        except OSError as exc:
            log.warning("Partial output of job %s was not removed: %s", job_id, exc)
            continue
        db.query(TrainingJob).filter(TrainingJob.id == job_id).update(
            {"output_path": None}, synchronize_session=False
        )
        db.commit()
    return ended


def _end_stopped_preparations(db: Session, cutoff: int) -> list:
    ended = []
    stopped = (
        db.query(Dataset)
        .filter(Dataset.status == StatusEnum.processing, Dataset.updated_at < cutoff)
        .all()
    )
    for dataset in stopped:
        dataset_id = dataset.id
        config = {**(dataset.config or {}), "preparation_error": STOPPED_PREPARATION}
        if move(
            db,
            Dataset,
            dataset_id,
            (StatusEnum.processing,),
            StatusEnum.failed,
            config=config,
        ):
            ended.append(dataset_id)
        db.commit()
    return ended


def _requeue_lost_jobs(db: Session, redis, now: int) -> list:
    waiting = (
        db.query(TrainingJob)
        .filter(
            TrainingJob.status == StatusEnum.queued,
            TrainingJob.deleted_at.is_(None),
            TrainingJob.updated_at < now - QUEUE_GRACE_SECONDS,
        )
        .all()
    )
    if not waiting:
        return []
    queued = set()
    for item in redis.lrange(QUEUE_NAME, 0, -1):
        try:
            queued.add(json.loads(item)["job_id"])
        except (ValueError, KeyError, TypeError):
            continue
    lost = [job for job in waiting if job.id not in queued]
    for job in lost:
        redis.lpush(QUEUE_NAME, queue_message(job))
    return [job.id for job in lost]


def sweep(
    db: Session, redis, *, now: Optional[int] = None, shared_root: Optional[str] = None
) -> dict:
    """One pass: end what stopped, and queue again what lost its message."""
    now = int(time.time()) if now is None else now
    cutoff = now - STALE_AFTER_SECONDS
    shared_root = shared_root or os.getenv("SHARED_PATH", "/mnt/training_data")
    ended_jobs = _end_stopped_jobs(db, cutoff, now, shared_root)
    ended_preparations = _end_stopped_preparations(db, cutoff)
    requeued = _requeue_lost_jobs(db, redis, now)
    for name, rows in (
        ("ended stopped jobs", ended_jobs),
        ("ended stopped preparations", ended_preparations),
        ("queued again", requeued),
    ):
        if rows:
            log.warning("Sweeper %s: %s", name, ", ".join(rows))
    return {
        "jobs": ended_jobs,
        "preparations": ended_preparations,
        "requeued": requeued,
    }
