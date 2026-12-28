"""What an account's erasure does with what it shares (INV-IAM-13, INV-IAM-16).

A thread that another account takes part in, wrote in or ran on is kept for that account: it is
managed by nobody, holds nothing that only the erased account wrote, and the retention purge
takes it a stated time after the erasure. Everything else that the account owns goes with it,
its assistants included, shared or not: their content is the owner's alone. No other account's
record holds the erasure open: a Run that another account made on an assistant that goes keeps
its record, without the assistant's tool declarations that it had copied.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, delete, or_, select, update

from src.api.entities_api.models.models import (
    Action,
    Assistant,
    Message,
    Run,
    Thread,
    User,
)

#: The key of a kept thread's metadata that says when its owner was erased, in Unix seconds. The
#: erasure writes it in place of the owner's metadata, and the thread has no owner who could
#: change it; the retention purge counts from it.
ORPHANED_AT = "erasure_orphaned_at"


def stored_mapping(value: Any) -> dict:
    """A JSON column's value as a mapping, also when it was stored as encoded text."""
    for _ in range(2):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class Holdings:
    """The threads and assistants that an erasure of an account deals with."""

    exclusive_threads: list[str]
    kept_threads: list[str]
    assistants: list[str]

    @property
    def threads(self) -> list[str]:
        return [*self.exclusive_threads, *self.kept_threads]


def holdings(db, user_id: str) -> Holdings:
    """What the account owns, and what nobody else can reach any more.

    A thread or an assistant without an owner whose only participant or user is the account
    goes with it too.
    """
    others = select(User.id).where(User.id != user_id)

    owned = list(db.scalars(select(Thread).where(Thread.owner_id == user_id)))
    lone = [
        thread
        for thread in db.scalars(
            select(Thread).where(
                Thread.owner_id.is_(None),
                Thread.participants.any(User.id == user_id),
            )
        )
        if all(participant.id == user_id for participant in thread.participants)
    ]
    ids = [thread.id for thread in (*owned, *lone)]
    # Threads that hold something of another account: a participant, a message or a Run.
    shared = {
        thread.id
        for thread in owned
        if any(participant.id != user_id for participant in thread.participants)
    }
    shared.update(
        db.scalars(
            select(Message.thread_id).where(
                Message.thread_id.in_(ids), Message.sender_id.in_(others)
            )
        )
    )
    shared.update(
        db.scalars(
            select(Run.thread_id).where(Run.thread_id.in_(ids), Run.user_id != user_id)
        )
    )

    assistants = [
        assistant.id
        for assistant in db.scalars(
            select(Assistant).where(
                or_(
                    Assistant.owner_id == user_id,
                    and_(
                        Assistant.owner_id.is_(None),
                        Assistant.users.any(User.id == user_id),
                    ),
                )
            )
        )
        if assistant.owner_id == user_id
        or all(user.id == user_id for user in assistant.users)
    ]

    return Holdings(
        exclusive_threads=[i for i in ids if i not in shared],
        kept_threads=[i for i in ids if i in shared],
        assistants=assistants,
    )


def _delete_in_kept_threads(db, user_id: str, kept: list[str]) -> None:
    """Every message of a kept thread that is not demonstrably another account's: its own
    messages, the replies and tool outputs of its Runs, and whatever names no sender and no
    Run of another, since only the owner posts and runs on a thread."""
    others = select(User.id).where(User.id != user_id)
    their_runs = select(Run.id).where(Run.thread_id.in_(kept), Run.user_id != user_id)
    db.execute(
        delete(Message).where(
            Message.thread_id.in_(kept),
            or_(Message.sender_id.is_(None), Message.sender_id.not_in(others)),
            or_(Message.run_id.is_(None), Message.run_id.not_in(their_runs)),
        )
    )


def _delete_tool_outputs_elsewhere(db, run_ids: list[str], owned: list[str]) -> None:
    """The tool outputs of the account's Runs in other accounts' threads that name no Run.

    The engine records the Run on a tool message now; one written before names its Action.
    """
    actions = set(db.scalars(select(Action.id).where(Action.run_id.in_(run_ids))))
    if not actions:
        return
    threads = set(db.scalars(select(Run.thread_id).where(Run.id.in_(run_ids))))
    rows = db.execute(
        select(Message.id, Message.meta_data).where(
            Message.thread_id.in_(threads - set(owned)),
            Message.role == "tool",
            Message.run_id.is_(None),
        )
    )
    doomed = [
        message_id
        for message_id, meta_data in rows
        if stored_mapping(meta_data).get("action_id") in actions
    ]
    if doomed:
        db.execute(delete(Message).where(Message.id.in_(doomed)))


def erase_shared_content(
    db, user_id: str, held: Holdings, run_ids: list[str], *, now: int | None = None
) -> None:
    """Remove what only the account wrote from what stays, and leave that managed by nobody.

    Called in the erasure's transaction before the account's Runs and row are deleted.
    """
    _delete_tool_outputs_elsewhere(db, run_ids, held.threads)

    if held.kept_threads:
        _delete_in_kept_threads(db, user_id, held.kept_threads)
        # The owner's metadata and tool resources go; the foreign key alone would empty only
        # the owner. The purge counts its retention from the time written here.
        db.execute(
            update(Thread)
            .where(Thread.id.in_(held.kept_threads))
            .values(
                owner_id=None,
                meta_data={ORPHANED_AT: int(time.time()) if now is None else now},
                tool_resources={},
            )
        )

    if held.assistants:
        # A Run copies its Assistant's tools and resources. The copy that another account's
        # Run keeps is the erased owner's writing, so it goes; the record of the Run stays.
        db.execute(
            update(Run)
            .where(
                Run.assistant_id.in_(held.assistants),
                or_(Run.user_id.is_(None), Run.user_id != user_id),
            )
            .values(tools=[], tool_resources={})
        )
