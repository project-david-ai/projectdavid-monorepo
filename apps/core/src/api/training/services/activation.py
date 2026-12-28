"""One deployment holds the GPU at a time (spec 010 FR-009, INV-TRN-10).

Activations are serialised by the base models' rows: every activation names a base model, so
there is always a row to hold, and whoever holds them reads the deployments as they are.
"""

from projectdavid_common.schemas.enums import StatusEnum
from sqlalchemy.orm import Session

from src.api.training.models.models import BaseModel, InferenceDeployment

BLOCKING = (StatusEnum.pending, StatusEnum.active, StatusEnum.cancelling)


def blocking_deployments(db: Session) -> list:
    """The deployments that hold the GPU, with every other activation held back until the
    caller commits or rolls back."""
    db.query(BaseModel.id).order_by(BaseModel.id).with_for_update().all()
    return (
        db.query(InferenceDeployment)
        .filter(InferenceDeployment.status.in_(BLOCKING))
        .with_for_update()
        .all()
    )
