"""A message that arrives over HTTP is attributed to the authenticated caller (INV-CNV-07)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from projectdavid_common import ValidationInterface

import src.api.entities_api.services.message_service as message_module
from src.api.entities_api.services.message_service import MessageService


@pytest.fixture(autouse=True)
def _no_erasure_fence(monkeypatch):
    """The sessions here are doubles; the fence has its own proofs (INV-IAM-04)."""
    monkeypatch.setattr(message_module, "fence_write", lambda *args, **kwargs: None)


validator = ValidationInterface()


@pytest.fixture
def stored(monkeypatch):
    """Run the service against a stub session; collect the rows it adds."""
    rows = []
    session = MagicMock()
    db = session.__enter__.return_value
    db.add.side_effect = rows.append
    db.refresh.side_effect = lambda row: None
    monkeypatch.setattr(message_module, "SessionLocal", lambda: session)
    monkeypatch.setattr(
        MessageService,
        "_assert_thread_owner",
        lambda self, db, thread_id, user_id: None,
    )
    monkeypatch.setattr(
        MessageService,
        "_assert_attachment_owners",
        staticmethod(lambda db, attachments, user_id: None),
    )
    # Which Assistant a message may name is proved on its own (INV-AUT-15).
    monkeypatch.setattr(
        MessageService,
        "_assert_may_name_assistant",
        staticmethod(lambda db, assistant_id, user_id, is_protected_key: None),
    )
    monkeypatch.setattr(
        validator.MessageRead,
        "model_validate",
        classmethod(lambda cls, row: SimpleNamespace(sender_id=row.sender_id)),
    )
    monkeypatch.setattr(MessageService, "_prepare_for_read", lambda self, row: row)
    return rows


def _body(role="user", sender_id="user_victim"):
    return validator.MessageCreate(
        content="hello",
        thread_id="thread_1",
        assistant_id="asst_1",
        role=role,
        sender_id=sender_id,
    )


@pytest.mark.parametrize("role", ["user", "assistant", "system", "tool", "platform"])
def test_create_message_records_the_caller_whatever_the_body_names(stored, role):
    MessageService().create_message(_body(role=role), user_id="user_caller")
    assert [row.sender_id for row in stored] == ["user_caller"]


def test_create_message_records_the_caller_when_the_body_names_nobody(stored):
    MessageService().create_message(_body(sender_id=None), user_id="user_caller")
    assert [row.sender_id for row in stored] == ["user_caller"]


@pytest.mark.parametrize("role", ["user", "assistant"])
def test_the_http_assistant_route_records_the_caller_whatever_the_body_names(
    stored, role
):
    MessageService().save_assistant_message_chunk(
        "thread_1", "hello", role, "asst_1", "user_victim", True, user_id="user_caller"
    )
    assert [row.sender_id for row in stored] == ["user_caller"]


def test_the_run_engine_records_the_assistant_it_names(stored):
    MessageService().save_assistant_message_chunk(
        "thread_1", "answer", "assistant", "asst_1", "asst_1", True
    )
    assert [row.sender_id for row in stored] == ["asst_1"]


def test_the_trusted_internal_path_keeps_the_sender_it_is_given(stored):
    MessageService().create_message_internal(_body(role="platform", sender_id="system"))
    assert [row.sender_id for row in stored] == ["system"]


def test_a_tool_output_submitted_over_http_records_the_caller(stored):
    MessageService().submit_tool_output(_body(role="tool"), user_id="user_caller")
    assert [(row.role, row.sender_id) for row in stored] == [("tool", "user_caller")]


def test_a_tool_output_records_the_caller_when_the_body_names_nobody(stored):
    MessageService().submit_tool_output(
        _body(role="tool", sender_id=None), user_id="user_caller"
    )
    assert [row.sender_id for row in stored] == ["user_caller"]


def test_the_trusted_internal_tool_output_path_records_no_sender(stored):
    MessageService().submit_tool_output_internal(_body(role="tool"))
    assert [row.sender_id for row in stored] == [None]
