"""Schema contract for the inference attempt ledger."""

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from projectdavid_orm import Base, InferenceUsageAttempt, OrmInterface, User


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(
        engine, tables=[User.__table__, InferenceUsageAttempt.__table__]
    )
    with engine.begin() as conn:
        conn.execute(User.__table__.insert(), [{"id": "user_a"}, {"id": "user_b"}])
    try:
        yield engine
    finally:
        engine.dispose()


def row(attempt_id="attempt_1", **kwargs):
    return {
        "attempt_id": attempt_id,
        "owner_user_id": "user_a",
        "provider": "hyperbolic",
        "requested_model": "hyperbolic/model",
        "created_at_us": 100,
        **kwargs,
    }


def terminal(**kwargs):
    return {
        "transport_status": "completed",
        "finished_at_us": 200,
        "authority": "provider_reported",
        "input_tokens": 10,
        "output_tokens": 3,
        "total_tokens": 13,
        **kwargs,
    }


def test_public_export_and_metadata():
    assert OrmInterface.InferenceUsageAttempt is InferenceUsageAttempt
    assert (
        Base.metadata.tables["inference_usage_attempts"]
        is InferenceUsageAttempt.__table__
    )


def test_pending_reservation_has_unknown_usage(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(table.insert().values(**row()))
        result = conn.execute(select(table)).mappings().one()
        assert result["transport_status"] == "pending"
        assert result["authority"] == "unavailable"
        assert result["usage_is_final"] is None
        for field in (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cached_input_tokens",
            "reasoning_output_tokens",
            "finished_at_us",
            "run_id",
        ):
            assert result[field] is None


def test_two_attempts_one_run_and_finality(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        for attempt_id, total in [("a", 13), ("b", 14)]:
            conn.execute(
                table.insert().values(
                    **row(
                        attempt_id,
                        run_id="run_snapshot",
                        provider_key_id="key_snapshot",
                        **terminal(output_tokens=total - 10, total_tokens=total),
                    )
                )
            )
        result = conn.execute(
            select(func.count(), func.sum(table.c.total_tokens)).where(
                table.c.owner_user_id == "user_a", table.c.run_id == "run_snapshot"
            )
        ).one()
        assert tuple(result) == (2, 27)
        assert conn.execute(select(table.c.usage_is_final)).scalars().all() == [
            None,
            None,
        ]


def test_attempt_primary_key_rejects_replay_even_across_owners(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(table.insert().values(**row()))
    with pytest.raises(IntegrityError), db.begin() as conn:
        conn.execute(table.insert().values(**row(owner_user_id="user_b")))


def test_erasure_cascades_only_owner_rows(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(table.insert().values(**row("a")))
        conn.execute(table.insert().values(**row("b", owner_user_id="user_b")))
        conn.execute(User.__table__.delete().where(User.__table__.c.id == "user_a"))
        assert conn.execute(select(table.c.attempt_id)).scalars().all() == ["b"]


def test_missing_owner_rejected(db):
    with pytest.raises(IntegrityError), db.begin() as conn:
        conn.execute(
            InferenceUsageAttempt.__table__.insert().values(
                **row(owner_user_id="missing")
            )
        )


def test_zero_and_partial_usage_are_distinct(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(
            table.insert().values(
                **row(
                    "zero",
                    **terminal(input_tokens=0, output_tokens=0, total_tokens=0),
                )
            )
        )
        conn.execute(
            table.insert().values(
                **row(
                    "partial",
                    **terminal(
                        transport_status="cancelled",
                        output_tokens=None,
                        total_tokens=None,
                        usage_is_final=False,
                    ),
                )
            )
        )
        result = dict(
            conn.execute(select(table.c.attempt_id, table.c.total_tokens)).all()
        )
        assert result == {"zero": 0, "partial": None}


def test_reservation_can_be_finalized_without_second_row(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(table.insert().values(**row()))
        conn.execute(
            table.update()
            .where(table.c.attempt_id == "attempt_1")
            .values(started_at_us=110, **terminal(usage_is_final=True))
        )
        result = conn.execute(select(table)).mappings().one()
        assert result["transport_status"] == "completed"
        assert result["total_tokens"] == 13
        assert result["usage_is_final"] is True


def test_terminal_unknown_and_explicit_estimate(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        conn.execute(
            table.insert().values(
                **row("unknown", transport_status="incomplete", finished_at_us=200)
            )
        )
        conn.execute(
            table.insert().values(
                **row("estimate", **terminal(authority="estimated", estimator="v1"))
            )
        )
        result = dict(
            conn.execute(select(table.c.attempt_id, table.c.total_tokens)).all()
        )
        assert result == {"unknown": None, "estimate": 13}


def test_provider_response_id_is_not_attempt_identity(db):
    table = InferenceUsageAttempt.__table__
    with db.begin() as conn:
        for attempt_id in ("a", "b"):
            conn.execute(
                table.insert().values(**row(attempt_id, provider_response_id="same"))
            )
        assert conn.execute(select(func.count()).select_from(table)).scalar_one() == 2


@pytest.mark.parametrize(
    "values",
    [
        {"input_tokens": 0},  # unavailable is not zero
        {"authority": "provider_reported"},
        {"authority": "unknown"},
        {"transport_status": "invented"},
        {"finished_at_us": 200},
        {"transport_status": "completed"},
        {"usage_is_final": True},
        {"started_at_us": 99},
        {"execution_actor_id": "actor_without_epoch"},
        {"invalid_usage_frames": -1},
        terminal(input_tokens=-1),
        terminal(total_tokens=12),
        terminal(total_tokens=None),
        terminal(cached_input_tokens=11),
        terminal(reasoning_output_tokens=4),
        terminal(authority="estimated"),
        terminal(estimator="unexpected"),
    ],
)
def test_invalid_records_rejected(db, values):
    with pytest.raises(IntegrityError), db.begin() as conn:
        conn.execute(InferenceUsageAttempt.__table__.insert().values(**row(**values)))


def test_ddl_compiles_for_supported_dialects():
    for dialect in (mysql.dialect(), postgresql.dialect()):
        ddl = str(CreateTable(InferenceUsageAttempt.__table__).compile(dialect=dialect))
        assert "inference_usage_attempts" in ddl
        assert "ON DELETE CASCADE" in ddl
        assert "ck_iua_total_sum" in ddl


@pytest.mark.parametrize("cache_write", [None, 0, 4])
def test_cache_write_usage_roundtrip(db, cache_write):
    table = InferenceUsageAttempt.__table__

    with db.begin() as conn:
        conn.execute(
            table.insert().values(
                **row(
                    **terminal(
                        cached_input_tokens=6,
                        cache_write_input_tokens=cache_write,
                    )
                )
            )
        )

        result = conn.execute(select(table)).mappings().one()

        assert result["cache_write_input_tokens"] == cache_write
        assert result["input_tokens"] == 10
        assert result["total_tokens"] == 13


@pytest.mark.parametrize(
    "values",
    [
        {"cache_write_input_tokens": 0},
        terminal(cache_write_input_tokens=-1),
        terminal(cache_write_input_tokens=11),
        terminal(cached_input_tokens=6, cache_write_input_tokens=5),
    ],
)
def test_invalid_cache_write_usage_rejected(db, values):
    with pytest.raises(IntegrityError), db.begin() as conn:
        conn.execute(InferenceUsageAttempt.__table__.insert().values(**row(**values)))


def test_cache_write_only_provider_evidence(db):
    table = InferenceUsageAttempt.__table__

    with db.begin() as conn:
        conn.execute(
            table.insert().values(
                **row(
                    **terminal(
                        input_tokens=None,
                        output_tokens=None,
                        total_tokens=None,
                        cache_write_input_tokens=4,
                    )
                )
            )
        )

        result = conn.execute(select(table)).mappings().one()

        assert result["authority"] == "provider_reported"
        assert result["cache_write_input_tokens"] == 4
        assert result["input_tokens"] is None
