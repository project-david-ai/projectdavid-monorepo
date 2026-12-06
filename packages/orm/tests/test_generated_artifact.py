import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError

from projectdavid_orm import (
    Action,
    Base,
    File,
    GeneratedArtifact,
    Message,
    OrmInterface,
    Run,
    User,
)


@pytest.fixture
def connection():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection, _):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Run.__table__,
            Action.__table__,
            File.__table__,
            Message.__table__,
            GeneratedArtifact.__table__,
        ],
    )
    try:
        with engine.begin() as conn:
            conn.execute(User.__table__.insert(), {"id": "user_test"})
            conn.execute(
                Run.__table__.insert(),
                {
                    "id": "run_test",
                    "user_id": "user_test",
                    "assistant_id": "asst_test",
                    "thread_id": "thread_test",
                    "object": "thread.run",
                    "status": "completed",
                },
            )
            conn.execute(
                Action.__table__.insert(),
                {"id": "action_test", "run_id": "run_test"},
            )
            conn.execute(
                File.__table__.insert(),
                {
                    "id": "file_test",
                    "user_id": "user_test",
                    "filename": "sales.csv",
                    "purpose": "assistants",
                    "bytes": 10,
                },
            )
            conn.execute(
                Message.__table__.insert(),
                {
                    "id": "msg_test",
                    "thread_id": "thread_test",
                    "run_id": "run_test",
                    "content": "File generated.",
                    "role": "assistant",
                    "object": "thread.message",
                    "created_at": 1,
                    "sequence_no": 1,
                },
            )
            yield conn
    finally:
        engine.dispose()


def insert_artifact(connection, message_id=None):
    connection.execute(
        GeneratedArtifact.__table__.insert(),
        {
            "action_id": "action_test",
            "file_id": "file_test",
            "message_id": message_id,
        },
    )


def test_public_export_and_metadata():
    assert OrmInterface.GeneratedArtifact is GeneratedArtifact
    table = GeneratedArtifact.__table__
    assert Base.metadata.tables["generated_artifacts"] is table
    assert set(table.columns.keys()) == {
        "action_id",
        "file_id",
        "message_id",
        "created_at",
    }
    assert [column.name for column in table.primary_key] == ["action_id", "file_id"]


def test_artifact_can_exist_before_assistant_message(connection):
    insert_artifact(connection)
    table = GeneratedArtifact.__table__
    row = connection.execute(select(table)).one()
    assert row.message_id is None
    assert row.created_at is not None
    connection.execute(table.update().values(message_id="msg_test"))
    assert connection.execute(select(table.c.message_id)).scalar_one() == "msg_test"


def test_duplicate_action_file_is_rejected(connection):
    insert_artifact(connection)
    with pytest.raises(IntegrityError), connection.begin_nested():
        insert_artifact(connection, "msg_test")
    assert len(connection.execute(select(GeneratedArtifact.__table__)).all()) == 1


@pytest.mark.parametrize(
    ("column", "missing_id"),
    [("action_id", "missing"), ("file_id", "missing"), ("message_id", "missing")],
)
def test_missing_reference_is_rejected(connection, column, missing_id):
    values = {"action_id": "action_test", "file_id": "file_test", "message_id": None}
    values[column] = missing_id
    with pytest.raises(IntegrityError), connection.begin_nested():
        connection.execute(GeneratedArtifact.__table__.insert(), values)


def test_message_deletion_preserves_artifact(connection):
    insert_artifact(connection, "msg_test")
    connection.execute(Message.__table__.delete())
    row = connection.execute(select(GeneratedArtifact.__table__)).one()
    assert row.message_id is None
    assert row.file_id == "file_test"


@pytest.mark.parametrize("parent", [Action, File, Run, User])
def test_parent_hard_deletion_removes_association(connection, parent):
    insert_artifact(connection, "msg_test")
    connection.execute(parent.__table__.delete())
    assert connection.execute(select(GeneratedArtifact.__table__)).first() is None
    if parent in (Action, Run):
        assert (
            connection.execute(select(File.__table__.c.id)).scalar_one() == "file_test"
        )


def test_file_soft_deletion_preserves_association(connection):
    insert_artifact(connection, "msg_test")
    connection.execute(File.__table__.update().values(deleted_at=123))
    assert (
        connection.execute(select(GeneratedArtifact.__table__.c.file_id)).scalar_one()
        == "file_test"
    )
