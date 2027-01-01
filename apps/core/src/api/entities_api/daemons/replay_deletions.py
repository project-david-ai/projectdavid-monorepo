# src/api/entities_api/daemons/replay_deletions.py
#!/usr/bin/env python3
"""
replay_deletions.py
───────────────────
Repeats, on a database that was restored from a backup, what was deleted since the backup was
made (INV-ARC-14, docs/restoring-a-backup.md).

The deletions stand in the file storage (services/deletion_journal.py). Accounts that were being
erased are erased first. Every other deletion is sent again as the same account through the same
route, so that it does what it did then, and nothing is deleted that this account may not delete.
Where that account may not, or is not there yet (an administrator of after the backup), a deletion
in somebody else's account is asked for as its owner. What only an administrator can end, a
portal's key, needs none here: one asked for it then. What the backup does not hold is passed
over. A thread's workspace is not in the database and may have been made again since: only the
repository that it was cloned from is forgotten once more. Run it before anybody can use the
restored system, and again until nothing waits.

Usage (inside the API container)
────────────────────────────────
  python -m src.api.entities_api.daemons.replay_deletions --since 2026-12-30T03:00:00Z [--dry-run]

  --since is the moment at which the backup was begun, with its time zone: a deletion of before
  it is in the backup already, and repeating "delete all" of then would take what came after it.

Exit status: 0 everything is repeated, 1 something waits or is not known (an entry that cannot be
read says only when something was deleted), 2 a wrong --since.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence, TextIO
from urllib.parse import unquote

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from src.api.entities_api.app import app
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.models.models import ApiKey, User
from src.api.entities_api.routers.admin_router import _administrator
from src.api.entities_api.services import coding_git
from src.api.entities_api.services.deletion_journal import (
    ACCOUNT,
    WORKSPACE,
    Entry,
    entries,
    keep_days,
)
from src.api.entities_api.services.erasure_state import subject_hash
from src.api.entities_api.services.request_activity import track_authenticated_request
from src.api.entities_api.services.user_service import UserService

DONE, GONE, WAITS = "repeated", "not in the backup", "waiting"
LOST = "cannot be read"

#: The end of a Portal's key: whose it was and its first characters.
SERVICE_KEY = re.compile(r"/v1/admin/users/([^/]+)/keys/([^/]+)/protection")


def _accounts() -> dict[str, str]:
    """The accounts of the restored database by the hash that an entry names them with."""
    with SessionLocal() as db:
        return {
            subject_hash(user_id): user_id for user_id in db.scalars(select(User.id))
        }


async def _erase(user_id: str) -> tuple[str, str]:
    try:
        await asyncio.to_thread(UserService().erase_user, user_id)
    except HTTPException as refused:
        return WAITS, f"{refused.status_code} {refused.detail}"
    return DONE, ""


def _protect(user_id: str, prefix: str) -> None:
    """A Portal's key as it was when it was ended. The backup can hold it from before the Portal
    took it, as an ordinary key, which the route that ends a Portal's would not find."""
    with SessionLocal() as db:
        db.query(ApiKey).filter_by(user_id=user_id, prefix=prefix).update(
            {"is_protected": True}
        )
        db.commit()


def _forget_repository(user_id: str, thread_id: str) -> tuple[str, str]:
    with SessionLocal() as db:
        there = coding_git.delete_binding(db, thread_id, user_id)
        db.commit()
    return (DONE if there else GONE), ""


async def _send(
    client: httpx.AsyncClient, user_id: str, entry: Entry, target: str
) -> tuple[str, str]:
    """The entry's request, sent again as this account."""
    workspace = WORKSPACE.fullmatch(target.split("?", 1)[0])
    if workspace:
        thread_id = unquote(workspace.group(1))
        return await asyncio.to_thread(_forget_repository, user_id, thread_id)
    service_key = SERVICE_KEY.fullmatch(target)
    if service_key:
        await asyncio.to_thread(_protect, *map(unquote, service_key.groups()))

    async def caller() -> ApiKey:
        track_authenticated_request(user_id)
        # The first request passed the check of its key, whatever kind of key that was.
        return ApiKey(user_id=user_id, is_protected=True)

    app.dependency_overrides[get_api_key] = caller
    # And that of its administrator, whom the backup may not know.
    app.dependency_overrides[_administrator] = lambda: user_id
    try:
        answer = await client.request(
            entry.method,
            target,
            content=entry.body,
            headers={"Content-Type": "application/json"} if entry.body else None,
        )
    finally:
        del app.dependency_overrides[get_api_key]
        del app.dependency_overrides[_administrator]
    if answer.is_success:
        return DONE, ""
    return (GONE, "") if answer.status_code == 404 else (WAITS, str(answer.status_code))


async def _ask(
    client: httpx.AsyncClient, accounts: dict[str, str], entry: Entry, dry_run: bool
) -> tuple[str, str, str]:
    """What became of the entry's request, whose it was and why."""
    asked, owner = accounts.get(entry.subject), accounts.get(entry.owner)
    if entry.owner and owner is None:
        return GONE, "", ""
    state, whose, why = GONE, "", ""
    # Whoever asked had the right to. Where the backup does not know that, the owner has it.
    for user_id in dict.fromkeys(each for each in (asked, owner) if each):
        target = entry.target.replace(ACCOUNT, owner, 1) if owner else entry.target
        whose = user_id
        state, why = (
            ("found", "") if dry_run else await _send(client, user_id, entry, target)
        )
        if state in ("found", DONE):
            break
    return state, whose, why


async def _repeat(found: list[Entry], out: TextIO, dry_run: bool) -> Counter:
    accounts = _accounts()
    counts: Counter = Counter()

    def tell(state: str, user_id: Optional[str], what: str, why: str = "") -> None:
        counts[state] += 1
        if state != GONE:
            print(" ".join(filter(None, [f"{state}:", user_id, what, why])), file=out)

    for entry in found:
        if entry.subject is None:
            tell(LOST, None, entry.key)
    # What a run repeats is noted again, so the next one finds the same deletion twice.
    found = list({each.what: each for each in found if each.subject}.values())
    erased = {entry.subject for entry in found if entry.target is None}
    for user_id in sorted(accounts[subject] for subject in erased & accounts.keys()):
        state, why = ("found", "") if dry_run else await _erase(user_id)
        tell(state, user_id, "the account", why)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        for entry in found:
            if entry.subject in erased or entry.owner in erased:
                continue
            state, user_id, why = await _ask(client, accounts, entry, dry_run)
            tell(state, user_id, entry.target, why)
    return counts


def main(argv: Optional[Sequence[str]] = None, *, out: Optional[TextIO] = None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(
        description="Repeat the deletions made since a backup was made"
    )
    parser.add_argument(
        "--since",
        required=True,
        help="when the backup was begun, with its time zone: 2026-12-30T03:00:00Z",
    )
    parser.add_argument("--dry-run", action="store_true", help="only say what would go")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    try:
        since = datetime.fromisoformat(args.since)
    except ValueError:
        since = None
    if since is None or since.tzinfo is None or since > now:
        print("--since needs a past moment with its time zone.", file=out)
        return 2

    counts = asyncio.run(_repeat(entries(since), out, args.dry_run))
    print(
        ", ".join(f"{state}: {n}" for state, n in counts.items())
        or "Nothing was deleted since.",
        file=out,
    )
    reach = now - timedelta(days=keep_days())
    if since < reach:
        print(
            f"Deletions are noted for {keep_days()} days: what was deleted before "
            f"{reach:%Y-%m-%d %H:%M}Z is not known here.",
            file=out,
        )
    return 1 if counts[WAITS] or counts[LOST] or since < reach else 0


if __name__ == "__main__":
    sys.exit(main())
