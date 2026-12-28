"""One metered platform-tool call, from its admission to its settlement or release.

A row is committed before the billing service is asked to admit the call. Whatever ends the call
(an answer, an error, a cancel, a closed stream) records one outcome and asks for the settlement
or the release. What a dead process or a failed request left open is finished later from the row
(daemons/reconcile_tool_invocations.py).
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Coroutine, Optional

from anyio import CancelScope

from src.api.entities_api.clients.platform_tool_billing_bridge import (
    InsufficientPlatformToolCredit,
    PlatformToolBillingBridge,
    ToolAdmissionReceipt,
)
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import create_account_task
from src.api.entities_api.services.tool_invocation_service import ToolInvocationService

LOG = LoggingUtility()


def _write(method: str, /, sessions: Optional[Callable] = None, **values: Any) -> None:
    """One short transaction of the invocation ledger."""
    if sessions is None:
        from src.api.entities_api.db.database import SessionLocal

        sessions = SessionLocal
    with sessions() as db, db.begin():
        getattr(ToolInvocationService, method)(db, **values)


async def confirm(
    bridge: PlatformToolBillingBridge,
    *,
    attempt_id: str,
    owner_user_id: str,
    billing_outcome: str,
    sessions: Optional[Callable] = None,
) -> bool:
    """Ask the billing service to settle or release a recorded outcome, and record its yes."""
    action = "settle" if billing_outcome == "billable" else "reject"
    await asyncio.to_thread(
        _write, "record_ask", sessions=sessions, attempt_id=attempt_id
    )
    try:
        if action == "settle":
            await bridge.settle(core_user_id=owner_user_id, attempt_id=attempt_id)
        else:
            await bridge.reject(core_user_id=owner_user_id, attempt_id=attempt_id)
    except Exception as exc:
        LOG.error(
            "platform tool billing %s failed attempt=%s (%s)",
            action,
            attempt_id,
            type(exc).__name__,
        )
        return False
    await asyncio.to_thread(
        _write, "record_confirmation", sessions=sessions, attempt_id=attempt_id
    )
    return True


class PlatformToolAttempt:
    """The row, the admission and the end of one call.

    Each step runs in a task of its own, so that a cancel cannot cut it in half: the row that is
    being written is written, the admission that is under way is answered before the release
    follows it, and the account counts as active for erasure until the call is closed.
    """

    def __init__(
        self,
        bridge: PlatformToolBillingBridge,
        *,
        attempt_id: str,
        owner_user_id: str,
        tool_name: str,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        action_id: str,
        tool_call_id: Optional[str],
        stores_requested: int,
    ) -> None:
        self.attempt_id = attempt_id
        self.closed = False
        self._bridge = bridge
        self._owner = owner_user_id
        self._tool = tool_name
        self._run_id = run_id
        self._action_id = action_id
        self._row = {
            "attempt_id": attempt_id,
            "owner_user_id": owner_user_id,
            "tool_name": tool_name,
            "run_id": run_id,
            "thread_id": thread_id,
            "assistant_id": assistant_id,
            "action_id": action_id,
            "tool_call_id": tool_call_id,
            "stores_requested": stores_requested,
        }
        self._opening: Optional[asyncio.Task] = None
        self._admitting: Optional[asyncio.Task] = None

    def _detached(self, coroutine: Coroutine) -> asyncio.Task:
        return create_account_task(self._owner, lambda: coroutine)

    async def open(self) -> None:
        """Commit the pending row. A quarantined account is refused here."""
        self._opening = self._detached(
            asyncio.to_thread(_write, "create_pending", **self._row)
        )
        await asyncio.shield(self._opening)

    async def admit(self) -> ToolAdmissionReceipt:
        self._admitting = self._detached(
            self._bridge.admit(
                core_user_id=self._owner,
                attempt_id=self.attempt_id,
                tool_name=self._tool,
                run_id=self._run_id,
                action_id=self._action_id,
            )
        )
        receipt = await asyncio.shield(self._admitting)
        await asyncio.to_thread(
            _write,
            "record_price_version",
            attempt_id=self.attempt_id,
            price_version=receipt.price_version,
        )
        return receipt

    async def close(
        self,
        terminal_status: str,
        billing_outcome: str,
        *,
        stores_succeeded: int = 0,
        stores_failed: int = 0,
        result_count: int = 0,
    ) -> None:
        """Record the outcome and settle or release, once, whatever cancels the caller."""
        if self.closed:
            return
        self.closed = True
        task = self._detached(
            self._finish(
                terminal_status,
                billing_outcome,
                stores_succeeded=stores_succeeded,
                stores_failed=stores_failed,
                result_count=result_count,
            )
        )
        with CancelScope(shield=True):
            await asyncio.shield(task)

    async def _finish(
        self, terminal_status: str, billing_outcome: str, **counts: int
    ) -> None:
        if self._opening is None:
            return
        await asyncio.wait({self._opening})
        if self._opening.exception() is not None:
            return  # No row was committed, so nothing was asked and nothing is held.

        # Nothing is held where the admission was never sent or was refused for lack of credit.
        held = self._admitting is not None
        if held:
            await asyncio.wait({self._admitting})
            held = not isinstance(
                self._admitting.exception(), InsufficientPlatformToolCredit
            )

        await asyncio.to_thread(
            _write,
            "finalize",
            attempt_id=self.attempt_id,
            terminal_status=terminal_status,
            billing_outcome=billing_outcome,
            stores_requested=self._row["stores_requested"],
            **counts,
        )
        if not held:
            await asyncio.to_thread(
                _write, "record_confirmation", attempt_id=self.attempt_id
            )
            return
        await confirm(
            self._bridge,
            attempt_id=self.attempt_id,
            owner_user_id=self._owner,
            billing_outcome=billing_outcome,
        )
