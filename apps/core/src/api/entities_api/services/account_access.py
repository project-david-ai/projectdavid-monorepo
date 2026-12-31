"""An administrator closes the access of an account and opens it again (spec 002, FR-022).

Closing touches nothing that the account owns. It turns off every key that the owner holds and
cancels the Runs that have not ended. The row of a key is read for every request, so the next one
is refused. The protected key of a Portal goes on working: nobody but the Portal holds it, which
refuses the person itself and reads with it what the account still owes. Core keeps no record of
the suspension: it answers which keys it turned off, and opening the account takes that list
again, so that a key which its owner revoked before or meanwhile stays revoked.

A signed link to a file is no key: whoever has one can fetch that file until the link ends, within
the 24 hours that a link lasts at most.
"""

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, or_, select, update

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.models.models import ApiKey, User

from .account_erasure import cancel_runs
from .erasure_state import COMPLETE, PENDING, erasure_state, require_mutable_user

#: What an account under each state of an erasure is called to an administrator.
_ERASURES = {PENDING: "deleting", COMPLETE: "deleted"}


def look(user_id: str) -> dict:
    """Whether Core has the account, which keys of its owner work and when one was last used."""
    with SessionLocal() as db:
        user = db.get(User, user_id)
        account = "administrator" if user is not None and user.is_admin else "present"
        return {
            "user_id": user_id,
            "account": _ERASURES.get(erasure_state(db, user_id))
            or ("unknown" if user is None else account),
            "keys": _working(db, user_id),
            "last_used_at": db.scalar(
                select(func.max(ApiKey.last_used_at)).where(ApiKey.user_id == user_id)
            ),
        }


def suspend(user_id: str) -> dict:
    """Turn off the account's keys and cancel its work; answers the keys that this call turned off."""
    with SessionLocal() as db:
        keys = _working(_changeable(db, user_id), user_id)
        _turn(db, user_id, keys, on=False)
        db.commit()
    return {
        "user_id": user_id,
        "keys": keys,
        "runs_cancelled": len(cancel_runs(user_id)),
    }


def reopen(user_id: str, keys: list[str]) -> dict:
    """Turn these keys of the account on again; answers those that work now."""
    with SessionLocal() as db:
        _turn(_changeable(db, user_id), user_id, keys, on=True)
        db.commit()
        return {
            "user_id": user_id,
            "keys": [key for key in _working(db, user_id) if key in keys],
        }


def _changeable(db, user_id: str):
    """``db`` with the account's row locked, as when a key is issued and in an erasure."""
    read_committed(db)
    if require_mutable_user(db, user_id).is_admin:
        # The services of the platform work with an administrator's key.
        raise HTTPException(
            status_code=409, detail="The access of an administrator stays open."
        )
    return db


def _held_by(user_id: str):
    """The keys that the owner of the account holds: all but the protected one of its Portal, and
    but those that have expired, as a revoked one has (``ApiKeyService.revoke_key``)."""
    return (
        ApiKey.user_id == user_id,
        ApiKey.is_protected.is_(False),
        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > datetime.utcnow()),
    )


def _working(db, user_id: str) -> list[str]:
    return list(
        db.scalars(
            select(ApiKey.prefix)
            .where(*_held_by(user_id), ApiKey.is_active.is_(True))
            .order_by(ApiKey.id)
        )
    )


def _turn(db, user_id: str, keys: list[str], *, on: bool) -> None:
    db.execute(
        update(ApiKey)
        .where(*_held_by(user_id), ApiKey.prefix.in_(keys))
        .values(is_active=on)
    )
