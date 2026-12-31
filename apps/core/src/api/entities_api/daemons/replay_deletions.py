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
What the backup does not hold is passed over. Run it before anybody can use the restored system,
and again until nothing waits.

Usage (inside the API container)
────────────────────────────────
  python -m src.api.entities_api.daemons.replay_deletions --since 2026-12-30T03:00:00Z [--dry-run]

  --since is the moment at which the backup was begun, with its time zone: a deletion of before
  it is in the backup already, and repeating "delete all" of then would take what came after it.

Exit status: 0 everything is repeated, 1 something waits or is not known, 2 a wrong --since.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence, TextIO

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from src.api.entities_api.app import app
from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.models.models import ApiKey, User
from src.api.entities_api.services.deletion_journal import Entry, entries, keep_days
from src.api.entities_api.services.erasure_state import subject_hash
from src.api.entities_api.services.request_activity import track_authenticated_request
from src.api.entities_api.services.user_service import UserService

DONE, GONE, WAITS = "repeated", "not in the backup", "waiting"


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


async def _send(
    client: httpx.AsyncClient, user_id: str, entry: Entry
) -> tuple[str, str]:
    """The entry's request, sent again as the account that sent it."""

    async def caller() -> ApiKey:
        track_authenticated_request(user_id)
        # The first request passed the check of its key, whatever kind of key that was.
        return ApiKey(user_id=user_id, is_protected=True)

    app.dependency_overrides[get_api_key] = caller
    try:
        answer = await client.request(
            "DELETE",
            entry.target,
            content=entry.body,
            headers={"Content-Type": "application/json"} if entry.body else None,
        )
    finally:
        del app.dependency_overrides[get_api_key]
    if answer.is_success:
        return DONE, ""
    return (GONE, "") if answer.status_code == 404 else (WAITS, str(answer.status_code))


async def _repeat(found: list[Entry], out: TextIO, dry_run: bool) -> Counter:
    accounts = _accounts()
    counts: Counter = Counter()

    def tell(state: str, user_id: Optional[str], what: str, why: str = "") -> None:
        counts[state] += 1
        if state != GONE:
            print(" ".join([f"{state}:", user_id or "", what, why]).rstrip(), file=out)

    erased = {entry.subject for entry in found if entry.target is None}
    for user_id in sorted(accounts[subject] for subject in erased & accounts.keys()):
        state, why = ("found", "") if dry_run else await _erase(user_id)
        tell(state, user_id, "the account", why)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as client:
        for entry in found:
            if entry.subject in erased:
                continue
            state, why, user_id = GONE, "", accounts.get(entry.subject)
            if user_id is not None:
                state, why = (
                    ("found", "") if dry_run else await _send(client, user_id, entry)
                )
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
    return 1 if counts[WAITS] or since < reach else 0


if __name__ == "__main__":
    sys.exit(main())
