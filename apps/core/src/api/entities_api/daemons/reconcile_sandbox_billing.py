"""Finish the billed coding sessions that did not finish themselves (spec 016, INV-COD-58).

A pass does two things. It closes each pending session that the sandbox service no longer runs:
one that the service lists as ended takes the time it says, and one that it does not know at all
takes the time that was last seen. Age alone never closes one, and nothing is closed while the
sandbox service cannot be asked. Then it asks the billing service again to settle or release
every recorded outcome that it has not confirmed, less often each time the service did not
answer yes.

One pass by default; ``--serve`` repeats it. Settlements need the billing bridge
(``SANDBOX_BILLING_*``); without it a pass still records what ended.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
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
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    if args.serve:
        serve(SessionLocal)
        return
    closed, confirmed = sweep(SessionLocal)
    print(f"closed={closed} confirmed={confirmed}")


if __name__ == "__main__":
    main()
