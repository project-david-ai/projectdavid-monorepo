"""Durable outbox and reconciliation for coding credential and Git revocations.

Uses a Core-owned SQLAlchemy ``Table`` definition (matching
``tool_invocation_attempts_table``) so no separate ORM package release is
required. Only SHA-256 ``owner_hash`` values, hosts (for egress credential
rows), statuses, timestamps, and fixed error codes are stored — never secrets,
tokens, headers, or raw user IDs.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT

from src.api.entities_api.services import coding_egress

log = logging.getLogger(__name__)

TABLE_NAME = "coding_credential_revocations"
KIND_EGRESS_CREDENTIAL = "egress_credential"
KIND_EGRESS_OWNER = "egress_owner"
KIND_GIT_OWNER = "git_owner"
KINDS = (KIND_EGRESS_CREDENTIAL, KIND_EGRESS_OWNER, KIND_GIT_OWNER)

STATUS_PENDING = "pending"
STATUS_CONFIRMED = "confirmed"

ERROR_CODES = frozenset(
    (
        "proxy_missing",
        "proxy_unreachable",
        "proxy_refused",
        "unexpected_error",
    )
)

FIRST_RETRY_SECONDS = 15
LONGEST_RETRY_SECONDS = 15 * 60
#: A confirmed row serves the operator's counts for a day. It names its owner by a hash and a
#: host that the owner chose, so it is not kept longer.
CONFIRMED_KEPT_SECONDS = 24 * 60 * 60
#: How many rows one statement deletes.
DELETE_PAGE = 500
_SECOND_US = 1_000_000
_METADATA = sa.MetaData()
# Lazy so Alembic can inspect migration heads with no DATABASE_URL configured.
SessionLocal: Callable[[], Any] | None = None


def coding_credential_revocations_table(metadata: sa.MetaData) -> sa.Table:
    """Define the ``coding_credential_revocations`` table on ``metadata``."""
    big_int = sa.BigInteger().with_variant(BIGINT(), "mysql")
    return sa.Table(
        TABLE_NAME,
        metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("owner_hash", sa.String(64), nullable=False),
        sa.Column("host", sa.String(255), nullable=True),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default=STATUS_PENDING
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_code", sa.String(64), nullable=True),
        sa.Column("next_attempt_at_us", big_int, nullable=False),
        sa.Column("created_at_us", big_int, nullable=False),
        sa.Column("updated_at_us", big_int, nullable=False),
        sa.Column("confirmed_at_us", big_int, nullable=True),
        sa.CheckConstraint(
            "kind IN ('egress_credential', 'egress_owner', 'git_owner')",
            name="ck_ccr_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed')",
            name="ck_ccr_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_ccr_attempts_nonnegative"),
        sa.Index("ix_ccr_status_next", "status", "next_attempt_at_us", "id"),
        sa.Index("ix_ccr_owner_status", "owner_hash", "status"),
    )


REVOCATIONS = coding_credential_revocations_table(_METADATA)


def _now_us(now_us: int | None = None) -> int:
    return int(time.time() * _SECOND_US) if now_us is None else int(now_us)


def _retry_delay_us(attempts: int) -> int:
    seconds = min(
        FIRST_RETRY_SECONDS * (2 ** max(attempts - 1, 0)),
        LONGEST_RETRY_SECONDS,
    )
    return seconds * _SECOND_US


def _clean_error(code: str | None) -> str:
    return code if code in ERROR_CODES else "unexpected_error"


def enqueue(
    db: Any,
    *,
    kind: str,
    owner_id: str,
    host: str | None = None,
    now_us: int | None = None,
) -> str:
    """Insert a pending revocation inside the caller's open transaction."""
    if kind not in KINDS:
        raise ValueError("Unsupported coding revocation kind")
    if not isinstance(owner_id, str) or not owner_id:
        raise ValueError("Owner identity is required")
    if kind == KIND_EGRESS_CREDENTIAL and not host:
        raise ValueError("Host is required for egress credential revocation")

    stamp = _now_us(now_us)
    row_id = "crev_" + secrets.token_hex(16)
    db.execute(
        REVOCATIONS.insert().values(
            id=row_id,
            kind=kind,
            owner_hash=coding_egress.owner_hash(owner_id),
            host=host if kind == KIND_EGRESS_CREDENTIAL else None,
            status=STATUS_PENDING,
            attempts=0,
            last_error_code=None,
            next_attempt_at_us=stamp,
            created_at_us=stamp,
            updated_at_us=stamp,
            confirmed_at_us=None,
        )
    )
    return row_id


def enqueue_owner_if_absent(
    db: Any,
    *,
    kind: str,
    owner_id: str,
    now_us: int | None = None,
) -> str | None:
    """Insert a pending owner-wide revocation unless one is already pending."""
    if kind not in (KIND_EGRESS_OWNER, KIND_GIT_OWNER):
        raise ValueError("Expected owner-wide revocation kind")
    hashed = coding_egress.owner_hash(owner_id)
    existing = db.execute(
        sa.select(REVOCATIONS.c.id)
        .where(
            REVOCATIONS.c.kind == kind,
            REVOCATIONS.c.owner_hash == hashed,
            REVOCATIONS.c.status == STATUS_PENDING,
        )
        .limit(1)
    ).first()
    if existing is not None:
        return None
    return enqueue(db, kind=kind, owner_id=owner_id, now_us=now_us)


def mark_confirmed(
    sessions: Callable[[], Any],
    revocation_id: str,
    *,
    now_us: int | None = None,
) -> None:
    """Mark one pending revocation confirmed without touching secrets."""
    stamp = _now_us(now_us)
    with sessions() as db:
        db.execute(
            REVOCATIONS.update()
            .where(
                REVOCATIONS.c.id == revocation_id,
                REVOCATIONS.c.status == STATUS_PENDING,
            )
            .values(
                status=STATUS_CONFIRMED,
                attempts=REVOCATIONS.c.attempts + 1,
                last_error_code=None,
                updated_at_us=stamp,
                confirmed_at_us=stamp,
            )
        )
        db.commit()


def record_failure(
    sessions: Callable[[], Any],
    revocation_id: str,
    *,
    error_code: str,
    now_us: int | None = None,
) -> None:
    """Increment attempts and schedule the next retry using a fixed error code."""
    stamp = _now_us(now_us)
    code = _clean_error(error_code)
    with sessions() as db:
        row = db.execute(
            sa.select(REVOCATIONS.c.attempts, REVOCATIONS.c.status).where(
                REVOCATIONS.c.id == revocation_id
            )
        ).first()
        if row is None or row.status != STATUS_PENDING:
            return
        attempts = int(row.attempts) + 1
        db.execute(
            REVOCATIONS.update()
            .where(
                REVOCATIONS.c.id == revocation_id,
                REVOCATIONS.c.status == STATUS_PENDING,
            )
            .values(
                attempts=attempts,
                last_error_code=code,
                next_attempt_at_us=stamp + _retry_delay_us(attempts),
                updated_at_us=stamp,
            )
        )
        db.commit()
    log.warning(
        "Coding revocation pending retry id=%s code=%s attempts=%d",
        revocation_id,
        code,
        attempts,
    )


def _dispatch(
    kind: str, owner_hash_hex: str, host: str | None
) -> tuple[bool, str | None]:
    try:
        if kind == KIND_EGRESS_CREDENTIAL:
            return coding_egress.forget_result(
                owner_hash_hex, host, require_proxy_when_enabled=True
            )
        if kind == KIND_EGRESS_OWNER:
            return coding_egress.forget_result(
                owner_hash_hex, None, require_proxy_when_enabled=True
            )
        if kind == KIND_GIT_OWNER:
            from src.api.entities_api.services import coding_git

            return coding_git.close_owner_result(
                owner_hash_hex, require_proxy_when_enabled=True
            )
        return False, "unexpected_error"
    except Exception as exc:
        log.warning(
            "Coding revocation dispatch failed (%s).",
            type(exc).__name__,
        )
        return False, "unexpected_error"


def process_one(
    sessions: Callable[[], Any],
    revocation_id: str,
    *,
    now_us: int | None = None,
) -> bool:
    """Attempt one pending revocation outside any open DB lock."""
    with sessions() as db:
        row = db.execute(
            sa.select(
                REVOCATIONS.c.id,
                REVOCATIONS.c.kind,
                REVOCATIONS.c.owner_hash,
                REVOCATIONS.c.host,
                REVOCATIONS.c.status,
            ).where(REVOCATIONS.c.id == revocation_id)
        ).first()
    if row is None or row.status != STATUS_PENDING:
        return True

    ok, error_code = _dispatch(row.kind, row.owner_hash, row.host)
    if ok:
        mark_confirmed(sessions, row.id, now_us=now_us)
        return True
    record_failure(
        sessions,
        row.id,
        error_code=error_code or "proxy_unreachable",
        now_us=now_us,
    )
    return False


def _default_sessions() -> Callable[[], Any]:
    if SessionLocal is not None:
        return SessionLocal
    from src.api.entities_api.db.database import SessionLocal as db_session_local

    return db_session_local


def process_due(
    sessions: Callable[[], Any] | None = None,
    *,
    limit: int = 100,
    now_us: int | None = None,
) -> dict[str, int]:
    """Process due pending revocations and return sanitised counts."""
    sessions = sessions or _default_sessions()
    stamp = _now_us(now_us)
    with sessions() as db:
        ids = [
            row[0]
            for row in db.execute(
                sa.select(REVOCATIONS.c.id)
                .where(
                    REVOCATIONS.c.status == STATUS_PENDING,
                    REVOCATIONS.c.next_attempt_at_us <= stamp,
                )
                .order_by(REVOCATIONS.c.next_attempt_at_us, REVOCATIONS.c.id)
                .limit(limit)
            ).all()
        ]
    confirmed = 0
    retried = 0
    for rev_id in ids:
        if process_one(sessions, rev_id, now_us=stamp):
            confirmed += 1
        else:
            retried += 1
    return {"confirmed": confirmed, "retried": retried}


def drain_owner(
    sessions: Callable[[], Any] | None = None,
    owner_id: str = "",
    *,
    now_us: int | None = None,
) -> bool:
    """Attempt every pending revocation for ``owner_id``; True iff none remain pending."""
    if not owner_id:
        return True
    sessions = sessions or _default_sessions()
    hashed = coding_egress.owner_hash(owner_id)
    with sessions() as db:
        ids = [
            row[0]
            for row in db.execute(
                sa.select(REVOCATIONS.c.id)
                .where(
                    REVOCATIONS.c.owner_hash == hashed,
                    REVOCATIONS.c.status == STATUS_PENDING,
                )
                .order_by(REVOCATIONS.c.created_at_us, REVOCATIONS.c.id)
            ).all()
        ]
    all_ok = True
    for rev_id in ids:
        if not process_one(sessions, rev_id, now_us=now_us):
            all_ok = False
    return all_ok


def _delete(db: Any, ids: list[str]) -> None:
    """Rows go by their primary key, the row that ``mark_confirmed`` locks first."""
    for start in range(0, len(ids), DELETE_PAGE):
        db.execute(
            REVOCATIONS.delete().where(
                REVOCATIONS.c.id.in_(ids[start : start + DELETE_PAGE])
            )
        )


def purge_confirmed(
    sessions: Callable[[], Any] | None = None,
    *,
    limit: int = 100,
    now_us: int | None = None,
) -> int:
    """Delete what was confirmed longer ago than a row is kept; how many rows went."""
    sessions = sessions or _default_sessions()
    cutoff = _now_us(now_us) - CONFIRMED_KEPT_SECONDS * _SECOND_US
    with sessions() as db:
        ids = [
            row[0]
            for row in db.execute(
                sa.select(REVOCATIONS.c.id)
                .where(
                    REVOCATIONS.c.status == STATUS_CONFIRMED,
                    # Not the rule itself: it lets the index of the due rows find them.
                    REVOCATIONS.c.next_attempt_at_us <= cutoff,
                    REVOCATIONS.c.confirmed_at_us <= cutoff,
                )
                .order_by(REVOCATIONS.c.next_attempt_at_us, REVOCATIONS.c.id)
                .limit(limit)
            ).all()
        ]
        if ids:
            _delete(db, ids)
            db.commit()
    return len(ids)


def erase_owner(db: Any, owner_id: str) -> None:
    """Delete every row of the owner in the erasure's own transaction, once all are confirmed
    (``drain_owner``): no hash and no host of an erased account remains."""
    ids = [
        row[0]
        for row in db.execute(
            sa.select(REVOCATIONS.c.id)
            .where(REVOCATIONS.c.owner_hash == coding_egress.owner_hash(owner_id))
            .order_by(REVOCATIONS.c.id)
        ).all()
    ]
    _delete(db, ids)


def summary(db: Any, *, now_us: int | None = None) -> dict[str, int]:
    """Non-sensitive counts for operator observability."""
    stamp = _now_us(now_us)
    pending = int(
        db.execute(
            sa.select(sa.func.count())
            .select_from(REVOCATIONS)
            .where(REVOCATIONS.c.status == STATUS_PENDING)
        ).scalar()
        or 0
    )
    overdue = int(
        db.execute(
            sa.select(sa.func.count())
            .select_from(REVOCATIONS)
            .where(
                REVOCATIONS.c.status == STATUS_PENDING,
                REVOCATIONS.c.next_attempt_at_us <= stamp,
            )
        ).scalar()
        or 0
    )
    confirmed = int(
        db.execute(
            sa.select(sa.func.count())
            .select_from(REVOCATIONS)
            .where(REVOCATIONS.c.status == STATUS_CONFIRMED)
        ).scalar()
        or 0
    )
    return {"pending": pending, "overdue": overdue, "confirmed": confirmed}


__all__ = [
    "ERROR_CODES",
    "KIND_EGRESS_CREDENTIAL",
    "KIND_EGRESS_OWNER",
    "KIND_GIT_OWNER",
    "REVOCATIONS",
    "STATUS_CONFIRMED",
    "STATUS_PENDING",
    "TABLE_NAME",
    "coding_credential_revocations_table",
    "drain_owner",
    "enqueue",
    "enqueue_owner_if_absent",
    "erase_owner",
    "mark_confirmed",
    "process_due",
    "process_one",
    "purge_confirmed",
    "record_failure",
    "summary",
]
