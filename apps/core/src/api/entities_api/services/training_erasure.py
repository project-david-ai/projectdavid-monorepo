"""An account's training in its erasure (spec 010 FR-010, INV-TRN-07).

The quarantine stops it: queued jobs are cancelled, running ones asked to stop and the
deployments of the account's fine-tuned models taken down. Erasure waits until no worker and no
preparation is working for the account, removes the adapter directories and then the
deployments, models, jobs and datasets. The dataset files are the account's own files and go
with them.
"""

import logging
import os
import time

from fastapi import HTTPException
from projectdavid_common.schemas.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.models import (
    Dataset,
    FineTunedModel,
    InferenceDeployment,
    TrainingJob,
)
from sqlalchemy import delete, select, update

from src.api.entities_api.db.database import SessionLocal
from src.api.training.services.artifacts import remove_adapter
from src.api.training.services.liveness import STALE_AFTER_SECONDS

log = logging.getLogger(__name__)

# What is still being worked on: a job's worker or a preparation keeps the row's heartbeat.
_WORKING = (StatusEnum.in_progress, StatusEnum.cancelling)


def _owned_models(user_id: str):
    return select(FineTunedModel.id).where(FineTunedModel.user_id == user_id)


def stop_training(user_id: str) -> None:
    """Stop the account's training, as its quarantine does. Nothing is deleted, and a failure
    here stops neither the quarantine nor the erasure, which waits for the work anyway.
    """
    try:
        with SessionLocal() as db:
            now = int(time.time())
            for leaving, status in (
                (StatusEnum.queued, StatusEnum.cancelled),
                (StatusEnum.in_progress, StatusEnum.cancelling),
            ):
                db.execute(
                    update(TrainingJob)
                    .where(
                        TrainingJob.user_id == user_id, TrainingJob.status == leaving
                    )
                    .values(status=status, cancelled_at=now)
                )
            db.execute(
                update(InferenceDeployment)
                .where(
                    InferenceDeployment.fine_tuned_model_id.in_(_owned_models(user_id)),
                    InferenceDeployment.status.in_(
                        (StatusEnum.pending, StatusEnum.active)
                    ),
                )
                .values(status=StatusEnum.cancelling),
                execution_options={"synchronize_session": False},
            )
            db.commit()
    except Exception:
        log.warning("The training of an account under erasure was not stopped.")


def require_training_drain(db, user_id: str) -> None:
    """Refuse while a worker or a preparation is still working for the account. One that has
    stopped beating is over, as the sweeper of the training API decides it (INV-TRN-06).
    """
    alive = int(time.time()) - STALE_AFTER_SECONDS
    for model, statuses in (
        (TrainingJob, _WORKING),
        (Dataset, (StatusEnum.processing,)),
    ):
        if db.execute(
            select(model.id)
            .where(
                model.user_id == user_id,
                model.status.in_(statuses),
                model.updated_at >= alive,
            )
            .limit(1)
            .with_for_update()
        ).first():
            raise HTTPException(
                status_code=409,
                detail="Account deletion is pending training reconciliation.",
            )


def erase_training(db, user_id: str) -> None:
    """Remove the account's adapters and then its training rows, inside the erasure."""
    paths = set(
        db.scalars(
            select(TrainingJob.output_path).where(TrainingJob.user_id == user_id)
        )
    ) | set(
        db.scalars(
            select(FineTunedModel.storage_path).where(FineTunedModel.user_id == user_id)
        )
    )
    paths.discard(None)
    if paths:
        shared = os.getenv("SHARED_PATH", "")
        if not os.path.isdir(shared):
            raise HTTPException(
                status_code=409,
                detail="Account deletion is pending training reconciliation.",
            )
        try:
            for path in paths:
                remove_adapter(shared, path)
        except OSError:
            raise HTTPException(
                503, "Physical file erasure is incomplete; retry required."
            ) from None

    # A deployment without a row is an orphan that the inference worker removes.
    db.execute(
        delete(InferenceDeployment).where(
            InferenceDeployment.fine_tuned_model_id.in_(_owned_models(user_id))
        ),
        execution_options={"synchronize_session": False},
    )
    for model in (FineTunedModel, TrainingJob, Dataset):
        db.execute(delete(model).where(model.user_id == user_id))
