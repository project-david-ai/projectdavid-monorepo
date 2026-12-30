"""Conversation context: Thread, Message, Scratchpad."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from projectdavid_common import ValidationInterface
from projectdavid_orm import Message, Thread
from sqlalchemy import create_engine, event
from src.api.entities_api.routers.threads_router import (
    create_thread,
    get_thread,
    list_user_thread_records,
    list_user_threads,
)
from src.api.entities_api.routers.messages_router import (
    create_message as create_route,
)
from src.api.entities_api.routers.messages_router import (
    save_assistant_message,
    submit_tool_response,
)
from src.api.entities_api.services import threads_service
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.scratchpad_resource_service import (
    ScratchpadResourceService,
)
from src.api.entities_api.services.threads_service import ThreadService

from invariant_support import answer, http_status, outcome, principal

validator = ValidationInterface()


def _message(thread, *, content="hello", role="user", assistant_id="asst_any", **extra):
    """A message for ``thread``. One that is written must name an Assistant its writer may use
    (INV-AUT-15), so those tests pass a real one; a refused write never reaches that check.
    """
    return validator.MessageCreate(
        content=content,
        thread_id=thread.id,
        assistant_id=assistant_id,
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


@pytest.mark.invariant("INV-CNV-01", "INV-IAM-08")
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

    # A participant can see the thread, so they are told the truth: it is not theirs to change.
    assert http_status(act, participant.id) == 403
    # A stranger is told exactly what a missing thread is told, in the same words (GAP-10).
    missing = answer(
        act, stranger.id, target="thread_missing", asked=("thread_missing",)
    )
    assert missing == (404, "Thread not found")
    assert answer(act, stranger.id, asked=(thread_id,)) == missing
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
    # A thread created without participants has its creator alone.
    alone = ThreadService().create_thread(validator.ThreadCreate(), user_id=owner.id)
    assert {p.id for p in alone.participants} == {owner.id}
    assert _stored_thread(db, alone.id).owner_id == owner.id
    assert (
        http_status(
            ThreadService().create_thread,
            validator.ThreadCreate(participant_ids=["user_missing"]),
            user_id=owner.id,
        )
        == 400
    )


@pytest.mark.invariant("INV-CNV-01")
@pytest.mark.parametrize("operation", ["update", "update_metadata"])
def test_every_accepted_thread_update_is_persisted(db, make, operation):
    """GAP-11, closed: the second and every later metadata change is stored too."""
    owner = make.user()
    thread_id = make.thread(owner).id
    service = ThreadService()

    def change(**metadata):
        if operation == "update":
            update = validator.ThreadUpdate(meta_data=metadata)
            return service.update_thread(thread_id, update, user_id=owner.id)
        return service.update_thread_metadata(thread_id, metadata, user_id=owner.id)

    change(first=1)
    answer = change(second=2)
    stored = _metadata(_stored_thread(db, thread_id))
    assert stored == {
        "first": 1,
        "second": 2,
    }, f"stored {stored}, answered {answer.meta_data}"
    assert answer.meta_data == stored


@pytest.mark.invariant("INV-CNV-01")
def test_a_thread_keeps_the_metadata_it_is_created_with(db, make):
    """Side finding (003 T018): metadata sent at creation is stored, not acknowledged and
    dropped."""
    owner = make.user()
    service = ThreadService()
    sent = {"title": "plan", "nested": {"draft": True}}
    created = service.create_thread(
        validator.ThreadCreate(meta_data=sent), user_id=owner.id
    )
    assert created.meta_data == sent
    assert _metadata(_stored_thread(db, created.id)) == sent
    assert service.get_thread(created.id, user_id=owner.id).meta_data == sent
    # A request without metadata still stores an empty mapping.
    bare = service.create_thread(validator.ThreadCreate(), user_id=owner.id)
    assert _metadata(_stored_thread(db, bare.id)) == {}


@pytest.mark.invariant("INV-CNV-01")
def test_a_participant_list_sent_with_an_update_is_stored(db, make):
    """Side finding (003 T019): the owner's list replaces the participants and the owner
    stays one; a refused list changes nothing, not even what was sent with it."""
    owner, first, second, stranger = (make.user() for _ in range(4))
    thread_id = make.thread(owner).id
    service = ThreadService()

    def update(user_id=owner.id, **fields):
        return service.update_thread(
            thread_id, validator.ThreadUpdate(**fields), user_id=user_id
        )

    def stored_participants():
        return {user.id for user in _stored_thread(db, thread_id).participants}

    answer = update(participant_ids=[first.id])
    assert {p.id for p in answer.participants} == {owner.id, first.id}
    assert stored_participants() == {owner.id, first.id}
    assert service.get_thread(thread_id, user_id=first.id).id == thread_id

    # The list replaces the participants; a repeated id counts once; the owner stays.
    update(participant_ids=[second.id, second.id])
    assert stored_participants() == {owner.id, second.id}
    assert http_status(service.get_thread, thread_id, user_id=first.id) == 404

    # An update that does not name participants (or sends None, as the SDK does) keeps them.
    update(meta_data={"k": 1})
    update(participant_ids=None, tool_resources={"t": 2})
    assert stored_participants() == {owner.id, second.id}

    # An unknown id is refused, and the metadata sent with it is not stored either.
    refused = http_status(
        update, participant_ids=[first.id, "user_missing"], meta_data={"lost": 1}
    )
    assert refused == 400
    assert stored_participants() == {owner.id, second.id}
    assert _metadata(_stored_thread(db, thread_id)) == {"k": 1}

    # Only the owner changes the participants: a participant is told so (403), and a stranger
    # is told what a missing thread is told (404).
    assert http_status(update, second.id, participant_ids=[stranger.id]) == 403
    assert http_status(update, stranger.id, participant_ids=[stranger.id]) == 404
    assert stored_participants() == {owner.id, second.id}

    # An empty list leaves the owner alone.
    update(participant_ids=[])
    assert stored_participants() == {owner.id}
    assert _stored_thread(db, thread_id).owner_id == owner.id


@pytest.mark.invariant("INV-CNV-01")
def test_the_create_route_answers_a_refused_participant_list_with_its_refusal(db, make):
    """Side finding (003 T024): the route does not turn the service's 400 into a 500, and
    a list it accepts is stored with the metadata sent along."""
    owner, other = make.user(), make.user()
    auth_key = principal(owner.id)
    refused = outcome(
        create_thread,
        validator.ThreadCreate(participant_ids=[other.id, "user_missing"]),
        db=db,
        auth_key=auth_key,
    )
    assert refused[0] == 400
    assert db.query(Thread).count() == 0

    created = create_thread(
        validator.ThreadCreate(participant_ids=[other.id], meta_data={"k": 1}),
        db=db,
        auth_key=auth_key,
    )
    stored = _stored_thread(db, created.id)
    assert {user.id for user in stored.participants} == {owner.id, other.id}
    assert _metadata(stored) == {"k": 1}


@pytest.mark.invariant("INV-CNV-01")
def test_an_update_applies_only_the_fields_of_the_update_schema(db, make):
    """Side finding (003 T020): a field added to the update schema later, or smuggled in
    by a subclass, is not written to the thread row (the owner is never reassigned)."""
    owner, thief = make.user(), make.user()
    thread_id = make.thread(owner).id

    class Widened(validator.ThreadUpdate):
        owner_id: str | None = None

    ThreadService().update_thread(
        thread_id,
        Widened(owner_id=thief.id, meta_data={"k": 1}),
        user_id=owner.id,
    )
    stored = _stored_thread(db, thread_id)
    assert stored.owner_id == owner.id
    assert _metadata(stored) == {"k": 1}


@pytest.mark.invariant("INV-CNV-01")
def test_the_detailed_thread_read_reports_the_owner(db, make):
    """GAP-12, closed: every detailed read names the owner, whoever reads it."""
    owner, participant = make.user(), make.user()
    service = ThreadService()
    created = service.create_thread(
        validator.ThreadCreate(participant_ids=[participant.id]), user_id=owner.id
    )
    reads = {
        "create": created,
        "get as the owner": service.get_thread(created.id, user_id=owner.id),
        "get as a participant": service.get_thread(created.id, user_id=participant.id),
        "update": service.update_thread(
            created.id, validator.ThreadUpdate(meta_data={"k": 1}), user_id=owner.id
        ),
        "update metadata": service.update_thread_metadata(
            created.id, {"k": 2}, user_id=owner.id
        ),
    }
    assert {name: read.owner_id for name, read in reads.items()} == {
        name: owner.id for name in reads
    }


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


LISTINGS = [list_user_threads, list_user_thread_records]


def _listed(route, db, user, **options):
    """The ids of the listing that ``user``'s own key is answered."""
    status, listed = outcome(
        route, user.id, db=db, auth_key=principal(user.id), **options
    )
    assert status is None
    return [getattr(item, "id", item) for item in listed]


@pytest.mark.invariant("INV-CNV-03")
@pytest.mark.parametrize("route", LISTINGS)
def test_a_user_lists_their_own_threads(db, make, route):
    owner, other = make.user(), make.user()
    mine = make.thread(owner)
    shared = make.thread(other, participants=[owner])
    make.thread(other)
    assert _listed(route, db, owner) == [mine.id]
    assert sorted(_listed(route, db, owner, include_shared=True)) == sorted(
        [mine.id, shared.id]
    )


@pytest.mark.invariant("INV-CNV-03")
@pytest.mark.parametrize("route", LISTINGS)
def test_a_user_cannot_enumerate_another_users_threads(db, make, route):
    """GAP-02, closed: the key decides whose threads are listed, and any other user id
    answers like a user that does not exist."""
    victim, attacker = make.user(), make.user()
    make.thread(victim)
    make.thread(attacker)
    missing = _refusal(route, "user_missing", db=db, auth_key=principal(attacker.id))
    assert missing[0] == 404
    assert _refusal(route, victim.id, db=db, auth_key=principal(attacker.id)) == missing


# --- INV-CNV-14: a user's list holds the user's own threads --------------------------------


@pytest.mark.invariant("INV-CNV-14")
@pytest.mark.parametrize("route", LISTINGS)
@pytest.mark.parametrize("named_by", ["a creation", "an update"])
def test_naming_a_user_in_a_thread_puts_nothing_in_their_list(
    db, make, route, named_by
):
    """An owner names participants without asking them, so a list holds a thread for its
    owner, and for a participant only when it asks for what others share."""
    namer, named = make.user(), make.user()
    own = make.thread(named)
    service = ThreadService()
    first = [named.id] if named_by == "a creation" else []
    thread = service.create_thread(
        validator.ThreadCreate(participant_ids=first), user_id=namer.id
    )
    if named_by == "an update":
        service.update_thread(
            thread.id,
            validator.ThreadUpdate(participant_ids=[named.id]),
            user_id=namer.id,
        )

    assert _listed(route, db, named) == [own.id]
    assert sorted(_listed(route, db, named, include_shared=True)) == sorted(
        [own.id, thread.id]
    )
    # a page starts behind a thread of the list that is paged, and behind no other
    assert (
        outcome(
            route, named.id, after=thread.id, db=db, auth_key=principal(named.id)
        )[0]
        == 404
    )
    assert thread.id not in _listed(
        route, db, named, after=thread.id, include_shared=True
    )
    # naming the user still shares the thread with them
    assert service.get_thread(thread.id, user_id=named.id).id == thread.id


# --- Message entity (inside the Thread aggregate) -------------------------------------------


@pytest.mark.invariant("INV-CNV-04", "INV-IAM-08")
def test_messages_are_read_and_written_only_by_the_thread_owner(db, make):
    owner, participant, stranger = make.user(), make.user(), make.user()
    thread = make.thread(owner, participants=[participant])
    assistant = make.assistant(owner)
    service = MessageService()
    created = service.create_message(
        _message(thread, assistant_id=assistant.id), user_id=owner.id
    )

    # A participant can read the thread, so they are told the truth: its messages are not theirs.
    assert http_status(service.create_message, _message(thread), participant.id) == 403
    assert http_status(service.list_messages, thread.id, participant.id) == 403
    assert http_status(service.retrieve_message, created.id, participant.id) == 403
    assert http_status(service.delete_message, created.id, participant.id) == 403
    assert (
        http_status(service.get_formatted_messages, thread.id, user_id=participant.id)
        == 403
    )

    # A stranger is told exactly what a missing thread, or a missing message, is told: the same
    # status in the same words, so no call confirms that another tenant's thread exists (GAP-10).
    def write(thread_id, user_id):
        return service.create_message(_message(SimpleNamespace(id=thread_id)), user_id)

    by_thread = {
        "write": write,
        "list": service.list_messages,
        "format": lambda thread_id, user_id: service.get_formatted_messages(
            thread_id, user_id=user_id
        ),
    }
    for name, call in by_thread.items():
        missing = answer(call, "thread_missing", stranger.id, asked=("thread_missing",))
        assert missing == (404, "Thread not found"), name
        assert answer(call, thread.id, stranger.id, asked=(thread.id,)) == missing, name
    by_message = {
        "read": service.retrieve_message,
        "delete": service.delete_message,
    }
    for name, call in by_message.items():
        missing = answer(
            call, "message_missing", stranger.id, asked=("message_missing",)
        )
        assert missing == (404, "Message not found"), name
        assert (
            answer(call, created.id, stranger.id, asked=(created.id,)) == missing
        ), name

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
    assistant = make.assistant(owner)
    service = MessageService()

    def attach(*attachments):
        return http_status(
            service.create_message,
            _message(thread, assistant_id=assistant.id, attachments=list(attachments)),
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
        thread,
        assistant_id=make.assistant(owner).id,
        meta_data={"web_media": {"run_id": "run_x", "results": []}},
    )
    assert http_status(MessageService().create_message, forged, owner.id) == 422
    assert db.query(Message).count() == 0


@pytest.mark.invariant("INV-CNV-07")
@pytest.mark.parametrize("role", ["user", "assistant"])
@pytest.mark.parametrize("route", ["create_message", "save_assistant_message_chunk"])
def test_a_user_message_is_attributed_to_the_authenticated_principal(
    db, make, route, role
):
    """GAP-03, closed: over HTTP the sender is the authenticated caller, whatever the
    body names (account erasure deletes messages by sender)."""
    owner, victim = make.user(), make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    service = MessageService()
    if route == "create_message":
        created = service.create_message(
            _message(thread, role=role, sender_id=victim.id, assistant_id=assistant.id),
            owner.id,
        )
    else:
        created = service.save_assistant_message_chunk(
            thread.id, "hello", role, assistant.id, victim.id, True, user_id=owner.id
        )
    assert created.sender_id == owner.id
    assert db.get(Message, created.id).sender_id == owner.id


@pytest.mark.invariant("INV-CNV-07")
def test_the_run_engine_still_records_the_assistant_as_the_sender_of_its_replies(
    db, make
):
    owner = make.user()
    assistant = make.assistant(owner)
    thread = make.thread(owner)
    reply = MessageService().save_assistant_message_chunk(
        thread.id, "an answer", "assistant", assistant.id, assistant.id, True
    )
    assert reply.sender_id == assistant.id


@pytest.mark.invariant("INV-CNV-07")
def test_a_tool_output_is_attributed_to_the_authenticated_principal(db, make):
    """Side finding (003 T021): a tool output submitted over HTTP carries its caller's id
    like every other message that arrives over HTTP, whatever the body names."""
    owner, victim = make.user(), make.user()
    thread = make.thread(owner)
    submitted, _ = MessageService().submit_tool_output(
        _message(
            thread,
            role="assistant",
            sender_id=victim.id,
            assistant_id=make.assistant(owner).id,
        ),
        owner.id,
    )
    assert submitted.role == "tool"
    assert submitted.sender_id == owner.id
    assert db.get(Message, submitted.id).sender_id == owner.id


@pytest.mark.invariant("INV-CNV-08")
def test_messages_list_in_persistence_order_not_clock_order(db, make):
    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    service = MessageService()
    ids = [
        service.create_message(
            _message(thread, content=f"m{i}", assistant_id=assistant.id), owner.id
        ).id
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


def _a_store_that_falters(monkeypatch, *faults):
    """The session of the message service fails its commits as ``faults`` say: "before" nothing is
    written, "after" the write arrives and only its answer is lost, "broken" a fault of its own."""
    from sqlalchemy.exc import IntegrityError, OperationalError
    from src.api.entities_api.services import message_service

    real, left, tries = message_service.SessionLocal, list(faults), []

    def session():
        db = real()
        commit = db.commit

        def faltering():
            tries.append(1)
            fault = left.pop(0) if left else None
            if fault == "after":
                commit()
            if fault == "broken":
                raise IntegrityError("INSERT", {}, Exception("a key is taken"))
            if fault:
                raise OperationalError("COMMIT", {}, Exception("the connection was lost"))
            commit()

        db.commit = faltering
        return db

    monkeypatch.setattr(message_service, "SessionLocal", session)
    monkeypatch.setattr(message_service, "_SAVE_WAITS", (0, 0))
    return tries


def _a_reply_of_a_run(db, make, *pieces):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, status="in_progress")

    def save():
        service = MessageService()
        for piece in pieces[:-1]:
            service.save_assistant_message_chunk(
                thread.id, piece, "assistant", assistant.id, assistant.id, run_id=run.id
            )
        return service.save_assistant_message_chunk(
            thread.id,
            pieces[-1],
            "assistant",
            assistant.id,
            assistant.id,
            True,
            run_id=run.id,
        )

    return save


def _stored(db):
    db.expire_all()
    return [row.content for row in db.query(Message).all()]


@pytest.mark.invariant("INV-CNV-11")
@pytest.mark.parametrize(
    "faults", [("before",), ("before", "before"), ("after",), ("after", "before")]
)
def test_a_reply_is_stored_once_through_a_fault_that_passes(
    db, make, monkeypatch, faults
):
    save = _a_reply_of_a_run(db, make, "All ", "is ", "done.")
    tries = _a_store_that_falters(monkeypatch, *faults)

    reply = save()

    assert (reply.content, _stored(db)) == ("All is done.", ["All is done."])
    assert len(tries) <= 3


@pytest.mark.invariant("INV-CNV-11")
def test_a_reply_is_stored_when_the_first_read_meets_a_dead_connection(
    db, make, monkeypatch
):
    """A connection that dropped while the model answered fails the first statement after it."""
    from sqlalchemy.exc import OperationalError
    from src.api.entities_api.services import message_service

    save = _a_reply_of_a_run(db, make, "All is done.")
    real, lost = message_service.SessionLocal, [True]

    def session():
        opened = real()
        read = opened.get

        def faltering(*args, **kwargs):
            if lost and lost.pop():
                raise OperationalError("SELECT", {}, Exception("gone away"))
            return read(*args, **kwargs)

        opened.get = faltering
        return opened

    monkeypatch.setattr(message_service, "SessionLocal", session)
    monkeypatch.setattr(message_service, "_SAVE_WAITS", (0, 0))

    assert (save().content, _stored(db), lost) == (
        "All is done.",
        ["All is done."],
        [],
    )


@pytest.mark.invariant("INV-CNV-11")
@pytest.mark.parametrize(
    "faults,tried", [(("before",) * 9, 3), (("broken",), 1)], ids=["lasts", "its own"]
)
def test_a_reply_that_cannot_be_stored_is_given_up(
    db, make, monkeypatch, faults, tried
):
    save = _a_reply_of_a_run(db, make, "All is done.")
    tries = _a_store_that_falters(monkeypatch, *faults)

    with pytest.raises(HTTPException) as refused:
        save()

    assert (refused.value.status_code, len(tries), _stored(db)) == (500, tried, [])


@pytest.mark.invariant("INV-CNV-11")
def test_a_caller_over_http_is_told_at_once(db, make, monkeypatch):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    tries = _a_store_that_falters(monkeypatch, "before")

    with pytest.raises(HTTPException):
        MessageService().save_assistant_message_chunk(
            thread.id,
            "hello",
            "assistant",
            assistant.id,
            owner.id,
            True,
            user_id=owner.id,
        )

    assert (len(tries), _stored(db)) == (1, [])


# --- INV-CNV-12: a thread's history is read and deleted through an index --------------------


def _history_statements(db, make, engine) -> list:
    """What the service layer sends about one thread's messages: the list, the formatted list,
    the records of the user's threads and the thread's deletion."""
    owner = make.user()
    thread = make.thread(owner)
    assistant = make.assistant(owner)
    service = MessageService()
    service.create_message(_message(thread, assistant_id=assistant.id), user_id=owner.id)
    sent: list = []

    def keep(conn, cursor, statement, parameters, context, executemany):
        words = statement.lower()
        if "messages" in words and words.lstrip().startswith(("select", "delete")):
            sent.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", keep)
    try:
        service.list_messages(thread.id, owner.id)
        service.get_formatted_messages(thread.id, owner.id)
        ThreadService().list_thread_records_by_user(owner.id)
        ThreadService().delete_thread(thread.id, owner.id)
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    about_one_thread = [
        (statement, parameters)
        for statement, parameters in sent
        if "thread_id" in statement.split("WHERE", 1)[-1]
    ]
    assert len(about_one_thread) >= 4
    return about_one_thread


@pytest.mark.invariant("INV-CNV-12")
def test_a_threads_history_is_read_and_deleted_through_an_index(
    db, make, engine, monkeypatch
):
    """GAP-155: ``messages.thread_id`` had no index, so each of these read the whole table."""
    monkeypatch.setattr(threads_service, "get_sync_message_cache", lambda: Mock())
    statements = _history_statements(db, make, engine)
    with engine.connect() as connection:
        for statement, parameters in statements:
            plan = " | ".join(
                row[-1]
                for row in connection.exec_driver_sql(
                    f"EXPLAIN QUERY PLAN {statement}", parameters
                )
            )
            assert "ix_messages_thread_sequence" in plan, (statement, plan)
            assert "SCAN messages" not in plan, (statement, plan)


@pytest.mark.mysql
@pytest.mark.invariant("INV-CNV-12")
def test_mysql_reads_and_deletes_a_threads_history_through_the_index(mysql_database):
    """On the platform's database, as its migrations build it: a delete without an index
    also locked every row that it read."""
    server = create_engine(mysql_database.address)
    statements = (
        "SELECT id FROM messages WHERE thread_id = 't' ORDER BY sequence_no",
        "SELECT id FROM messages WHERE thread_id = 't' AND role = 'user' LIMIT 1",
        "DELETE FROM messages WHERE thread_id = 't'",
    )
    try:
        with server.connect() as connection:
            for statement in statements:
                plan = connection.exec_driver_sql(f"EXPLAIN {statement}").mappings()
                keys = [row["key"] for row in plan]
                assert keys == ["ix_messages_thread_sequence"], (statement, keys)
    finally:
        server.dispose()


# --- INV-CNV-13: a message route stores what it accepts, or refuses it --------------------------


class _NoRedis:
    async def rpushx(self, key, value):
        return 0


@pytest.mark.invariant("INV-CNV-13")
def test_the_assistant_message_route_stores_every_field_it_accepts(db, make):
    """GAP-156: the route answered 200 and dropped the metadata, the tool call fields and the
    attachments."""
    owner, stranger = make.user(), make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    mine, theirs = make.file(owner), make.file(stranger)

    def post(**fields):
        body = validator.MessageCreate(
            thread_id=thread.id,
            assistant_id=assistant.id,
            role="assistant",
            content="kept",
            **fields,
        )
        return asyncio.run(
            save_assistant_message(body, redis=_NoRedis(), auth_key=principal(owner.id))
        )

    stored = post(
        meta_data={"mine": 1},
        tool_id="tool_1",
        tool_call_id="call_1",
        attachments=[{"type": "file", "file_id": mine.id}],
    )
    row = db.get(Message, stored.id)
    assert row.meta_data == {"mine": 1}
    assert (row.tool_id, row.tool_call_id) == ("tool_1", "call_1")
    assert row.attachments == [{"type": "file", "file_id": mine.id}]
    # under the checks of a user's message
    count = db.query(Message).count()
    assert http_status(post, meta_data={"condensation": {}}) == 422
    assert http_status(post, attachments=[{"type": "file", "file_id": theirs.id}])
    assert db.query(Message).count() == count


@pytest.mark.invariant("INV-CNV-13")
@pytest.mark.parametrize(
    "route", [create_route, submit_tool_response, save_assistant_message]
)
def test_a_list_of_parts_is_refused_and_not_a_failed_write(db, make, route):
    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    body = validator.MessageCreate(
        thread_id=thread.id,
        assistant_id=assistant.id,
        role="user",
        content=[{"type": "text", "text": "hello"}],
    )

    with pytest.raises(HTTPException) as refused:
        asyncio.run(route(body, redis=_NoRedis(), auth_key=principal(owner.id)))

    # Its own words: they say where a file goes, which "content must be a text" would not.
    assert refused.value.status_code == 422
    assert refused.value.detail == "content must be a string; send files as attachments"
    assert db.query(Message).count() == 0
