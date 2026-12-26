# src/api/training/services/job_state.py
"""Changes of the status of a training job and of a dataset's preparation (INV-TRN-02).

The API, the worker and the sweeper change the same rows. Each change is one conditional update
on the status that it leaves: a change that finds another status does nothing, and the one who
asked reads again. So a job that was cancelled is never completed, a finished job is never
rewritten, and a queue message that is delivered twice runs a job once.
"""

import time

from projectdavid_common.schemas.enums import StatusEnum
from sqlalchemy.orm import Session


def move(
    db: Session,
    model,
    row_id: str,
    leaving: tuple[StatusEnum, ...],
    status: StatusEnum,
    **values,
) -> bool:
    """Set ``status`` on the row of ``model`` if it has one of the ``leaving`` statuses; True
    when this call made the change. The caller commits."""
    values.setdefault("updated_at", int(time.time()))
    changed = (
        db.query(model)
        .filter(model.id == row_id, model.status.in_(leaving))
        .update({"status": status, **values}, synchronize_session=False)
    )
    return changed == 1
