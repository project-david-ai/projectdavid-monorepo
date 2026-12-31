"""Steering of coding Runs (spec 016 T079, research D86; contracts/coding-tools.md, 8).

The owner of a coding Run that has not ended sends it messages while it works, with
``POST /v1/runs/{run_id}/steering`` (PI-20):

1. the message waits in a bounded queue of the Run's, under a key of its owner's that expires
   and that the owner's erasure removes; the route checks the Run under its row lock, so a
   message is never queued for a Run that has ended;
2. the engine takes the waiting messages in at a turn boundary only, after every tool result
   of the turn and before the next model call, as ``user`` messages of the Run's thread,
   written with the ledger's record of them by the attempt that holds the Run;
3. messages that the Run did not take in before it ended are named on its stream (their ids,
   never their text) and discarded.

The queue holds the owner's own text, as the thread will; nothing else keeps it, and the
ledger records how many messages a turn took in, never what they say.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from typing import Any, Dict, List, Mapping, Optional

from fastapi import HTTPException
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.harness import recorder
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.models.models import Message, Run
from src.api.entities_api.services import coding_tool
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.storable_values import refuse_unstorable

#: At most this many messages wait for a Run at once, each at most this many characters.
MAX_WAITING = 8
MAX_CHARS = 8192
#: A message that no turn boundary took in by then is gone.
TTL_SECONDS = 3600

#: The key of a steering message in its thread message's ``meta_data``.
METADATA_KEY = "coding_steering"

TEXT_NOT_FOUND = "Run not found."
TEXT_NOT_WORKING = "Only a coding Run that has not ended takes messages."
TEXT_FULL = f"This Run has {MAX_WAITING} messages waiting already: send more once it took them in."
TEXT_UNAVAILABLE = "Messages to a Run are not available now."

_client: Optional[Redis] = None


def redis_client() -> Redis:
    """The queue's Redis (``REDIS_URL``), made once."""
    global _client
    if _client is None:
        _client = Redis.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            socket_timeout=10,
            socket_connect_timeout=5,
        )
    return _client


def queue_key(user_id: str, run_id: str) -> str:
    """The Run's queue, under its owner's id, which erasure's scan finds."""
    return f"coding:steering:{user_id}:{run_id}"


def owner_pattern(user_id: str) -> str:
    """Every queue of an owner, for erasure (Redis glob characters escaped)."""
    escaped = "".join("\\" + c if c in "*?[]\\" else c for c in user_id)
    return f"coding:steering:{escaped}:*"


def send(user_id: str, run_id: str, content: str) -> Dict[str, Any]:
    """Queue the owner's message for their coding Run (the steering route).

    404 unless the Run exists and is the caller's; 409 unless it declares the coding tool and
    has not ended, and while eight messages wait; 503 when the queue cannot be reached. An
    owner under erasure sends nothing (principle II). Locks: the User, then the Run; the
    message is queued under the Run's lock, so a Run that ends meanwhile either took it in or
    names it on its stream when it ends. What the message's column cannot hold is refused here:
    the engine writes it at a turn's end, where a failed write would end the Run (INV-ARC-13).
    """
    refuse_unstorable(Message, {"content": content})
    with SessionLocal() as db:
        require_mutable_user(db, user_id)
        run = db.execute(
            select(Run)
            .where(Run.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if run is None or run.user_id != user_id:
            raise HTTPException(status_code=404, detail=TEXT_NOT_FOUND)
        if (
            coding_tool.run_declaration(run) is None
            or recorder.status_text(run.status) in v.TERMINAL_RUN_STATUSES
        ):
            raise HTTPException(status_code=409, detail=TEXT_NOT_WORKING)
        key = queue_key(user_id, run_id)
        entry = {
            "id": f"steer_{secrets.token_hex(12)}",
            "content": content,
            "at": int(time.time()),
        }
        try:
            client = redis_client()
            waiting = int(client.llen(key))
            if waiting >= MAX_WAITING:
                raise HTTPException(status_code=409, detail=TEXT_FULL)
            pipe = client.pipeline(transaction=True)
            pipe.rpush(key, json.dumps(entry))
            pipe.expire(key, TTL_SECONDS)
            pipe.execute()
        except RedisError:
            raise HTTPException(status_code=503, detail=TEXT_UNAVAILABLE) from None
        db.commit()
    return {"id": entry["id"], "run_id": run_id, "waiting": waiting + 1}


def take(user_id: str, run_id: str) -> List[Dict[str, Any]]:
    """Every message that waits for the Run, in the order sent, and an empty queue after."""
    key = queue_key(user_id, run_id)
    pipe = redis_client().pipeline(transaction=True)
    pipe.lrange(key, 0, -1)
    pipe.delete(key)
    raw, _ = pipe.execute()
    messages = []
    for item in raw or []:
        try:
            entry = json.loads(item)
        except (TypeError, ValueError):
            continue
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("id"), str)
            and isinstance(entry.get("content"), str)
            and entry["content"]
        ):
            messages.append(
                {"id": entry["id"], "content": entry["content"][:MAX_CHARS]}
            )
    return messages


def requeue(user_id: str, run_id: str, messages: List[Dict[str, Any]]) -> None:
    """Put messages back at the head of the queue, in their order (a superseded attempt took
    them and wrote nothing, so the attempt that holds the Run takes them in)."""
    if not messages:
        return
    key = queue_key(user_id, run_id)
    pipe = redis_client().pipeline(transaction=True)
    for message in reversed(messages):
        pipe.lpush(key, json.dumps({**message, "at": int(time.time())}))
    pipe.expire(key, TTL_SECONDS)
    pipe.execute()


def discard_if_ended(user_id: str, run_id: str) -> bool:
    """Drop what still waits for a Run that has ended; a Run that goes on keeps its queue."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        ended = (
            run is None or recorder.status_text(run.status) in v.TERMINAL_RUN_STATUSES
        )
    if ended:
        redis_client().delete(queue_key(user_id, run_id))
    return ended


def is_steering(role: str, run_id: Optional[str], meta_data: Any) -> bool:
    """Whether a stored message is a steering message that its Run took in.

    Only the engine writes a user message with the Run's id beside the marker (a client's
    message never carries a Run's id), so a client cannot make its own request look like one.
    """
    return (
        role == "user"
        and isinstance(run_id, str)
        and bool(run_id)
        and isinstance(meta_data, Mapping)
        and METADATA_KEY in meta_data
    )


def message_rows(
    messages: List[Dict[str, Any]],
    *,
    run_id: str,
    thread_id: str,
    assistant_id: Optional[str],
    message_id: Any,
) -> List[Dict[str, Any]]:
    """The thread's ``user`` messages for the messages taken in, in their order."""
    now = int(time.time())
    return [
        {
            "id": message_id(),
            "assistant_id": assistant_id,
            "attachments": [],
            "completed_at": now,
            "content": message["content"],
            "created_at": now,
            "meta_data": {METADATA_KEY: {"id": message["id"]}},
            "object": "message",
            "role": "user",
            "run_id": run_id,
            "thread_id": thread_id,
        }
        for message in messages
    ]
