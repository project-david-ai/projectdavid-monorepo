"""What one tenant's training may cost the shared service (spec 010 FR-011, INV-TRN-08).

Each bound has a default that an operator may change in the training API's environment.
"""

import os

from projectdavid_orm.projectdavid_orm.models import User
from sqlalchemy.orm import Session

# A dataset file, checked before it is registered and before it is read whole.
MAX_DATASET_BYTES = int(os.getenv("TRAINING_MAX_DATASET_BYTES", "104857600"))
MAX_DATASET_RECORDS = int(os.getenv("TRAINING_MAX_DATASET_RECORDS", "500000"))
# What one owner holds at once: jobs that have not ended, and preparations that run.
MAX_UNFINISHED_JOBS = int(os.getenv("TRAINING_MAX_UNFINISHED_JOBS", "10"))
MAX_PREPARATIONS = int(os.getenv("TRAINING_MAX_PREPARATIONS", "2"))
# Preparations that read and split at once, whoever owns them: each holds a dataset in memory.
MAX_CONCURRENT_SPLITS = 2
# The largest page a list answers with.
MAX_PAGE = 200


def lock_owner(db: Session, user_id: str) -> None:
    """Hold the owner's row until the transaction ends, so that two requests of one owner
    cannot both pass a count."""
    db.query(User.id).filter(User.id == user_id).with_for_update().first()
