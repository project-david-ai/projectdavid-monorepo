"""One metered coding session, from its hold to its settlement or release (spec 016).

A row is committed before the billing service is asked to hold the session's time, and no session
is started without the hold. Whatever ends the session records one outcome and asks for the
settlement or the release. What a dead process or a failed request left open is finished later
from the row (daemons/reconcile_sandbox_billing.py).
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

from anyio import CancelScope

from src.api.entities_api.clients.sandbox_billing_bridge import (
    InsufficientSandboxCredit,
    SandboxBillingBridge,
    SandboxBillingUnavailable,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import create_account_task
from src.api.entities_api.services.sandbox_billing_service import SandboxBillingService

LOG = LoggingUtility()


def _write(method: str, /, sessions: Optional[Callable] = None, **values: Any) -> Any:
    """One short transaction of the session record."""
    if sessions is None:
        from src.api.entities_api.db.database import SessionLocal

        sessions = SessionLocal
    with sessions() as db, db.begin():
        return getattr(SandboxBillingService, method)(db, **values)


async def confirm(
    bridge: SandboxBillingBridge,
    *,
    session_id: str,
    owner_user_id: str,
    billing_outcome: str,
    sessions: Optional[Callable] = None,
) -> bool:
    """Ask the billing service to settle or release a recorded outcome, and record its yes."""
    action = "settle" if billing_outcome == "billable" else "reject"
    await asyncio.to_thread(
        _write, "record_ask", sessions=sessions, session_id=session_id
    )
    try:
        if action == "settle":
            await bridge.settle(core_user_id=owner_user_id, session_id=session_id)
        else:
            await bridge.reject(core_user_id=owner_user_id, session_id=session_id)
    except Exception as exc:
        LOG.error(
            "sandbox billing %s failed session=%s (%s)",
            action,
            session_id,
            type(exc).__name__,
        )
        return False
    await asyncio.to_thread(
        _write, "record_confirmation", sessions=sessions, session_id=session_id
    )
    return True


async def confirm_row(row: dict, *, sessions: Optional[Callable] = None) -> bool:
    """The same for a row just finalized; without the bridge the next pass asks."""
    if row.get("confirmed_at_us") is not None or row["terminal_status"] == "pending":
        return True
    try:
        bridge = SandboxBillingBridge.load()
    except SandboxBillingUnavailable:
        return False
    return await confirm(
        bridge,
        session_id=row["session_id"],
        owner_user_id=row["owner_user_id"],
        billing_outcome=row["billing_outcome"],
        sessions=sessions,
    )


async def _abandon(session_id: str, *, nothing_held: bool) -> None:
    """The session will not start: record that, so that whatever was held is released."""
    await asyncio.to_thread(
        _write, "finalize", session_id=session_id, elapsed_ms=None, opened=False
    )
    if nothing_held:
        await asyncio.to_thread(_write, "record_confirmation", session_id=session_id)


async def _admit(
    *,
    session_id: str,
    owner_user_id: str,
    run_id: str,
    attempt_id: str,
    max_seconds: int,
) -> int:
    await asyncio.to_thread(
        _write,
        "create_pending",
        session_id=session_id,
        owner_user_id=owner_user_id,
        run_id=run_id,
        attempt_id=attempt_id,
        max_seconds=max_seconds,
    )
    try:
        bridge = SandboxBillingBridge.load()
    except SandboxBillingUnavailable:
        await _abandon(session_id, nothing_held=True)
        raise
    try:
        receipt = await bridge.admit(
            core_user_id=owner_user_id,
            session_id=session_id,
            run_id=run_id,
            max_seconds=max_seconds,
        )
        await asyncio.to_thread(
            _write,
            "record_admission",
            session_id=session_id,
            price_version=receipt.price_version,
            max_seconds=receipt.max_seconds,
        )
    except InsufficientSandboxCredit:
        await _abandon(session_id, nothing_held=True)
        raise
    except Exception:
        # The answer is unknown: a hold may exist. The row is not billable, and the release is
        # asked for until the billing service confirms it.
        await _abandon(session_id, nothing_held=False)
        raise
    return receipt.max_seconds


async def admit_session(
    *,
    session_id: str,
    owner_user_id: str,
    run_id: str,
    attempt_id: str,
    max_seconds: int,
) -> int:
    """Record the session and hold its time; returns the seconds that the hold covers.

    The work runs in a task of its own, so that a caller that goes away cannot cut it in half,
    and the account counts as active for erasure until it is done.
    """
    task = create_account_task(
        owner_user_id,
        lambda: _admit(
            session_id=session_id,
            owner_user_id=owner_user_id,
            run_id=run_id,
            attempt_id=attempt_id,
            max_seconds=max_seconds,
        ),
    )
    with CancelScope(shield=True):
        return await asyncio.shield(task)


def close_session(
    *, session_id: str, elapsed_ms: Optional[int], opened: bool
) -> dict[str, Any]:
    """Record a session's outcome; the settlement or release is asked for afterwards."""
    return _write(
        "finalize", session_id=session_id, elapsed_ms=elapsed_ms, opened=opened
    )
