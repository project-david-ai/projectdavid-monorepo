"""The training application's own copy of the rules that decide whether an API key may be used.

The training image ships ``src/api/training`` only, so this module repeats two rules of the main
API (``entities_api/services/api_key_policy.py`` and ``entities_api/services/erasure_state.py``)
and imports nothing from ``src/api/entities_api``, as ``safe_errors.py`` does for the error texts.
A proof in the invariant suite compares the two copies (INV-AUT-21), so one cannot drift from the
other.

* A read-only key (prefix ``ro_``) may only use the safe methods.
* A key whose owner has an erasure receipt is refused like an invalid key (constitution II).

It also asks nothing of the ORM that the image's release may lack. The image pins ``bcrypt==3.2.0``
and every release of the ORM from 1.18.0, the first with the erasure receipts, requires
``bcrypt==4.0.1``, so the image resolves an older release (1.13.0 when this was written) that has
no ``AccountErasure`` model. The receipts are therefore read through a description of the table
that this module carries: its name and the two columns it reads. A proof checks that the
description names what the model names. The table is created by Core's migrations, in the database
that both applications share.
"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import column, select, table
from sqlalchemy.orm import Session

READ_ONLY_KEY_PREFIX = "ro_"
SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})

# The durable erasure receipts: the table of the ORM's ``AccountErasure`` model, with the two
# columns that the key check reads (see the note above on why the model itself is not imported).
_erasures = table("account_erasures", column("subject_hash"), column("state"))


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
