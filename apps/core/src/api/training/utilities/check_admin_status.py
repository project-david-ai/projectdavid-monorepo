# src/api/training/utilities/check_admin_status.py
from projectdavid_orm.projectdavid_orm.models import User
from sqlalchemy.orm import Session


def _is_admin(user_id: str, db: Session) -> bool:
    """Return True if the user exists and has is_admin=True.

    A copy of the main API's (``src/api/entities_api/utilities``): the training image ships
    without that package.
    """
    user = db.query(User).filter(User.id == user_id).first()
    return bool(user and user.is_admin)
