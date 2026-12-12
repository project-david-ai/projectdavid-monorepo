"""Tenant-owned inference consumption, one record per upstream attempt.

The writer must reserve an attempt before dispatch and finalize it idempotently.
Token counts describe a measurement, not necessarily a final provider total.
This module contains schema only; it does not implement those write operations.
"""

import time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
)

from .base import Base


def _now_us():
    return time.time_ns() // 1_000


class InferenceUsageAttempt(Base):
    """Canonical attempt ledger; no prompts, output text or credentials.

    Ownership is mandatory and follows account erasure. Other entity IDs are
    trusted identity snapshots: ordinary Run, Assistant and credential cleanup
    must not remove accounting history or be blocked by it. The writer verifies
    ownership and execution-lineage consistency before persisting these IDs.
    """

    __tablename__ = "inference_usage_attempts"

    # Globally unique platform attempt identity, not a provider response ID.
    attempt_id = Column(String(64), primary_key=True)
    owner_user_id = Column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider = Column(String(64), nullable=False)
    requested_model = Column(String(256), nullable=False)
    upstream_model = Column(String(256), nullable=True)
    provider_key_id = Column(String(64), nullable=True)
    provider_response_id = Column(String(256), nullable=True)

    # Logical request and execution snapshots, populated only from trusted
    # server state. Stateless requests have no Run/Thread/Assistant lineage.
    logical_request_id = Column(String(64), nullable=True)
    run_id = Column(String(64), nullable=True)
    root_run_id = Column(String(64), nullable=True)
    thread_id = Column(String(64), nullable=True)
    requested_assistant_id = Column(String(64), nullable=True)
    effective_assistant_id = Column(String(64), nullable=True)
    execution_epoch_id = Column(String(64), nullable=True)
    execution_actor_id = Column(String(64), nullable=True)

    # UTC Unix microseconds. Reservation is committed before provider dispatch.
    created_at_us = Column(BigInteger, nullable=False, default=_now_us)
    started_at_us = Column(BigInteger, nullable=True)
    finished_at_us = Column(BigInteger, nullable=True)
    transport_status = Column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    authority = Column(
        String(32),
        nullable=False,
        default="unavailable",
        server_default="unavailable",
    )
    # NULL means finality is unverified. Transport completion does not imply
    # a final usage snapshot. Estimates must identify the estimator/version.
    usage_is_final = Column(Boolean, nullable=True)
    estimator = Column(String(128), nullable=True)

    # Unknown is NULL, never a manufactured zero. Subsets are not additive.
    input_tokens = Column(BigInteger, nullable=True)
    output_tokens = Column(BigInteger, nullable=True)
    total_tokens = Column(BigInteger, nullable=True)
    cached_input_tokens = Column(BigInteger, nullable=True)
    reasoning_output_tokens = Column(BigInteger, nullable=True)
    cache_write_input_tokens = Column(BigInteger, nullable=True)
    invalid_usage_frames = Column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    conflicting_response_ids = Column(
        Boolean, nullable=False, default=False, server_default="0"
    )

    __table_args__ = (
        CheckConstraint(
            "transport_status IN ('pending', 'streaming', 'completed', "
            "'failed', 'incomplete', 'cancelled', 'closed')",
            name="ck_iua_transport_status",
        ),
        CheckConstraint(
            "authority IN ('provider_reported', 'estimated', 'unavailable')",
            name="ck_iua_authority",
        ),
        CheckConstraint(
            "(authority = 'unavailable' AND input_tokens IS NULL "
            "AND output_tokens IS NULL AND total_tokens IS NULL "
            "AND cached_input_tokens IS NULL AND reasoning_output_tokens IS NULL "
            "AND cache_write_input_tokens IS NULL) "
            "OR (authority <> 'unavailable' AND (input_tokens IS NOT NULL "
            "OR output_tokens IS NOT NULL OR total_tokens IS NOT NULL "
            "OR cached_input_tokens IS NOT NULL OR reasoning_output_tokens IS NOT NULL "
            "OR cache_write_input_tokens IS NOT NULL))",
            name="ck_iua_authority_counts",
        ),
        CheckConstraint(
            "(authority = 'estimated' AND estimator IS NOT NULL AND estimator <> '') "
            "OR (authority <> 'estimated' AND estimator IS NULL)",
            name="ck_iua_estimator",
        ),
        CheckConstraint(
            "usage_is_final IS NULL OR NOT usage_is_final OR authority <> 'unavailable'",
            name="ck_iua_finality",
        ),
        CheckConstraint(
            "(transport_status IN ('pending', 'streaming') AND finished_at_us IS NULL) "
            "OR (transport_status NOT IN ('pending', 'streaming') "
            "AND finished_at_us IS NOT NULL)",
            name="ck_iua_terminal_time",
        ),
        CheckConstraint(
            "created_at_us >= 0 "
            "AND (started_at_us IS NULL OR started_at_us >= created_at_us) "
            "AND (finished_at_us IS NULL OR finished_at_us >= created_at_us) "
            "AND (started_at_us IS NULL OR finished_at_us IS NULL "
            "OR finished_at_us >= started_at_us)",
            name="ck_iua_timestamp_order",
        ),
        CheckConstraint(
            "execution_actor_id IS NULL OR execution_epoch_id IS NOT NULL",
            name="ck_iua_actor_epoch",
        ),
        *(
            CheckConstraint(f"{field} >= 0", name=f"ck_iua_{field}_nonnegative")
            for field in (
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "cached_input_tokens",
                "reasoning_output_tokens",
                "cache_write_input_tokens",
                "invalid_usage_frames",
            )
        ),
        CheckConstraint(
            "input_tokens IS NULL OR output_tokens IS NULL OR "
            "(total_tokens IS NOT NULL AND total_tokens = input_tokens + output_tokens)",
            name="ck_iua_total_sum",
        ),
        CheckConstraint(
            "total_tokens IS NULL OR "
            "((input_tokens IS NULL OR input_tokens <= total_tokens) "
            "AND (output_tokens IS NULL OR output_tokens <= total_tokens))",
            name="ck_iua_total_bounds",
        ),
        CheckConstraint(
            "cached_input_tokens IS NULL OR input_tokens IS NULL "
            "OR cached_input_tokens <= input_tokens",
            name="ck_iua_cached_subset",
        ),
        CheckConstraint(
            "cache_write_input_tokens IS NULL OR input_tokens IS NULL OR "
            "(cache_write_input_tokens <= input_tokens AND "
            "(cached_input_tokens IS NULL OR cached_input_tokens <= "
            "input_tokens - cache_write_input_tokens))",
            name="ck_iua_cache_write_subset",
        ),
        CheckConstraint(
            "reasoning_output_tokens IS NULL OR output_tokens IS NULL "
            "OR reasoning_output_tokens <= output_tokens",
            name="ck_iua_reasoning_subset",
        ),
        Index("ix_iua_owner_time", "owner_user_id", "created_at_us", "attempt_id"),
        Index("ix_iua_owner_run", "owner_user_id", "run_id"),
        Index("ix_iua_owner_root", "owner_user_id", "root_run_id"),
        Index(
            "ix_iua_owner_provider_time", "owner_user_id", "provider", "created_at_us"
        ),
        Index(
            "ix_iua_owner_response", "owner_user_id", "provider", "provider_response_id"
        ),
        Index("ix_iua_status_time", "transport_status", "created_at_us"),
        {"mysql_engine": "InnoDB"},
    )
