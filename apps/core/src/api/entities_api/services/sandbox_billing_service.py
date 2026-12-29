"""Durable record of each metered coding session (spec 016, sandbox time).

One row per sandbox session that the billing service was asked to hold credit for. The billing
service reads it (GET /v1/sandbox-billing/{session_id}) before it charges or releases, so the row
is the evidence: its billed time is never more than the time granted, nor more than the time that
passed since Core recorded the session. Uses pure SQLAlchemy Table metadata, as
``tool_invocation_attempts`` does, so no separate ORM package release is required.
"""

from __future__ import annotations

import re
import time
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT
from sqlalchemy.orm import Session

from src.api.entities_api.services.erasure_state import require_mutable_user

SESSION_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
#: What the reconciliation keeps of a row. It is Core's own bookkeeping and no part of the
#: record that the billing service reads.
BOOKKEEPING_COLUMNS = ("seen_ms", "confirmed_at_us", "asked_at_us", "confirm_asks")
#: How far the sandbox's clock may run ahead of the time that passed here.
CLOCK_SLACK_MS = 2_000

_METADATA = sa.MetaData()


def sandbox_billing_sessions_table(metadata: sa.MetaData) -> sa.Table:
    """Define the sandbox_billing_sessions table on the supplied MetaData."""
    big_int = sa.BigInteger().with_variant(BIGINT(), "mysql")
    return sa.Table(
        "sandbox_billing_sessions",
        metadata,
        sa.Column("session_id", sa.String(32), primary_key=True),
        sa.Column("owner_user_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("attempt_id", sa.String(64), nullable=False),
        sa.Column("max_seconds", sa.Integer(), nullable=False),
        sa.Column("price_version", sa.String(128), nullable=True),
        sa.Column("seen_ms", big_int, nullable=False, server_default="0"),
        sa.Column("billed_ms", big_int, nullable=True),
        sa.Column(
            "terminal_status", sa.String(32), nullable=False, server_default="pending"
        ),
        sa.Column(
            "billing_outcome", sa.String(32), nullable=False, server_default="pending"
        ),
        sa.Column("started_at_us", big_int, nullable=False),
        sa.Column("finished_at_us", big_int, nullable=True),
        sa.Column("confirmed_at_us", big_int, nullable=True),
        sa.Column("asked_at_us", big_int, nullable=True),
        sa.Column("confirm_asks", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint(
            "max_seconds > 0 AND seen_ms >= 0 AND (billed_ms IS NULL OR billed_ms >= 0)",
            name="ck_sbs_amounts",
        ),
        sa.CheckConstraint(
            "(terminal_status = 'pending' AND billing_outcome = 'pending' "
            "AND finished_at_us IS NULL AND billed_ms IS NULL) OR "
            "(terminal_status = 'completed' AND billing_outcome = 'billable' "
            "AND finished_at_us IS NOT NULL AND billed_ms > 0 AND price_version IS NOT NULL) OR "
            "(terminal_status = 'failed' AND billing_outcome = 'non_billable_failure' "
            "AND finished_at_us IS NOT NULL AND billed_ms IS NULL)",
            name="ck_sbs_outcome",
        ),
        sa.Index("ix_sbs_unconfirmed", "confirmed_at_us", "session_id"),
        sa.Index("ix_sbs_status", "terminal_status", "session_id"),
        sa.Index("ix_sbs_owner_started", "owner_user_id", "started_at_us"),
        mysql_engine="InnoDB",
    )


SANDBOX_BILLING_SESSIONS = sandbox_billing_sessions_table(_METADATA)


class SandboxBillingError(RuntimeError):
    """Base error of the sandbox billing record."""


class SandboxBillingConflict(SandboxBillingError):
    """A write that conflicts with the row's immutable identity, or an unknown row."""


def _now_us() -> int:
    return time.time_ns() // 1_000


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_session_id(session_id: str) -> str:
    if (
        not isinstance(session_id, str)
        or SESSION_ID_PATTERN.fullmatch(session_id) is None
    ):
        raise ValueError("Invalid sandbox session id")
    return session_id


def _row(db: Session, session_id: str, *, lock: bool = False) -> Optional[dict]:
    query = sa.select(SANDBOX_BILLING_SESSIONS).where(
        SANDBOX_BILLING_SESSIONS.c.session_id == session_id
    )
    if lock:
        query = query.with_for_update()
    found = db.execute(query).first()
    return None if found is None else dict(found._mapping)


class SandboxBillingService:
    """Short, independent transactional writer for sandbox_billing_sessions."""

    @staticmethod
    def create_pending(
        db: Session,
        *,
        session_id: str,
        owner_user_id: str,
        run_id: str,
        attempt_id: str,
        max_seconds: int,
    ) -> dict[str, Any]:
        _require_session_id(session_id)
        if not _whole(max_seconds) or max_seconds < 1:
            raise ValueError("Invalid session limit")
        for label, value in (
            ("owner_user_id", owner_user_id),
            ("run_id", run_id),
            ("attempt_id", attempt_id),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"Missing required {label}")
        # A new hold is new work: an account that is being erased gets none, decided in the
        # transaction that writes the row (constitution II).
        require_mutable_user(db, owner_user_id)
        existing = _row(db, session_id)
        if existing is not None:
            raise SandboxBillingConflict("Sandbox session already recorded")
        values = {
            "session_id": session_id,
            "owner_user_id": owner_user_id,
            "run_id": run_id,
            "attempt_id": attempt_id,
            "max_seconds": max_seconds,
            "price_version": None,
            "seen_ms": 0,
            "billed_ms": None,
            "terminal_status": "pending",
            "billing_outcome": "pending",
            "started_at_us": _now_us(),
            "finished_at_us": None,
            "confirmed_at_us": None,
            "asked_at_us": None,
            "confirm_asks": 0,
        }
        db.execute(SANDBOX_BILLING_SESSIONS.insert().values(**values))
        return values

    @staticmethod
    def record_admission(
        db: Session, *, session_id: str, price_version: str, max_seconds: int
    ) -> None:
        """The hold: its tariff and the time it covers, which is never more than was asked."""
        _require_session_id(session_id)
        if not isinstance(price_version, str) or not 0 < len(price_version) <= 128:
            raise ValueError("Invalid price_version")
        row = _row(db, session_id, lock=True)
        if row is None:
            raise SandboxBillingConflict("Sandbox session not recorded")
        if row["terminal_status"] != "pending" or row["price_version"] is not None:
            raise SandboxBillingConflict("Sandbox session already admitted or closed")
        if not _whole(max_seconds) or not 1 <= max_seconds <= row["max_seconds"]:
            raise ValueError("Invalid session limit")
        db.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(SANDBOX_BILLING_SESSIONS.c.session_id == session_id)
            .values(price_version=price_version, max_seconds=max_seconds)
        )

    @staticmethod
    def mark_seen(db: Session, *, session_id: str, elapsed_ms: int) -> None:
        """How long the sandbox says the session has run, while it runs; it only grows."""
        _require_session_id(session_id)
        db.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(
                SANDBOX_BILLING_SESSIONS.c.session_id == session_id,
                SANDBOX_BILLING_SESSIONS.c.terminal_status == "pending",
                SANDBOX_BILLING_SESSIONS.c.seen_ms < max(0, int(elapsed_ms)),
            )
            .values(seen_ms=max(0, int(elapsed_ms)))
        )

    @staticmethod
    def finalize(
        db: Session, *, session_id: str, elapsed_ms: Optional[int], opened: bool
    ) -> dict[str, Any]:
        """Record the session's one outcome; the first one stands.

        A session that ran under a hold is billable for its time, which is bounded by the time
        that the hold covers and by the time that passed since the row was written. Anything else
        is not billable. ``elapsed_ms`` is None where the sandbox no longer knows the session:
        then the time it last reported counts.
        """
        _require_session_id(session_id)
        row = _row(db, session_id, lock=True)
        if row is None:
            raise SandboxBillingConflict("Sandbox session not recorded")
        if row["terminal_status"] != "pending":
            return row
        now_us = _now_us()
        billed = 0
        if opened and row["price_version"] is not None:
            elapsed = row["seen_ms"] if elapsed_ms is None else int(elapsed_ms)
            passed = max(0, now_us - row["started_at_us"]) // 1_000 + CLOCK_SLACK_MS
            billed = max(0, min(elapsed, row["max_seconds"] * 1_000, passed))
        values = {
            "finished_at_us": now_us,
            "billed_ms": billed or None,
            "terminal_status": "completed" if billed else "failed",
            "billing_outcome": "billable" if billed else "non_billable_failure",
        }
        db.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(
                SANDBOX_BILLING_SESSIONS.c.session_id == session_id,
                SANDBOX_BILLING_SESSIONS.c.terminal_status == "pending",
            )
            .values(**values)
        )
        row.update(values)
        return row

    @staticmethod
    def record_ask(db: Session, *, session_id: str) -> None:
        """The billing service is about to be asked to settle or release this session."""
        _require_session_id(session_id)
        db.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(SANDBOX_BILLING_SESSIONS.c.session_id == session_id)
            .values(
                asked_at_us=_now_us(),
                confirm_asks=SANDBOX_BILLING_SESSIONS.c.confirm_asks + 1,
            )
        )

    @staticmethod
    def record_confirmation(db: Session, *, session_id: str) -> None:
        """Nothing more is owed for this session: the service confirmed, or holds nothing."""
        _require_session_id(session_id)
        db.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(
                SANDBOX_BILLING_SESSIONS.c.session_id == session_id,
                SANDBOX_BILLING_SESSIONS.c.terminal_status != "pending",
                SANDBOX_BILLING_SESSIONS.c.confirmed_at_us.is_(None),
            )
            .values(confirmed_at_us=_now_us())
        )

    @staticmethod
    def pending(db: Session, *, after: str = "", limit: int = 100) -> list[dict]:
        """Sessions with no recorded outcome, in id order."""
        rows = db.execute(
            sa.select(SANDBOX_BILLING_SESSIONS)
            .where(
                SANDBOX_BILLING_SESSIONS.c.terminal_status == "pending",
                SANDBOX_BILLING_SESSIONS.c.session_id > after,
            )
            .order_by(SANDBOX_BILLING_SESSIONS.c.session_id)
            .limit(limit)
        )
        return [dict(row._mapping) for row in rows]

    @staticmethod
    def unconfirmed(db: Session, *, after: str = "", limit: int = 100) -> list[dict]:
        """Recorded outcomes whose settlement or release nothing confirmed, in id order."""
        rows = db.execute(
            sa.select(SANDBOX_BILLING_SESSIONS)
            .where(
                SANDBOX_BILLING_SESSIONS.c.confirmed_at_us.is_(None),
                SANDBOX_BILLING_SESSIONS.c.terminal_status != "pending",
                SANDBOX_BILLING_SESSIONS.c.session_id > after,
            )
            .order_by(SANDBOX_BILLING_SESSIONS.c.session_id)
            .limit(limit)
        )
        return [dict(row._mapping) for row in rows]

    @staticmethod
    def row_for_operator(db: Session, session_id: str) -> Optional[dict[str, Any]]:
        """The whole row, Core's bookkeeping included, locked until the transaction ends."""
        _require_session_id(session_id)
        return _row(db, session_id, lock=True)

    @staticmethod
    def get_by_session_id(db: Session, session_id: str) -> Optional[dict[str, Any]]:
        _require_session_id(session_id)
        record = _row(db, session_id)
        if record is None:
            return None
        for column in BOOKKEEPING_COLUMNS:
            record.pop(column, None)
        return record
