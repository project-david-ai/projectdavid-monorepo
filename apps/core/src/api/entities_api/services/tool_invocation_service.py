"""Durable Core ledger for logical platform-tool invocations.

Independent, monotonic record bound 1:1 to an Action.id so Portal can perform
Option A verification before debiting or releasing a reservation. Uses pure
SQLAlchemy Table metadata (matching c5e3a9138b72) so no separate ORM package
release is required.
"""

from __future__ import annotations

import re
import time
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT
from sqlalchemy.orm import Session

from src.api.entities_api.services.erasure_state import require_mutable_user

ATTEMPT_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
SUPPORTED_TOOLS = frozenset(("file_search",))
# What the reconciliation keeps of a row. It is Core's own bookkeeping and no part of the record
# that the billing service reads (GET /v1/tool-invocations/{attempt_id}).
BOOKKEEPING_COLUMNS = ("confirmed_at_us", "asked_at_us", "confirm_asks")
TERMINAL_STATUSES = frozenset(("completed", "failed", "cancelled"))
TERMINAL_OUTCOMES = frozenset(("billable", "non_billable_failure", "cancelled"))

_METADATA = sa.MetaData()


def tool_invocation_attempts_table(
    metadata: sa.MetaData, *, confirmation: bool = True
) -> sa.Table:
    """Define the tool_invocation_attempts table on the supplied MetaData.

    ``confirmation`` is off only for the migration that first made the table.
    """
    big_int = sa.BigInteger().with_variant(BIGINT(), "mysql")
    bookkeeping: list = []
    if confirmation:
        bookkeeping = [
            sa.Column("confirmed_at_us", big_int, nullable=True),
            sa.Column("asked_at_us", big_int, nullable=True),
            sa.Column("confirm_asks", sa.Integer(), nullable=False, server_default="0"),
            sa.Index("ix_tia_unconfirmed", "confirmed_at_us", "attempt_id"),
            sa.Index("ix_tia_status", "terminal_status", "attempt_id"),
        ]
    return sa.Table(
        "tool_invocation_attempts",
        metadata,
        sa.Column("attempt_id", sa.String(64), primary_key=True),
        sa.Column("owner_user_id", sa.String(64), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("assistant_id", sa.String(64), nullable=False),
        sa.Column("action_id", sa.String(64), nullable=False),
        sa.Column("tool_call_id", sa.String(128), nullable=True),
        sa.Column("price_version", sa.String(128), nullable=True),
        sa.Column("stores_requested", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stores_succeeded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stores_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "terminal_status", sa.String(32), nullable=False, server_default="pending"
        ),
        sa.Column(
            "billing_outcome", sa.String(32), nullable=False, server_default="pending"
        ),
        sa.Column("started_at_us", big_int, nullable=False),
        sa.Column("finished_at_us", big_int, nullable=True),
        sa.UniqueConstraint("action_id", name="uq_tia_action_id"),
        sa.CheckConstraint(
            "stores_requested >= 0 AND stores_succeeded >= 0 "
            "AND stores_failed >= 0 AND result_count >= 0",
            name="ck_tia_counts_nonnegative",
        ),
        sa.CheckConstraint(
            "terminal_status IN ('pending', 'completed', 'failed', 'cancelled')",
            name="ck_tia_terminal_status",
        ),
        sa.CheckConstraint(
            "billing_outcome IN ('pending', 'billable', 'non_billable_failure', 'cancelled')",
            name="ck_tia_billing_outcome",
        ),
        sa.CheckConstraint(
            "(terminal_status = 'pending' AND billing_outcome = 'pending' AND finished_at_us IS NULL) OR "
            "(terminal_status = 'completed' AND billing_outcome = 'billable' AND finished_at_us IS NOT NULL) OR "
            "(terminal_status = 'failed' AND billing_outcome = 'non_billable_failure' AND finished_at_us IS NOT NULL) OR "
            "(terminal_status = 'cancelled' AND billing_outcome = 'cancelled' AND finished_at_us IS NOT NULL)",
            name="ck_tia_outcome_consistency",
        ),
        sa.Index(
            "ix_tia_owner_tool_started", "owner_user_id", "tool_name", "started_at_us"
        ),
        sa.Index("ix_tia_run_tool", "run_id", "tool_name"),
        *bookkeeping,
        mysql_engine="InnoDB",
    )


TOOL_INVOCATION_ATTEMPTS = tool_invocation_attempts_table(_METADATA)


class ToolInvocationError(RuntimeError):
    """Base error for durable tool invocation accounting."""


class ToolInvocationConflict(ToolInvocationError):
    """Write conflicts with immutable identity or an existing terminal outcome."""


def _now_us() -> int:
    return time.time_ns() // 1_000


def _require_attempt_id(attempt_id: str) -> str:
    if (
        not isinstance(attempt_id, str)
        or ATTEMPT_ID_PATTERN.fullmatch(attempt_id) is None
    ):
        raise ValueError("Invalid tool invocation attempt_id")
    return attempt_id


def _require_nonneg_int(value: int, name: str) -> int:
    if type(value) is not int or value < 0:  # noqa: E721
        raise ValueError(f"Expected non-negative integer for {name}")
    return value


def _row_to_dict(row: Any) -> dict[str, Any]:
    return dict(row._mapping)


class ToolInvocationService:
    """Short, independent transactional writer for tool_invocation_attempts."""

    @staticmethod
    def create_pending(
        db: Session,
        *,
        attempt_id: str,
        owner_user_id: str,
        tool_name: str,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        action_id: str,
        tool_call_id: str | None = None,
        stores_requested: int = 0,
    ) -> dict[str, Any]:
        _require_attempt_id(attempt_id)
        if tool_name not in SUPPORTED_TOOLS:
            raise ValueError("Unsupported platform tool")
        for label, val in (
            ("owner_user_id", owner_user_id),
            ("run_id", run_id),
            ("thread_id", thread_id),
            ("assistant_id", assistant_id),
            ("action_id", action_id),
        ):
            if not isinstance(val, str) or not val:
                raise ValueError(f"Missing required {label}")
        _require_nonneg_int(stores_requested, "stores_requested")

        # A new hold is new work: an account that is being erased gets none, decided in the
        # transaction that writes the row (constitution II).
        require_mutable_user(db, owner_user_id)

        existing = db.execute(
            sa.select(TOOL_INVOCATION_ATTEMPTS).where(
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id
            )
        ).first()
        if existing is not None:
            data = _row_to_dict(existing)
            if (
                data["owner_user_id"] != owner_user_id
                or data["tool_name"] != tool_name
                or data["run_id"] != run_id
                or data["action_id"] != action_id
            ):
                raise ToolInvocationConflict("Tool invocation identity mismatch")
            return data

        started_at_us = _now_us()
        db.execute(
            TOOL_INVOCATION_ATTEMPTS.insert().values(
                attempt_id=attempt_id,
                owner_user_id=owner_user_id,
                tool_name=tool_name,
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                action_id=action_id,
                tool_call_id=tool_call_id,
                price_version=None,
                stores_requested=stores_requested,
                stores_succeeded=0,
                stores_failed=0,
                result_count=0,
                terminal_status="pending",
                billing_outcome="pending",
                started_at_us=started_at_us,
                finished_at_us=None,
            )
        )
        return {
            "attempt_id": attempt_id,
            "owner_user_id": owner_user_id,
            "tool_name": tool_name,
            "run_id": run_id,
            "thread_id": thread_id,
            "assistant_id": assistant_id,
            "action_id": action_id,
            "tool_call_id": tool_call_id,
            "price_version": None,
            "stores_requested": stores_requested,
            "stores_succeeded": 0,
            "stores_failed": 0,
            "result_count": 0,
            "terminal_status": "pending",
            "billing_outcome": "pending",
            "started_at_us": started_at_us,
            "finished_at_us": None,
        }

    @staticmethod
    def record_price_version(
        db: Session, *, attempt_id: str, price_version: str
    ) -> None:
        _require_attempt_id(attempt_id)
        if (
            not isinstance(price_version, str)
            or not price_version
            or len(price_version) > 128
        ):
            raise ValueError("Invalid price_version")
        db.execute(
            TOOL_INVOCATION_ATTEMPTS.update()
            .where(
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id,
                TOOL_INVOCATION_ATTEMPTS.c.price_version.is_(None),
            )
            .values(price_version=price_version)
        )

    @staticmethod
    def finalize(
        db: Session,
        *,
        attempt_id: str,
        terminal_status: str,
        billing_outcome: str,
        stores_requested: int | None = None,
        stores_succeeded: int = 0,
        stores_failed: int = 0,
        result_count: int = 0,
    ) -> dict[str, Any]:
        _require_attempt_id(attempt_id)
        expected = {
            "completed": "billable",
            "failed": "non_billable_failure",
            "cancelled": "cancelled",
        }
        if expected.get(terminal_status) != billing_outcome:
            raise ValueError("Inconsistent terminal_status and billing_outcome")
        _require_nonneg_int(stores_succeeded, "stores_succeeded")
        _require_nonneg_int(stores_failed, "stores_failed")
        _require_nonneg_int(result_count, "result_count")
        if stores_requested is not None:
            _require_nonneg_int(stores_requested, "stores_requested")

        row = db.execute(
            sa.select(TOOL_INVOCATION_ATTEMPTS)
            .where(TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id)
            .with_for_update()
        ).first()
        if row is None:
            raise ToolInvocationConflict("Tool invocation attempt not found")
        current = _row_to_dict(row)
        if current["terminal_status"] != "pending":
            # Monotonic terminal state: exact replay returns existing record.
            if (
                current["terminal_status"] != terminal_status
                or current["billing_outcome"] != billing_outcome
            ):
                raise ToolInvocationConflict("Tool invocation already finalized")
            return current

        finished_at_us = _now_us()
        values: dict[str, Any] = {
            "terminal_status": terminal_status,
            "billing_outcome": billing_outcome,
            "stores_succeeded": stores_succeeded,
            "stores_failed": stores_failed,
            "result_count": result_count,
            "finished_at_us": finished_at_us,
        }
        if stores_requested is not None:
            values["stores_requested"] = stores_requested

        db.execute(
            TOOL_INVOCATION_ATTEMPTS.update()
            .where(
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id,
                TOOL_INVOCATION_ATTEMPTS.c.terminal_status == "pending",
            )
            .values(**values)
        )
        current.update(values)
        return current

    @staticmethod
    def get_by_attempt_id(db: Session, attempt_id: str) -> dict[str, Any] | None:
        _require_attempt_id(attempt_id)
        row = db.execute(
            sa.select(TOOL_INVOCATION_ATTEMPTS).where(
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id
            )
        ).first()
        if row is None:
            return None
        record = _row_to_dict(row)
        for column in BOOKKEEPING_COLUMNS:
            record.pop(column, None)
        return record

    # ------------------------------------------------------------------ settlement and release
    # Ending work is not new work: none of these asks for a mutable account.

    @staticmethod
    def record_ask(db: Session, *, attempt_id: str) -> None:
        """The billing service is about to be asked to settle or release this attempt."""
        _require_attempt_id(attempt_id)
        db.execute(
            TOOL_INVOCATION_ATTEMPTS.update()
            .where(TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id)
            .values(
                asked_at_us=_now_us(),
                confirm_asks=TOOL_INVOCATION_ATTEMPTS.c.confirm_asks + 1,
            )
        )

    @staticmethod
    def record_confirmation(db: Session, *, attempt_id: str) -> None:
        """Nothing more is owed for this attempt: the service confirmed, or holds nothing."""
        _require_attempt_id(attempt_id)
        db.execute(
            TOOL_INVOCATION_ATTEMPTS.update()
            .where(
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id == attempt_id,
                TOOL_INVOCATION_ATTEMPTS.c.terminal_status != "pending",
                TOOL_INVOCATION_ATTEMPTS.c.confirmed_at_us.is_(None),
            )
            .values(confirmed_at_us=_now_us())
        )

    @staticmethod
    def pending(db: Session, *, after: str = "", limit: int = 100) -> list[dict]:
        """Attempts with no recorded outcome, in id order."""
        rows = db.execute(
            sa.select(TOOL_INVOCATION_ATTEMPTS)
            .where(
                TOOL_INVOCATION_ATTEMPTS.c.terminal_status == "pending",
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id > after,
            )
            .order_by(TOOL_INVOCATION_ATTEMPTS.c.attempt_id)
            .limit(limit)
        )
        return [_row_to_dict(row) for row in rows]

    @staticmethod
    def unconfirmed(db: Session, *, after: str = "", limit: int = 100) -> list[dict]:
        """Recorded outcomes whose settlement or release nothing confirmed, in id order."""
        rows = db.execute(
            sa.select(TOOL_INVOCATION_ATTEMPTS)
            .where(
                TOOL_INVOCATION_ATTEMPTS.c.confirmed_at_us.is_(None),
                TOOL_INVOCATION_ATTEMPTS.c.terminal_status != "pending",
                TOOL_INVOCATION_ATTEMPTS.c.attempt_id > after,
            )
            .order_by(TOOL_INVOCATION_ATTEMPTS.c.attempt_id)
            .limit(limit)
        )
        return [_row_to_dict(row) for row in rows]
