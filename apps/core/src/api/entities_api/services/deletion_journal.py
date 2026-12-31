# src/api/entities_api/services/deletion_journal.py
"""What was deleted, noted outside the database (INV-ARC-14).

A restored backup brings back what was deleted after it was made. So every deletion through the
API, every note that an agent deletes for its user and every account erasure leaves an entry in
the file storage, which no backup of the database holds and no restore of it touches:
``daemons/replay_deletions.py`` repeats them (docs/restoring-a-backup.md).

An entry holds the time, a hash of the account and the request's path, query and body, which name
what was deleted: never the account's id, and never the content. It goes after
``DELETION_JOURNAL_DAYS`` days, which has to be longer than the oldest routine backup is kept.

An entry is written before the deletion is answered, so that whoever reads "deleted" can count on
it, and a storage that does not answer never refuses a deletion: that is logged as an error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Iterator, Optional

from starlette.types import ASGIApp, Receive, Scope, Send

from src.api.entities_api.services.erasure_state import subject_hash
from src.api.entities_api.services.request_activity import authenticated_users

log = logging.getLogger(__name__)

PREFIX = "pd-del-"
KEEP_DAYS = 35
#: How long an answer waits for its entry. A slower storage goes on writing after it.
WAIT_SECONDS = 5.0
#: A request that names what to delete is far smaller.
MAX_BODY = 64 * 1024

_KEY = re.compile(re.escape(PREFIX) + r"(\d{8})T(\d{12})-[0-9a-f]{32}\.json")
#: An account's erasure notes itself, without the id that this path holds.
_ACCOUNT = re.compile(r"/v1/users/[^/?]+/?")
_writers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="deletion-journal")


@dataclass(frozen=True)
class Entry:
    """One deletion. ``target`` is the path and query of its request; an entry without one says
    that the account itself was erased."""

    key: str
    at: datetime
    subject: str
    target: Optional[str]
    body: Optional[str]


@lru_cache(maxsize=1)
def _store():
    """The file storage, with whose settings its own deletions remove every version."""
    from projectdavid_services.storage import resolve_write_backend

    from src.api.entities_api.services.storage_erasure import erasing

    return erasing(resolve_write_backend())


def keep_days() -> int:
    """For how many days an entry is kept; a value that cannot be read counts as the default."""
    try:
        days = int(os.getenv("DELETION_JOURNAL_DAYS") or KEEP_DAYS)
    except ValueError:
        days = 0
    if days < 1:
        log.error("DELETION_JOURNAL_DAYS is no number of days: %s is used.", KEEP_DAYS)
        return KEEP_DAYS
    return days


def note(user_id: str, target: Optional[str], body: Optional[str] = None) -> None:
    """Note a deletion that has been committed. Waits a moment for the storage, never raises."""
    at = datetime.now(timezone.utc)
    key = f"{PREFIX}{at:%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex}.json"
    entry = {"subject": subject_hash(user_id), "target": target, "body": body}
    try:
        written = _writers.submit(
            lambda: _store().put_bytes(
                json.dumps(entry).encode("utf-8"), key, content_type="application/json"
            )
        )
        written.result(timeout=WAIT_SECONDS)
    except Exception as exc:
        # Never the target: it may name a file or a person.
        log.error(
            "A deletion was not noted for a restored backup (%s).", type(exc).__name__
        )


def note_erasure(user_id: str) -> None:
    """Note that an account is being erased, or that its erasure is complete."""
    note(user_id, None)


def _keys() -> Iterator[tuple[str, datetime]]:
    store = _store()
    # The older share lists a directory, the other two the beginning of a name.
    prefix = "" if getattr(store, "backend_name", None) == "samba" else PREFIX
    for key in sorted(store.list_keys(prefix)):
        found = _KEY.fullmatch(key)
        if found:
            moment = datetime.strptime("".join(found.groups()), "%Y%m%d%H%M%S%f")
            yield key, moment.replace(tzinfo=timezone.utc)


def entries(since: datetime) -> list[Entry]:
    """The deletions from ``since`` on, the oldest first."""
    found = []
    for key, at in _keys():
        if at >= since:
            noted = json.loads(_store().get_bytes(key))
            found.append(
                Entry(key, at, noted["subject"], noted["target"], noted["body"])
            )
    return found


def forget_old(*, now: Optional[float] = None, dry_run: bool = False) -> int:
    """Remove the entries that no kept backup needs; return how many."""
    moment = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    before = moment - timedelta(days=keep_days())
    old = [key for key, at in _keys() if at < before]
    if not dry_run:
        for key in old:
            _store().delete(key, missing_ok=True)
    return len(old)


class DeletionJournalMiddleware:
    """Notes each DELETE that succeeded, before its answer leaves.

    Inside ``RequestActivityMiddleware``, which knows whose request it is. A route that a later
    release adds is covered without a line of its own.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "DELETE":
            await self.app(scope, receive, send)
            return
        body = bytearray()

        async def reading():
            message = await receive()
            if message["type"] == "http.request" and len(body) <= MAX_BODY:
                body.extend(message.get("body", b""))
            return message

        async def answering(message):
            if (
                message["type"] == "http.response.start"
                and 200 <= message["status"] < 300
            ):
                await self._note(scope, bytes(body))
            await send(message)

        await self.app(scope, reading, answering)

    @staticmethod
    async def _note(scope: Scope, body: bytes) -> None:
        path = (scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        path = path.split("?", 1)[0]
        users = authenticated_users()
        if _ACCOUNT.fullmatch(path) or not users:
            return
        query = scope.get("query_string", b"").decode("latin-1")
        target = f"{path}?{query}" if query else path
        text = body.decode("utf-8", "replace") if body else None
        for user_id in users:
            await asyncio.to_thread(note, user_id, target, text)
