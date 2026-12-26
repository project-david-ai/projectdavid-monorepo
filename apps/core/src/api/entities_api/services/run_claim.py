"""One request executes a Run at a time, and none after it has ended (spec 005, INV-RUN-13).

The engine of an Agent Mode Run holds a lease on the Run's newest execution attempt
(``harness/lease.py``). This is the same kind of lease for every request that executes a Run,
ordinary chat included, taken by the completions route before anything runs: an engine-owned key of
the Run's metadata that names its holder and when the holder was last seen, taken and renewed under
the Run's row lock. A worker that was killed stops renewing, so its claim expires as a lease does.
No client writes or reads it.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Callable

import anyio
from fastapi import HTTPException
from projectdavid_common.utilities.logging_service import LoggingUtility
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.harness import lease
from src.api.entities_api.models.models import Run
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.services.run_metadata_policy import EXECUTION_CLAIM_KEY

LOG = LoggingUtility()

#: A Run with one of these statuses has ended: nothing executes it again.
ENDED_STATUSES = frozenset({"completed", "failed", "cancelled", "expired"})
TEXT_ENDED = "This Run has ended: create a new Run."
#: How long a request waits for the one that handed the Run to its client to wind down.
HANDOFF_WAIT_SECONDS = 10.0


class Claimed(Exception):
    """Another request holds the Run; ``status`` is the Run's status when it was asked."""

    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


def _text(status: Any) -> str:
    return str(getattr(status, "value", status))


def _live(claim: Any) -> bool:
    if not isinstance(claim, dict):
        return False
    return time.time() - int(claim.get("seen_at") or 0) <= lease.stall_seconds()


def take(run: Any) -> str:
    """Take the claim of ``run``, whose row the caller holds locked and then commits.

    Raises 409 for a Run that has ended and ``Claimed`` while another request executes it. Returns
    the holder's token.
    """
    status = _text(run.status)
    if status in ENDED_STATUSES:
        raise HTTPException(status_code=409, detail=TEXT_ENDED)
    meta = dict(getattr(run, "meta_data", None) or {})
    if _live(meta.get(EXECUTION_CLAIM_KEY)):
        raise Claimed(status)
    holder = uuid.uuid4().hex
    meta[EXECUTION_CLAIM_KEY] = {"holder": holder, "seen_at": int(time.time())}
    run.meta_data = meta
    return holder


async def claim(transaction: Callable[[], str]) -> str:
    """The holder that ``transaction`` (which calls ``take``) returns.

    A Run that waits for its client may still be held for a moment by the request that asked the
    client: it gets that long to end. Any other Run that is held is refused at once.
    """
    deadline = time.monotonic() + HANDOFF_WAIT_SECONDS
    while True:
        try:
            return transaction()
        except Claimed as held:
            handed_over = held.status == StatusEnum.pending_action.value
            if not handed_over or time.monotonic() >= deadline:
                raise
        await anyio.sleep(0.1)


def _write(run_id: str, holder: str, *, drop: bool) -> bool:
    """Renew (or drop) the claim of ``holder``. False when the Run is no longer its own."""
    with SessionLocal() as db:
        read_committed(db)
        run = db.query(Run).filter(Run.id == run_id).with_for_update().first()
        if run is None:
            return False
        meta = dict(run.meta_data or {})
        if (meta.get(EXECUTION_CLAIM_KEY) or {}).get("holder") != holder:
            return False
        if drop:
            del meta[EXECUTION_CLAIM_KEY]
        else:
            meta[EXECUTION_CLAIM_KEY] = {"holder": holder, "seen_at": int(time.time())}
        run.meta_data = meta
        db.commit()
        return True


class RunClaim:
    """The claim that one request holds while it executes one Run."""

    def __init__(self, run_id: str, holder: str) -> None:
        self.run_id = run_id
        self.holder = holder
        #: Whether the execution began, which then releases the claim itself.
        self.started = False
        self._released = False
        self._stop: asyncio.Event | None = None
        self._beat: asyncio.Future | None = None

    def keep(self) -> None:
        """Renew the claim while the execution runs, however long one call takes."""
        self.started = True
        if self._beat is None:
            self._stop = asyncio.Event()
            self._beat = asyncio.ensure_future(self._heartbeat())

    async def _heartbeat(self) -> None:
        while not self._stop.is_set():
            try:
                # Waiting on an event, not sleeping, so that stopping is immediate.
                await asyncio.wait_for(
                    self._stop.wait(), timeout=lease.heartbeat_seconds()
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                if not await run_tracked_sync(
                    _write, self.run_id, self.holder, drop=False
                ):
                    return
            except Exception as exc:  # a failed renewal is tried again at the next beat
                LOG.warning("Run claim renewal failed for run %s: %s", self.run_id, exc)

    async def release(self) -> None:
        """Give the Run back; safe to call more than once, also while being cancelled."""
        if self._released:
            return
        self._released = True
        with anyio.CancelScope(shield=True):
            if self._beat is not None:
                self._stop.set()
                await self._beat
            try:
                await run_tracked_sync(_write, self.run_id, self.holder, drop=True)
            except Exception as exc:
                LOG.warning(
                    "Run claim of run %s is left to expire: %s", self.run_id, exc
                )
