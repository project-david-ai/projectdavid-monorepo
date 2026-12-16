"""The training application's own copy of the rules that decide whether an API key may be used.

The training image ships ``src/api/training`` only, so this module repeats two rules of the main
API (``entities_api/services/api_key_policy.py`` and ``entities_api/services/erasure_state.py``)
and imports nothing from ``src/api/entities_api``, as ``safe_errors.py`` does for the error texts.
A proof in the invariant suite compares the two copies (INV-AUT-21), so one cannot drift from the
other.

* A read-only key (prefix ``ro_``) may only use the safe methods.
* A key whose owner has an erasure receipt is refused like an invalid key (constitution II).
"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi import HTTPException, status
from projectdavid_orm.projectdavid_orm.models import AccountErasure
from sqlalchemy import select
from sqlalchemy.orm import Session

READ_ONLY_KEY_PREFIX = "ro_"
SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})

_erasures = AccountErasure.__table__


def is_read_only_key(prefix: Any) -> bool:
    """True when the stored prefix of a key says that the key may only read."""
    return isinstance(prefix, str) and prefix.startswith(READ_ONLY_KEY_PREFIX)


def enforce_key_kind(prefix: Any, method: Any) -> None:
    """Refuse a request that this kind of key may not make."""
    if is_read_only_key(prefix) and str(method or "").upper() not in SAFE_METHODS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This API key is read-only.",
        )


def _subject_hash(user_id: str) -> str:
    """The pseudonymous identifier that an erasure receipt is stored under."""
    return hashlib.sha256(
        ("core-account-erasure:v1:" + user_id).encode("utf-8")
    ).hexdigest()


def owner_is_being_erased(db: Session, user_id: str) -> bool:
    """True when an erasure receipt exists for the owner of a key."""
    statement = select(_erasures.c.state).where(
        _erasures.c.subject_hash == _subject_hash(user_id)
    )
    return db.execute(statement).scalar_one_or_none() is not None
