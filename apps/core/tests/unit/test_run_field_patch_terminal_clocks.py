"""A field patch never writes a run's terminal clocks; only a status transition does (GAP-13)."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.entities_api.services import runs_service
from src.api.entities_api.services.runs_service import (
    MUTABLE_RUN_FIELDS,
    TERMINAL_TIMESTAMP_FIELDS,
    RunService,
)


class FakeSession:
    """One run row and a count of the commits made on it."""

    def __init__(self, run):
        self.run = run
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self.run

    def commit(self):
        self.commits += 1

    def refresh(self, _):
        pass


@pytest.fixture
def run_session(monkeypatch):
    run = SimpleNamespace(
        id="run_1",
        user_id="owner",
        status="in_progress",
        started_at=None,
        completed_at=None,
        failed_at=None,
        last_error=None,
        incomplete_details=None,
        current_turn=None,
        meta_data={},
    )
    session = FakeSession(run)
    monkeypatch.setattr(runs_service, "SessionLocal", lambda: session)
    monkeypatch.setattr(RunService, "_to_read_model", lambda self, row: row)
    return session


def test_the_terminal_clocks_are_not_patchable_fields():
    assert TERMINAL_TIMESTAMP_FIELDS == {"completed_at", "failed_at"}
    assert not TERMINAL_TIMESTAMP_FIELDS & MUTABLE_RUN_FIELDS


@pytest.mark.parametrize("field", sorted(TERMINAL_TIMESTAMP_FIELDS))
@pytest.mark.parametrize("owner", ["owner", None], ids=["user-facing", "internal"])
def test_a_patch_that_carries_a_terminal_clock_is_refused_whole(
    run_session, field, owner
):
    with pytest.raises(HTTPException) as refused:
        RunService().update_run_fields(
            "run_1", user_id=owner, current_turn=3, **{field: 1_700_000_000}
        )

    assert refused.value.status_code == 422
    run = run_session.run
    assert getattr(run, field) is None and run.current_turn is None
    assert run_session.commits == 0


def test_a_refusal_does_not_reveal_whether_the_run_exists(monkeypatch):
    def unexpected_session():
        pytest.fail("A terminal clock must be refused before a session is opened")

    monkeypatch.setattr(runs_service, "SessionLocal", unexpected_session)

    with pytest.raises(HTTPException) as refused:
        RunService().update_run_fields("run_unknown", user_id="anyone", completed_at=1)

    assert refused.value.status_code == 422


def test_the_lifecycle_fields_the_engine_patches_are_still_stored(run_session):
    # The engine's own write carries no caller; the turn counter is the engine's (INV-AUT-14).
    RunService().update_run_fields(
        "run_1",
        started_at=1_700_000_000,
        current_turn=2,
        last_error="boom",
        incomplete_details={"reason": "max_turns"},
        meta_data={"k": "v"},
    )

    run = run_session.run
    assert (run.started_at, run.current_turn, run.last_error) == (
        1_700_000_000,
        2,
        "boom",
    )
    assert run.incomplete_details == {"reason": "max_turns"}
    assert run.meta_data == {"k": "v"}
    assert run.completed_at is None and run.failed_at is None
    assert run_session.commits == 1


def test_a_client_patch_still_stores_the_fields_a_client_may_write(run_session):
    RunService().update_run_fields(
        "run_1",
        user_id="owner",
        started_at=1_700_000_000,
        last_error="boom",
        incomplete_details="max_turns",
        meta_data={"k": "v"},
    )

    run = run_session.run
    assert (run.started_at, run.current_turn, run.last_error) == (
        1_700_000_000,
        None,
        "boom",
    )
    assert run.incomplete_details == "max_turns"
    assert run.meta_data == {"k": "v"}
    assert run_session.commits == 1


def test_a_client_patch_that_names_the_turn_counter_is_refused_whole(run_session):
    with pytest.raises(HTTPException) as refused:
        RunService().update_run_fields(
            "run_1", user_id="owner", started_at=1_700_000_000, current_turn=0
        )

    assert refused.value.status_code == 422
    run = run_session.run
    assert run.started_at is None and run.current_turn is None
    assert run_session.commits == 0
