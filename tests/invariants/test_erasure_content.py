"""What an erasure keeps and removes of what an account shares, and who manages what has no
owner: INV-IAM-13, INV-IAM-16, INV-CNV-01, INV-AGT-01 (GAP-150, GAP-151, GAP-159)."""

from __future__ import annotations

import importlib.util
import json
import time

import pytest
from projectdavid_common import ValidationInterface
from projectdavid_orm import Action, Assistant, Message, Run, Thread
from sqlalchemy import select

from src.api.entities_api.daemons import purge_orphaned_threads as purge
from src.api.entities_api.services.assistant_access import assert_assistant_access
from src.api.entities_api.services.assistants_service import (
    AssistantService,
    SummaryFilters,
)
from src.api.entities_api.services.erasure_content import ORPHANED_AT
from src.api.entities_api.services.mcp_registration_service import (
    McpRegistrationService,
)
from src.api.entities_api.services.message_service import MessageService
from src.api.entities_api.services.runs_service import RunService
from src.api.entities_api.services.threads_service import ThreadService

from conftest import REPO_ROOT
from invariant_support import http_status, outcome

validator = ValidationInterface()

#: Words that only the erased account wrote.
SECRET = "swordfish-of-the-owner"


def _say(db, thread, content, **fields):
    message = Message(
        id=f"msg_{len(content)}_{time.monotonic_ns()}",
        object="message",
        created_at=int(time.time()),
        content=content,
        thread_id=thread.id,
        meta_data={},
        role=fields.pop("role", "user"),
        **fields,
    )
    db.add(message)
    db.commit()
    return message


@pytest.mark.invariant("INV-IAM-13", "INV-IAM-16")
def test_an_erasure_completes_although_another_account_ran_the_shared_assistant(
    db, make, erase
):
    """GAP-150: the owner shares an assistant, the other user runs it on their own thread and
    the owner takes the share back. The other user's Run held the erasure open for good."""
    owner, other = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[other])
    theirs = make.thread(other)
    run = make.run(other, theirs, assistant, status="completed")
    run.tools = list(assistant.tool_configs)  # a Run copies its assistant's tools
    run.tool_resources = dict(assistant.tool_resources)
    db.commit()
    said = _say(db, theirs, "their own words", sender_id=other.id)
    AssistantService().disassociate_assistant_from_user(
        other.id, assistant.id, actor_user_id=owner.id
    )
    owner_id, assistant_id, theirs_id, run_id, said_id = (
        owner.id,
        assistant.id,
        theirs.id,
        run.id,
        said.id,
    )

    assert erase(owner_id) == (204, None)

    db.expire_all()
    assert db.get(Assistant, assistant_id) is None
    assert db.get(Thread, theirs_id).owner_id == other.id
    assert db.get(Message, said_id).content == "their own words"
    status, read = outcome(RunService().retrieve_run, run_id, user_id=other.id)
    assert status is None and read.assistant_id == assistant_id
    # the copy of the erased owner's tools went with the assistant
    assert read.tools == [] and read.tool_resources == {}


@pytest.mark.invariant("INV-IAM-13")
def test_a_run_of_another_account_on_the_owners_thread_holds_no_erasure_open(
    db, make, erase
):
    """A user who was once a participant ran on the thread: it is kept with their record."""
    owner, other = make.user(), make.user()
    assistant = make.assistant(owner)
    thread = make.thread(owner)  # the other user is no participant any more
    run = make.run(other, thread, assistant, status="completed")
    reply = _say(
        db, thread, "a reply to their Run", role="assistant", run_id=run.id
    )
    thread_id, run_id, reply_id, owner_id = thread.id, run.id, reply.id, owner.id

    assert erase(owner_id) == (204, None)

    db.expire_all()
    assert db.get(Thread, thread_id).owner_id is None
    assert db.get(Run, run_id) is not None
    assert db.get(Message, reply_id) is not None


@pytest.mark.invariant("INV-IAM-16")
def test_a_kept_thread_holds_nothing_that_only_the_erased_account_wrote(
    db, make, erase
):
    owner, other = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[other])
    assistant.instructions = f"{SECRET} instructions"
    thread = make.thread(owner, participants=[other])
    thread.meta_data = {"title": f"{SECRET} title"}
    thread.tool_resources = {"file_search": {"vector_store_ids": [SECRET]}}
    db.commit()
    run = make.run(owner, thread, assistant, status="completed")
    action = make.action(run)
    mine = [
        _say(db, thread, f"{SECRET} asked", sender_id=owner.id),
        _say(
            db,
            thread,
            f"{SECRET} replied",
            role="assistant",
            sender_id=assistant.id,
            run_id=run.id,
        ),
        # tool outputs: one that records its Run and one from before it did
        _say(db, thread, f"{SECRET} read", role="tool", run_id=run.id),
        _say(
            db,
            thread,
            f"{SECRET} found",
            role="tool",
        ),
    ]
    theirs = _say(db, thread, "their question from before", sender_id=other.id)
    ids = (owner.id, other.id, thread.id, assistant.id, theirs.id, action.id)
    owner_id, other_id, thread_id, assistant_id, theirs_id, _ = ids
    mine_ids = [message.id for message in mine]

    assert erase(owner_id) == (204, None)

    db.expire_all()
    kept = db.get(Thread, thread_id)
    assert kept.owner_id is None
    assert db.get(Assistant, assistant_id) is None
    assert [db.get(Message, one) for one in mine_ids] == [None] * len(mine_ids)
    assert db.get(Message, theirs_id).content == "their question from before"
    # nothing of the owner's is told to the participant, or would be sent to a model
    read = ThreadService().get_thread(thread_id, user_id=other_id)
    listed = ThreadService().list_thread_records_by_user(other_id, include_shared=True)
    assert [t.id for t in listed] == [thread_id]
    model = MessageService().get_raw_messages_internal(thread_id)
    for told in (read.model_dump(), [t.model_dump() for t in listed], model):
        assert SECRET not in json.dumps(told, default=str)
    assert http_status(AssistantService().retrieve_assistant, assistant_id, other_id) == (
        404
    )
    orphaned_at = read.meta_data.pop(ORPHANED_AT)
    assert read.meta_data == {} and read.tool_resources == {}
    assert abs(orphaned_at - time.time()) < 60


@pytest.mark.invariant("INV-IAM-16")
def test_the_tool_outputs_of_an_erased_accounts_runs_leave_another_accounts_thread(
    db, make, erase
):
    """A tool output from before the engine recorded its Run names the Action of the Run."""
    owner, other = make.user(), make.user()
    thread = make.thread(owner, participants=[other])
    assistant = make.assistant(owner, shared_with=[other])
    run = make.run(other, thread, assistant, status="completed")
    action = make.action(run)
    output = _say(db, thread, "what their Run found", role="tool")
    output.meta_data = {"action_id": action.id}
    kept = _say(db, thread, "the owner's words", sender_id=owner.id)
    db.commit()
    output_id, kept_id, other_id = output.id, kept.id, other.id

    assert erase(other_id) == (204, None)

    db.expire_all()
    assert db.get(Message, output_id) is None
    assert db.get(Message, kept_id) is not None


@pytest.mark.invariant("INV-IAM-16")
def test_the_tool_outputs_that_core_writes_record_their_run(db, make):
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    owner = make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, status="in_progress")
    native = NativeExecutionService()
    native.run_id = run.id
    status, written = outcome(
        native.submit_tool_output, thread.id, assistant.id, "call_1", "output"
    )
    assert status is None
    assert db.get(Message, written.id).run_id == run.id


@pytest.mark.invariant("INV-IAM-16")
def test_a_kept_thread_is_purged_a_stated_time_after_the_erasure(db, make, erase):
    owner, other = make.user(), make.user()
    thread = make.thread(owner, participants=[other])
    thread.created_at = 0  # long before the retention began
    db.commit()
    said = _say(db, thread, "their words", sender_id=other.id)
    thread_id, said_id, owner_id = thread.id, said.id, owner.id
    assert erase(owner_id) == (204, None)

    assert purge.purge_orphaned_threads(db) == (0, 0)
    db.expire_all()
    assert db.get(Thread, thread_id) is not None

    kept = db.get(Thread, thread_id)
    overdue = int(time.time()) - purge.ORPHAN_RETENTION_DAYS * 86_400 - 60
    kept.meta_data = {ORPHANED_AT: overdue}
    db.commit()
    assert purge.purge_orphaned_threads(db) == (1, 1)
    db.expire_all()
    assert db.get(Thread, thread_id) is None and db.get(Message, said_id) is None


@pytest.mark.invariant("INV-IAM-16")
def test_the_purge_passes_over_batches_of_threads_that_are_not_due(
    db, make, monkeypatch
):
    monkeypatch.setattr(purge, "BATCH_SIZE", 2)
    owner = make.user()
    # the purge walks by id: the one that is due comes last, in the third batch
    threads = sorted((make.thread(owner) for _ in range(5)), key=lambda t: t.id)
    for number, thread in enumerate(threads):
        thread.owner_id, thread.created_at = None, 0
        thread.meta_data = {ORPHANED_AT: int(time.time())} if number < 4 else {}
    db.commit()
    assert purge.purge_orphaned_threads(db)[0] == 1


@pytest.mark.invariant("INV-CNV-01")
@pytest.mark.parametrize("how", ["erased", "never had one"])
def test_a_thread_without_an_owner_is_managed_by_nobody(db, make, erase, how):
    """GAP-151: after the owner of a shared thread was erased, every participant became its
    owner: they changed it, deleted it and ran on it."""
    owner, participant = make.user(), make.user()
    thread = make.thread(owner, participants=[participant])
    assistant = make.assistant(participant)
    thread_id, participant_id, assistant_id = thread.id, participant.id, assistant.id
    if how == "erased":
        assert erase(owner.id) == (204, None)
    else:
        thread.owner_id = None
        db.commit()
    threads = ThreadService()

    assert outcome(threads.get_thread, thread_id, user_id=participant_id)[0] is None
    changes = {
        "update": lambda: threads.update_thread(
            thread_id,
            validator.ThreadUpdate(meta_data={"mine": True}),
            participant_id,
        ),
        "metadata": lambda: threads.update_thread_metadata(
            thread_id, {"mine": True}, participant_id
        ),
        "delete": lambda: threads.delete_thread(thread_id, participant_id),
        "run": lambda: RunService().create_run(
            validator.RunCreate(
                id="run_new",
                thread_id=thread_id,
                assistant_id=assistant_id,
                created_at=0,
                expires_at=0,
            ),
            user_id=participant_id,
        ),
        "message": lambda: MessageService().create_message(
            validator.MessageCreate(
                thread_id=thread_id,
                assistant_id=assistant_id,
                role="user",
                content="mine now",
            ),
            user_id=participant_id,
        ),
    }
    for name, change in changes.items():
        assert http_status(change) == 403, name
    db.expire_all()
    assert db.get(Thread, thread_id).owner_id is None
    assert db.execute(select(Run).where(Run.thread_id == thread_id)).first() is None


@pytest.mark.invariant("INV-AGT-01")
def test_an_assistant_without_an_owner_is_managed_by_nobody(db, make):
    """GAP-151: an assistant whose owner column was empty belonged to every user it was shared
    with: they read its instructions, rewrote them, changed its shares and deleted it."""
    owner, shared = make.user(), make.user()
    assistant = make.assistant(owner, shared_with=[shared])
    assistant.owner_id = None
    db.commit()
    assistant_id, shared_id = assistant.id, shared.id
    service = AssistantService()

    for name, change in {
        "read": lambda: service.retrieve_assistant(assistant_id, shared_id),
        "update": lambda: service.update_assistant(
            assistant_id, validator.AssistantUpdate(name="mine"), shared_id
        ),
        "share": lambda: service.associate_assistant_with_user(
            owner.id, assistant_id, actor_user_id=shared_id
        ),
        "delete": lambda: service.delete_assistant(assistant_id, shared_id),
        "mcp": lambda: McpRegistrationService._assert_assistant_owner(
            db.get(Assistant, assistant_id), shared_id
        ),
    }.items():
        assert http_status(change) == 403, name
    assert service.list_assistants_by_user(shared_id) == []
    page = service.list_summaries(db, shared_id, SummaryFilters())
    assert page.items == []
    # the share still carries its use
    assert_assistant_access(db.get(Assistant, assistant_id), shared_id)
    db.expire_all()
    assert db.get(Assistant, assistant_id).name == "assistant"
    assert db.get(Assistant, assistant_id).deleted_at is None


def _migration(name: str):
    path = REPO_ROOT / "apps/core/migrations/versions" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.invariant("INV-CNV-01", "INV-AGT-01")
@pytest.mark.parametrize("erased", [False, True])
def test_the_migration_gives_an_owner_only_where_it_is_certain(
    db, make, engine, erased
):
    first, second = make.user(), make.user()
    alone = make.thread(first)
    shared = make.thread(first, participants=[second])
    mine = make.assistant(first, shared_with=[first])
    both = make.assistant(first, shared_with=[first, second])
    for row in (alone, shared, mine, both):
        row.owner_id = None
    db.commit()
    if erased:
        make.receipt(make.user(), state="complete")
    ids = (alone.id, shared.id, mine.id, both.id, first.id)

    migration = _migration("5c2e9a1f7b34_backfill_resource_owners.py")
    with engine.begin() as connection:
        migration.backfill(connection)

    alone_id, shared_id, mine_id, both_id, first_id = ids
    db.expire_all()
    expected = None if erased else first_id
    assert db.get(Thread, alone_id).owner_id == expected
    assert db.get(Assistant, mine_id).owner_id == expected
    assert db.get(Thread, shared_id).owner_id is None
    assert db.get(Assistant, both_id).owner_id is None


@pytest.mark.invariant("INV-IAM-14")
def test_naming_a_user_in_a_thread_tells_nobody_their_email_or_name(db, make):
    """GAP-154: whoever knew a user's id could name it as a participant and read their email
    address and full name in the answer."""
    owner = make.user(email="owner@example.invalid")
    stranger = make.user(email="stranger@example.invalid")
    owner.full_name, stranger.full_name = "Olive Owner", "Sam Stranger"
    db.commit()
    threads = ThreadService()

    def profiles(read):
        return {p.id: (p.email, p.full_name) for p in read.participants}

    created = threads.create_thread(
        validator.ThreadCreate(participant_ids=[stranger.id]), owner.id
    )
    mine = {
        owner.id: ("owner@example.invalid", "Olive Owner"),
        stranger.id: (None, None),
    }
    assert profiles(created) == mine
    assert profiles(threads.get_thread(created.id, user_id=owner.id)) == mine
    changed = threads.update_thread(
        created.id, validator.ThreadUpdate(participant_ids=[stranger.id]), owner.id
    )
    assert profiles(changed) == mine
    assert profiles(threads.update_thread_metadata(created.id, {}, owner.id)) == mine
    assert profiles(threads.get_thread(created.id, user_id=stranger.id)) == {
        owner.id: (None, None),
        stranger.id: ("stranger@example.invalid", "Sam Stranger"),
    }
