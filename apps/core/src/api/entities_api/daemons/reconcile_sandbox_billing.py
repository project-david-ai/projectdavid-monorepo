"""Finish the billed coding sessions that did not finish themselves (spec 016, INV-COD-58).

A pass does two things. It closes each pending session that the sandbox service no longer runs:
one that the service lists as ended takes the time it says, and one that it does not know at all
takes the time that was last seen. Age alone never closes one, and nothing is closed while the
sandbox service cannot be asked. Then it asks the billing service again to settle or release
every recorded outcome that it has not confirmed, less often each time the service did not
answer yes.

One pass by default; ``--serve`` repeats it. Settlements need the billing bridge
(``SANDBOX_BILLING_*``); without it a pass still records what ended.

``--close SESSION_ID`` is for the session that no pass can close, because the sandbox service
cannot be asked any more. An operator who knows that its sandbox stopped adds
``--confirmed-stopped``; without that nothing is written.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from typing import Callable, Optional

import httpx

from src.api.entities_api.clients.sandbox_billing_bridge import (
    SandboxBillingBridge,
    SandboxBillingUnavailable,
)
from src.api.entities_api.services import coding_tool
from src.api.entities_api.services.sandbox_billing_lifecycle import confirm
from src.api.entities_api.services.sandbox_billing_service import (
    SESSION_ID_PATTERN,
    SandboxBillingConflict,
    SandboxBillingService,
)
from src.api.entities_api.services.sandbox_key import key_for_sandbox

log = logging.getLogger(__name__)

PAGE = 100
INTERVAL_SECONDS = 30
FIRST_RETRY_SECONDS = 60
LONGEST_RETRY_SECONDS = 6 * 3600


def listed_sessions() -> Optional[dict[str, dict]]:
    """The billed sessions that the sandbox service holds, by id; None when it cannot be asked."""
    base, key = coding_tool.sandbox_base_url(), key_for_sandbox()
    if not base or not key:
        return None
    try:
        with httpx.Client(
            timeout=httpx.Timeout(10, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.get(
                base + "/ws/internal/coding/billing", headers={"X-API-Key": key}
            )
        if response.status_code != 200:
            return None
        sessions = response.json()["sessions"]
        found = {}
        for entry in sessions:
            session_id, elapsed = entry["session_id"], entry["elapsed_ms"]
            if (
                SESSION_ID_PATTERN.fullmatch(session_id) is None
                or not isinstance(elapsed, int)
                or isinstance(elapsed, bool)
                or elapsed < 0
                or not isinstance(entry["closed"], bool)
                or not isinstance(entry["opened"], bool)
            ):
                return None  # an answer that is not the agreed one says nothing
            found[session_id] = entry
        return found
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def _pending_rows(sessions) -> list[dict]:
    rows, after = [], ""
    while True:
        with sessions() as db:
            page = SandboxBillingService.pending(db, after=after, limit=PAGE)
        if not page:
            return rows
        after = page[-1]["session_id"]
        rows.extend(page)


def close_ended_sessions(
    sessions, listed: Callable[[], Optional[dict[str, dict]]] = listed_sessions
) -> int:
    """Record the outcome of the pending sessions that ended. Returns how many.

    The rows are read before the list, so that a session which was opened in between, and which
    the list therefore need not name, is not among the rows.
    """
    rows = _pending_rows(sessions)
    if not rows:
        return 0
    live = listed()
    if live is None:
        return 0
    closed = 0
    for row in rows:
        entry = live.get(row["session_id"])
        try:
            with sessions() as db, db.begin():
                if entry is None:
                    # The service no longer knows it: it ran at least as long as it was seen to.
                    SandboxBillingService.finalize(
                        db,
                        session_id=row["session_id"],
                        elapsed_ms=None,
                        opened=True,
                    )
                elif entry["closed"]:
                    SandboxBillingService.finalize(
                        db,
                        session_id=row["session_id"],
                        elapsed_ms=entry["elapsed_ms"],
                        opened=entry["opened"],
                    )
                else:
                    if entry["opened"]:
                        SandboxBillingService.mark_seen(
                            db,
                            session_id=row["session_id"],
                            elapsed_ms=entry["elapsed_ms"],
                        )
                    continue
            closed += 1
        except SandboxBillingConflict:
            continue
    return closed


class CloseRefused(RuntimeError):
    """A session that an operator may not close by hand; the message says why."""


def close_by_hand(sessions, session_id: str, *, confirmed_stopped: bool) -> dict:
    """Record the outcome of a pending session on an operator's word; returns its row.

    Only once the time held for it has passed: nothing runs longer than that. It is billed for
    the time last seen, so a session never seen running is not billed. Without
    ``confirmed_stopped`` the row is only read.
    """
    with sessions() as db, db.begin():
        row = SandboxBillingService.row_for_operator(db, session_id)
        if row is None:
            raise CloseRefused("Core records no such session")
        if row["terminal_status"] != "pending":
            raise CloseRefused(f"it is closed already, as {row['terminal_status']}")
        if time.time_ns() // 1_000 < row["started_at_us"] + row["max_seconds"] * 10**6:
            raise CloseRefused("the time held for it has not passed")
        if confirmed_stopped:
            row = SandboxBillingService.finalize(
                db, session_id=session_id, elapsed_ms=None, opened=True
            )
    return row


def _due(row: dict, now_us: int) -> bool:
    asked = row["asked_at_us"]
    if asked is None:
        return True
    asks = max(int(row["confirm_asks"] or 0), 1)
    wait = min(FIRST_RETRY_SECONDS * 2 ** min(asks - 1, 20), LONGEST_RETRY_SECONDS)
    return now_us - asked >= wait * 1_000_000


async def confirm_outcomes(sessions, bridge) -> int:
    """Ask again for every recorded outcome that was not confirmed. Returns how many were."""
    confirmed, after = 0, ""
    while True:
        with sessions() as db:
            rows = SandboxBillingService.unconfirmed(db, after=after, limit=PAGE)
        if not rows:
            return confirmed
        after = rows[-1]["session_id"]
        now_us = time.time_ns() // 1_000
        for row in rows:
            if _due(row, now_us):
                confirmed += await confirm(
                    bridge,
                    session_id=row["session_id"],
                    owner_user_id=row["owner_user_id"],
                    billing_outcome=row["billing_outcome"],
                    sessions=sessions,
                )


def sweep(sessions) -> tuple[int, int]:
    closed = close_ended_sessions(sessions)
    try:
        bridge = SandboxBillingBridge.load()
    except SandboxBillingUnavailable:
        return closed, 0
    return closed, asyncio.run(confirm_outcomes(sessions, bridge))


def serve(sessions) -> None:
    while True:
        try:
            sweep(sessions)
        except Exception as exc:
            log.warning("Sandbox billing sweep deferred (%s)", type(exc).__name__)
        time.sleep(INTERVAL_SECONDS)


def main() -> None:
    from src.api.entities_api.db.database import SessionLocal

    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--serve", action="store_true")
    action.add_argument("--close", metavar="SESSION_ID")
    parser.add_argument("--confirmed-stopped", action="store_true")
    args = parser.parse_args()
    if args.confirmed_stopped and not args.close:
        parser.error("--confirmed-stopped goes with --close")
    if args.close:
        try:
            row = close_by_hand(
                SessionLocal, args.close, confirmed_stopped=args.confirmed_stopped
            )
        except (CloseRefused, ValueError) as exc:
            print(f"not closed: {exc}", file=sys.stderr)
            parser.exit(1)
        if args.confirmed_stopped:
            print(f"closed: {row['billing_outcome']} billed_ms={row['billed_ms'] or 0}")
        else:
            print(
                f"pending: seen_ms={row['seen_ms']} max_seconds={row['max_seconds']}; "
                "nothing written, add --confirmed-stopped once its sandbox is known to be stopped"
            )
        return
    if args.serve:
        serve(SessionLocal)
        return
    closed, confirmed = sweep(SessionLocal)
    print(f"closed={closed} confirmed={confirmed}")


if __name__ == "__main__":
    main()
