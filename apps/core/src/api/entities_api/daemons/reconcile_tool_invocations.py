"""Finish the metered tool calls that did not finish themselves (GAP-181, INV-TOL-09).

A pass does two things. It closes, as not billable, each pending attempt whose call cannot
continue: its Run or its Action has ended, or is gone. Age alone never closes one. Then it asks
the billing service again to settle or release every recorded outcome that it has not confirmed,
less often each time the service did not answer yes.

One pass by default; ``--serve`` repeats it. Releases need the billing bridge
(``PLATFORM_TOOL_BILLING_*``); without it a pass still closes what cannot continue.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time

from projectdavid_common.validation import StatusEnum
from sqlalchemy import select

from src.api.entities_api.clients.platform_tool_billing_bridge import (
    PlatformToolBillingBridge,
    PlatformToolBillingUnavailable,
)
from src.api.entities_api.models.models import Action, Run
from src.api.entities_api.services.runs_service import TERMINAL_RUN_STATUSES
from src.api.entities_api.services.tool_invocation_lifecycle import confirm
from src.api.entities_api.services.tool_invocation_service import (
    ToolInvocationConflict,
    ToolInvocationService,
)

log = logging.getLogger(__name__)

PAGE = 100
INTERVAL_SECONDS = 30
FIRST_RETRY_SECONDS = 60
LONGEST_RETRY_SECONDS = 6 * 3600
_ENDED_ACTION = (
    StatusEnum.completed.value,
    StatusEnum.failed.value,
    StatusEnum.cancelled.value,
    StatusEnum.expired.value,
)


def _value(status) -> str:
    return getattr(status, "value", status)


def call_cannot_continue(db, row: dict) -> bool:
    """Proof, never age (constitution II): the Run or the Action of the call has ended or is gone.

    An Action is ended by the call itself, or by whoever took the Run from a lost worker or
    cancelled it; a Run that is gone or terminal takes no further output.
    """
    run = db.execute(select(Run.status).where(Run.id == row["run_id"])).first()
    if run is None or _value(run.status) in {
        _value(status) for status in TERMINAL_RUN_STATUSES
    }:
        return True
    action = db.execute(
        select(Action.status).where(Action.id == row["action_id"])
    ).first()
    return action is None or _value(action.status) in _ENDED_ACTION


def close_dead_calls(sessions) -> int:
    """Close the pending attempts whose call cannot continue. Returns how many."""
    closed, after = 0, ""
    while True:
        with sessions() as db:
            rows = ToolInvocationService.pending(db, after=after, limit=PAGE)
        if not rows:
            return closed
        after = rows[-1]["attempt_id"]
        for row in rows:
            try:
                with sessions() as db, db.begin():
                    if not call_cannot_continue(db, row):
                        continue
                    ToolInvocationService.finalize(
                        db,
                        attempt_id=row["attempt_id"],
                        terminal_status="failed",
                        billing_outcome="non_billable_failure",
                    )
                closed += 1
            except ToolInvocationConflict:
                continue  # The call recorded its own outcome meanwhile.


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
            rows = ToolInvocationService.unconfirmed(db, after=after, limit=PAGE)
        if not rows:
            return confirmed
        after = rows[-1]["attempt_id"]
        now_us = time.time_ns() // 1_000
        for row in rows:
            if _due(row, now_us):
                confirmed += await confirm(
                    bridge,
                    attempt_id=row["attempt_id"],
                    owner_user_id=row["owner_user_id"],
                    billing_outcome=row["billing_outcome"],
                    sessions=sessions,
                )


def sweep(sessions) -> tuple[int, int]:
    closed = close_dead_calls(sessions)
    try:
        bridge = PlatformToolBillingBridge.load()
    except PlatformToolBillingUnavailable:
        return closed, 0
    return closed, asyncio.run(confirm_outcomes(sessions, bridge))


def serve(sessions) -> None:
    while True:
        try:
            sweep(sessions)
        except Exception as exc:
            log.warning("Tool invocation sweep deferred (%s)", type(exc).__name__)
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
