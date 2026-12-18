"""The operator command that lists and closes an account's unfinished inference attempts."""

import json

import pytest
from projectdavid_orm import InferenceUsageAttempt, User
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.daemons import recover_inference_attempts as command


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    try:
        for model in (User, InferenceUsageAttempt):
            model.__table__.create(engine)
        sessions = sessionmaker(engine)
        monkeypatch.setattr(command, "SessionLocal", sessions)
        with sessions() as db:
            db.add_all([User(id="owner"), User(id="other")])
            for attempt_id, owner, status, finished in (
                ("attempt_open", "owner", "streaming", None),
                ("attempt_done", "owner", "completed", 3),
                ("attempt_other", "other", "streaming", None),
            ):
                db.add(
                    InferenceUsageAttempt(
                        attempt_id=attempt_id,
                        owner_user_id=owner,
                        provider="bedrock",
                        requested_model="bedrock/model",
                        upstream_model="model",
                        transport_status=status,
                        created_at_us=1,
                        started_at_us=2,
                        finished_at_us=finished,
                        **(
                            {}
                            if finished is None
                            else {
                                "authority": "provider_reported",
                                "provider_response_id": "response",
                                "usage_is_final": True,
                                "input_tokens": 3,
                                "output_tokens": 2,
                                "total_tokens": 5,
                            }
                        ),
                    )
                )
            db.commit()
        yield sessions
    finally:
        engine.dispose()


def _status(sessions, attempt_id):
    with sessions() as db:
        return db.get(InferenceUsageAttempt, attempt_id).transport_status


def _lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_lists_only_the_owners_unfinished_attempts_and_changes_nothing(factory, capsys):
    command.main(["--owner-id", "owner"])
    (shown,) = _lines(capsys)
    assert shown["attempt_id"] == "attempt_open"
    assert shown["transport_status"] == "streaming"
    assert shown["mode"] == "dry-run"
    command.main(["--owner-id", "owner", "--attempt-id", "attempt_open"])
    assert [line["mode"] for line in _lines(capsys)] == ["dry-run"]
    assert _status(factory, "attempt_open") == "streaming"


def test_closes_one_attempt_only_with_the_proof_flag(factory, capsys):
    with pytest.raises(SystemExit):
        command.main(["--owner-id", "owner", "--confirmed-inactive"])
    capsys.readouterr()
    command.main(
        ["--owner-id", "owner", "--attempt-id", "attempt_open", "--confirmed-inactive"]
    )
    assert _lines(capsys) == [
        {"attempt_id": "attempt_open", "closed": True, "mode": "apply"}
    ]
    with factory() as db:
        row = db.get(InferenceUsageAttempt, "attempt_open")
        assert row.transport_status == "incomplete"
        assert row.total_tokens is None and row.authority == "unavailable"
    # A finished attempt keeps its observation; another owner's is out of reach.
    command.main(
        ["--owner-id", "owner", "--attempt-id", "attempt_done", "--confirmed-inactive"]
    )
    assert _lines(capsys)[0]["closed"] is False
    assert _status(factory, "attempt_done") == "completed"
    with pytest.raises(SystemExit):
        command.main(
            [
                "--owner-id",
                "owner",
                "--attempt-id",
                "attempt_other",
                "--confirmed-inactive",
            ]
        )
    assert capsys.readouterr().out.startswith("RECOVERY BLOCKED (UsageNotFound)")
    assert _status(factory, "attempt_other") == "streaming"
