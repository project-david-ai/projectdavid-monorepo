"""Training and serving context: the TrainingJob aggregate (job ownership and cancellation)."""

from __future__ import annotations

import time

import pytest
from projectdavid_orm.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.models import Dataset, TrainingJob
from src.api.training.services.training_service import TrainingService

from invariant_support import http_status


def _job(db, make, owner, status="queued", deleted=False):
    dataset = Dataset(
        id=f"ds_{time.time_ns()}",
        user_id=owner.id,
        name="data",
        format="jsonl",
        file_id="file_x",
        status=StatusEnum.active,
    )
    db.add(dataset)
    db.flush()
    job = TrainingJob(
        id=f"job_{time.time_ns()}",
        user_id=owner.id,
        dataset_id=dataset.id,
        base_model="base-model",
        framework="axolotl",
        status=StatusEnum(status),
        deleted_at=int(time.time()) if deleted else None,
    )
    db.add(job)
    db.commit()
    return job


@pytest.mark.invariant("INV-TRN-01")
def test_a_training_job_is_visible_and_cancellable_only_by_its_owner(db, make):
    owner, stranger = make.user(), make.user()
    job = _job(db, make, owner)
    deleted = _job(db, make, owner, deleted=True)
    service = TrainingService(db)

    # Foreign and deleted jobs look exactly like missing ones (no existence oracle).
    for job_id, user in (
        (job.id, stranger),
        (deleted.id, owner),
        ("job_missing", owner),
    ):
        assert http_status(service.get_training_job, job_id, user.id) == 404
        assert http_status(service.cancel_training_job, job_id, user.id) == 404
    assert service.list_training_jobs(stranger.id) == []
    assert [j.id for j in service.list_training_jobs(owner.id)] == [job.id]
    db.expire_all()
    assert db.get(TrainingJob, job.id).status == StatusEnum.queued


@pytest.mark.invariant("INV-TRN-02")
@pytest.mark.parametrize(
    "status, expected",
    [
        ("queued", "cancelled"),
        ("in_progress", "cancelling"),
        ("cancelling", "cancelling"),
        ("cancelled", "cancelled"),
        ("completed", "completed"),
        ("failed", "failed"),
    ],
)
def test_cancellation_never_rewrites_a_finished_job(db, make, status, expected):
    owner = make.user()
    job = _job(db, make, owner, status=status)
    answer = TrainingService(db).cancel_training_job(job.id, owner.id)
    db.expire_all()
    stored = db.get(TrainingJob, job.id)
    assert answer["status"] == expected and stored.status == StatusEnum(expected)
    if status in ("completed", "failed"):
        assert stored.cancelled_at is None
    again = TrainingService(db).cancel_training_job(job.id, owner.id)
    assert again["status"] == expected  # idempotent
