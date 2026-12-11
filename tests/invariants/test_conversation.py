"""Conversation context: Thread, Message, Scratchpad."""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from projectdavid_orm import Message, Thread
from src.api.entities_api.routers.threads_router import (
    get_thread,
    list_user_thread_records,
    list_user_threads,
)
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.scratchpad_resource_service import (
    ScratchpadResourceService,
)
from src.api.entities_api.services.threads_service import ThreadService

from invariant_support import gap, http_status, outcome, principal

validator = ValidationInterface()


def _message(thread, *, content="hello", role="user", **extra):
    return validator.MessageCreate(
        content=content,
        thread_id=thread.id,
        assistant_id="asst_any",
        role=role,
        **extra,
    )


# --- Thread aggregate ----------------------------------------------------------------------


def _stored_thread(db, thread_id):
    db.expire_all()
    return db.query(Thread).filter(Thread.id == thread_id).first()


def _metadata(row):
    value = row.meta_data
    return json.loads(value) if isinstance(value, str) else value


@pytest.mark.invariant("INV-CNV-01")
@pytest.mark.parametrize("operation", ["delete", "update", "update_metadata"])
def test_only_the_thread_owner_changes_or_deletes_a_thread(db, make, operation):
    owner, participant, stranger = make.user(), make.user(), make.user()
    thread_id = make.thread(owner, participants=[participant]).id
    service = ThreadService()

    def act(user_id, target=thread_id):
        if operation == "delete":
            return service.delete_thread(target, user_id=user_id)
        if operation == "update":
            return service.update_thread(
                target, validator.ThreadUpdate(meta_data={"k": "v"}), user_id=user_id
            )
        return service.update_thread_metadata(target, {"k": "v"}, user_id=user_id)

    # A participant is not the owner, and neither is a stranger.
    assert http_status(act, participant.id) == 403
    assert http_status(act, stranger.id) == 403
    assert http_status(act, owner.id, target="thread_missing") == 404
    assert _metadata(_stored_thread(db, thread_id)) == {}

    assert http_status(act, owner.id) is None
    stored = _stored_thread(db, thread_id)
    if operation == "delete":
        assert stored is None
    else:
        assert _metadata(stored) == {"k": "v"}


@pytest.mark.invariant("INV-CNV-01")
def test_thread_ownership_is_fixed_at_creation_and_includes_the_creator(db, make):
    owner, other = make.user(), make.user()
    created = ThreadService().create_thread(
        validator.ThreadCreate(participant_ids=[other.id]), user_id=owner.id
    )
    assert _stored_thread(db, created.id).owner_id == owner.id
    assert {p.id for p in created.participants} == {owner.id, other.id}
    assert "owner_id" not in validator.ThreadUpdate.model_fields
    assert (
        http_status(
            ThreadService().create_thread,
            validator.ThreadCreate(participant_ids=["user_missing"]),
            user_id=owner.id,
        )
        == 400
    )


@pytest.mark.invariant("INV-CNV-01")
@gap("GAP-11", "PUT /v1/threads/{id} drops every metadata change after the first")
def test_every_accepted_thread_update_is_persisted(db, make):
    owner = make.user()
    thread_id = make.thread(owner).id
    service = ThreadService()
    service.update_thread(
        thread_id, validator.ThreadUpdate(meta_data={"first": 1}), user_id=owner.id
    )
    answer = service.update_thread(
        thread_id, validator.ThreadUpdate(meta_data={"second": 2}), user_id=owner.id
    )
    stored = _metadata(_stored_thread(db, thread_id))
    assert stored == {
        "first": 1,
        "second": 2,
    }, f"stored {stored}, answered {answer.meta_data}"


@pytest.mark.invariant("INV-CNV-01")
@gap("GAP-12", "the detailed thread read never reports the thread's owner")
def test_the_detailed_thread_read_reports_the_owner(db, make):
    owner = make.user()
    thread = make.thread(owner)
    read = ThreadService().get_thread(thread.id, user_id=owner.id)
    assert read.owner_id == owner.id


@pytest.mark.invariant("INV-CNV-02")
def test_the_owner_and_participants_can_read_their_thread(db, make):
    owner, participant = make.user(), make.user()
    thread = make.thread(owner, participants=[participant])
    for reader in (owner, participant):
        status, read = outcome(
            get_thread, thread.id, db=db, auth_key=principal(reader.id)
        )
        assert status is None and read.id == thread.id


def _refusal(call, *args, **kwargs):
    """The (status, detail) a route refuses with; a route that answers fails the test."""
    try:
        answer = call(*args, **kwargs)
    except HTTPException as exc:
        return exc.status_code, exc.detail
    raise AssertionError(f"answered {getattr(answer, 'id', answer)!r}")


@pytest.mark.invariant("INV-CNV-02")
@pytest.mark.parametrize("owner_recorded", [True, False])
def test_a_stranger_cannot_read_a_thread(db, make, owner_recorded):
    """GAP-01, closed: a stranger's read answers exactly like a missing thread."""
    owner, participant, stranger = make.user(), make.user(), make.user()
    thread = make.thread(owner, participants=[participant])
    if not owner_recorded:  # threads from before owner_id existed
        thread.owner_id = None
        db.commit()
    missing = _refusal(
        get_thread, "thread_missing", db=db, auth_key=principal(stranger.id)
    )
    assert missing[0] == 404
    assert (
        _refusal(get_thread, thread.id, db=db, auth_key=principal(stranger.id))
        == missing
    )
    for reader in (owner, participant):
        status, read = outcome(
            get_thread, thread.id, db=db, auth_key=principal(reader.id)
        )
        assert status is None and read.id == thread.id


@pytest.mark.invariant("INV-CNV-03")
def test_a_user_lists_their_own_threads(db, make):
    owner, other = make.user(), make.user()
    mine = make.thread(owner)
    make.thread(other)
    status, ids = outcome(
        list_user_threads, owner.id, db=db, auth_key=principal(owner.id)
    )
    assert status is None and ids == [mine.id]


@pytest.mark.invariant("INV-CNV-03")
@gap("GAP-02", "GET /v1/threads/user/{user_id}[/records] lists any user's threads")
@pytest.mark.parametrize("route", [list_user_threads, list_user_thread_records])
def test_a_user_cannot_enumerate_another_users_threads(db, make, route):
    victim, attacker = make.user(), make.user()
    victims_thread = make.thread(victim)
    status, listed = outcome(route, victim.id, db=db, auth_key=principal(attacker.id))
    leaked = [getattr(item, "id", item) for item in (listed or [])]
    assert status in (403, 404) or victims_thread.id not in leaked, leaked


# --- Message entity (inside the Thread aggregate) -------------------------------------------


@pytest.mark.invariant("INV-CNV-04")
def test_messages_are_read_and_written_only_by_the_thread_owner(db, make):
    owner, participant, stranger = make.user(), make.user(), make.user()
    thread = make.thread(owner, participants=[participant])
    service = MessageService()
    created = service.create_message(_message(thread), user_id=owner.id)

    for outsider in (participant, stranger):
        assert http_status(service.create_message, _message(thread), outsider.id) == 403
        assert http_status(service.list_messages, thread.id, outsider.id) == 403
        assert http_status(service.retrieve_message, created.id, outsider.id) == 403
        assert http_status(service.delete_message, created.id, outsider.id) == 403
        assert (
            http_status(service.get_formatted_messages, thread.id, user_id=outsider.id)
            == 403
        )

    missing = _message(thread)
    missing.thread_id = "thread_missing"
    assert http_status(service.create_message, missing, owner.id) == 404
    assert http_status(service.retrieve_message, "message_missing", owner.id) == 404

    listed = service.list_messages(thread.id, owner.id)
    assert [m.id for m in listed.data] == [created.id]
    assert db.query(Message).count() == 1  # the refused writes persisted nothing


@pytest.mark.invariant("INV-CNV-05")
def test_attachments_must_reference_owned_live_files(db, make):
    owner, other = make.user(), make.user()
    thread = make.thread(owner)
    own_file = make.file(owner)
    foreign_file = make.file(other)
    deleted_file = make.file(owner, deleted=True)
    service = MessageService()

    def attach(*attachments):
        return http_status(
            service.create_message,
            _message(thread, attachments=list(attachments)),
            owner.id,
        )

    assert attach({"type": "image", "file_id": foreign_file.id}) == 404
    assert attach({"type": "image", "file_id": deleted_file.id}) == 404
    assert attach({"type": "image", "file_id": "file_missing"}) == 404
    assert attach({"type": "image"}) == 422
    assert db.query(Message).count() == 0
    assert attach({"type": "image", "file_id": own_file.id}) is None
    assert db.query(Message).count() == 1


@pytest.mark.invariant("INV-CNV-06")
def test_reserved_web_media_metadata_cannot_be_written_by_clients(db, make):
    owner = make.user()
    thread = make.thread(owner)
    forged = _message(
        thread, meta_data={"web_media": {"run_id": "run_x", "results": []}}
    )
    assert http_status(MessageService().create_message, forged, owner.id) == 422
    assert db.query(Message).count() == 0


@pytest.mark.invariant("INV-CNV-07")
@gap("GAP-03", "a message's sender_id is taken from the request body")
def test_a_user_message_is_attributed_to_the_authenticated_principal(db, make):
    owner, victim = make.user(), make.user()
    thread = make.thread(owner)
    status, created = outcome(
        MessageService().create_message,
        _message(thread, sender_id=victim.id),
        owner.id,
    )
    # Either the forged attribution is refused, or the server overrides it.
    assert status in (400, 403, 422) or created.sender_id in (
        None,
        owner.id,
    ), f"message persisted as sent by {created.sender_id}"


@pytest.mark.invariant("INV-CNV-08")
def test_messages_list_in_persistence_order_not_clock_order(db, make):
    owner = make.user()
    thread = make.thread(owner)
    service = MessageService()
    ids = [
        service.create_message(_message(thread, content=f"m{i}"), owner.id).id
        for i in range(3)
    ]
    # Skew the wall clock backwards: ordering must still follow sequence_no.
    rows = {m.id: m for m in db.query(Message).all()}
    for offset, message_id in enumerate(ids):
        rows[message_id].created_at = 10_000 - offset
    db.commit()
    sequence = [rows[i].sequence_no for i in ids]
    assert sequence == sorted(sequence) and len(set(sequence)) == len(sequence)

    ascending = service.list_messages(thread.id, owner.id, order="asc")
    descending = service.list_messages(thread.id, owner.id, order="desc")
    assert [m.id for m in ascending.data] == ids
    assert [m.id for m in descending.data] == list(reversed(ids))
    limited = service.list_messages(thread.id, owner.id, limit=2)
    assert [m.id for m in limited.data] == ids[:2] and limited.has_more is True


# --- Scratchpad aggregate --------------------------------------------------------------------


@pytest.mark.invariant("INV-CNV-09")
def test_a_thread_has_at_most_one_scratchpad_owned_by_the_thread_owner(
    db, make, session_factory
):
    owner, stranger = make.user(), make.user()
    thread = make.thread(owner)
    service = ScratchpadResourceService(session_factory=session_factory)
    request = validator.ScratchpadCreate(thread_id=thread.id)

    assert http_status(service.create_scratchpad, request, user_id=stranger.id) == 404
    created = service.create_scratchpad(request, user_id=owner.id)
    assert created.owner_id == owner.id and created.thread_id == thread.id
    assert http_status(service.create_scratchpad, request, user_id=owner.id) == 409
    assert (
        http_status(service.retrieve_scratchpad, created.id, user_id=stranger.id) == 404
    )
