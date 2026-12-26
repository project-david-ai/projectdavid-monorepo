"""Thread updates reach the database, reads report the owner, creation needs no list (INV-CNV-01)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from projectdavid_common import ValidationInterface

from src.api.entities_api.services import threads_service
from src.api.entities_api.services.threads_service import ThreadService


@pytest.fixture(autouse=True)
def _no_erasure_fence(monkeypatch):
    """The sessions here are doubles; the fence has its own proofs (INV-IAM-04)."""
    monkeypatch.setattr(threads_service, "fence_write", lambda *args, **kwargs: None)


validator = ValidationInterface()
THREADS = "src.api.entities_api.services.threads_service"


def _session(thread):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = thread
    context = MagicMock()
    context.__enter__.return_value = db
    context.__exit__.return_value = False
    return db, context


def _thread(meta_data, owner_id="user_owner"):
    return SimpleNamespace(
        id="thread_1",
        created_at=1,
        meta_data=meta_data,
        object="thread",
        tool_resources={},
        owner_id=owner_id,
        participants=[],
    )


def test_update_thread_assigns_a_new_metadata_object_so_the_orm_sees_the_change():
    stored = {"first": 1}
    thread = _thread(stored)
    _, context = _session(thread)

    with patch(f"{THREADS}.SessionLocal", return_value=context):
        ThreadService().update_thread(
            "thread_1",
            validator.ThreadUpdate(meta_data={"second": 2}),
            user_id="user_owner",
        )

    assert thread.meta_data == {"first": 1, "second": 2}
    assert thread.meta_data is not stored  # an in-place update is invisible to the ORM
    assert stored == {"first": 1}  # the object the ORM loaded is left as it was


def test_update_thread_reads_metadata_kept_as_a_json_string():
    thread = _thread(json.dumps({"first": 1}))
    _, context = _session(thread)

    with patch(f"{THREADS}.SessionLocal", return_value=context):
        ThreadService().update_thread(
            "thread_1",
            validator.ThreadUpdate(meta_data={"second": 2}),
            user_id="user_owner",
        )

    assert thread.meta_data == {"first": 1, "second": 2}


def test_the_detailed_read_reports_the_owner():
    read = ThreadService()._create_thread_read_detailed(
        _thread({}, owner_id="user_owner")
    )
    assert read.owner_id == "user_owner"


def test_a_thread_without_a_recorded_owner_reports_none():
    read = ThreadService()._create_thread_read_detailed(_thread({}, owner_id=None))
    assert read.owner_id is None


def test_create_thread_without_participants_holds_its_creator_alone():
    creator = SimpleNamespace(id="user_creator")
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value.first.return_value = creator
    added = []
    db.add.side_effect = added.append
    context = MagicMock()
    context.__enter__.return_value = db
    context.__exit__.return_value = False

    class Row(SimpleNamespace):
        def __init__(self, **values):
            super().__init__(participants=[], **values)

    with (
        patch(f"{THREADS}.SessionLocal", return_value=context),
        patch(f"{THREADS}.Thread", Row),
        patch.object(
            ThreadService,
            "_create_thread_read_detailed",
            lambda self, row, viewer_id: SimpleNamespace(participants=row.participants),
        ),
    ):
        read = ThreadService().create_thread(
            validator.ThreadCreate(), user_id="user_creator"
        )

    assert [user.id for user in read.participants] == ["user_creator"]
    assert added[0].owner_id == "user_creator"
