"""Session time that the platform bills (spec 016, sandbox time).

Before a session is started, Core is asked to hold its time with the billing service; where the
platform bills none, Core says so and nothing is kept here. A session that was held for is not
started without the hold, lasts no longer than the time the hold covers, and its time is told to
Core when it ends, whatever ends it. What Core does not learn this way it reads from the list of
this service (``listing``), so that a report that was lost is not lost with it.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

log = logging.getLogger("sandbox.coding")

#: How long a closed session whose report Core did not accept is kept and reported again.
KEEP_SECONDS = 24 * 3600


class NoCredit(Exception):
    """Core refused the session: the account's credit does not cover its time."""


class BillingUnavailable(Exception):
    """Whether the session's time is held is not known, so it does not start."""


#: ``(session_id, run_id, attempt_id, lifetime_seconds)``: the seconds that the hold covers, or
#: None where sandbox time is not billed; raises NoCredit.
Hold = Callable[[str, str, str, int], Awaitable["int | None"]]
#: ``(session_id, elapsed_ms, opened)``: whether Core has recorded it.
Report = Callable[[str, int, bool], Awaitable[bool]]


@dataclass
class BilledSession:
    session_id: str
    #: The most that the session may last; None until Core has said it.
    max_seconds: int | None = None
    #: When the session started, on this service's clock; None before it did.
    started_at: float | None = None
    closed_at: float | None = None
    elapsed_ms: int = 0

    @property
    def opened(self) -> bool:
        return self.started_at is not None

    @property
    def closed(self) -> bool:
        return self.closed_at is not None


class SessionTime:
    """The billed sessions of this service that Core has not recorded the end of."""

    def __init__(
        self,
        hold: Hold,
        report: Report,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._hold = hold
        self._report = report
        self._clock = clock
        self.sessions: dict[str, BilledSession] = {}

    async def hold(
        self, run_id: str, attempt_id: str, lifetime_seconds: int
    ) -> BilledSession | None:
        """The time of a new session, held before it is started; None where none is billed.

        The id is listed before Core is asked, so that a pass of Core's that reads the list
        never takes a session that is being opened for one that is gone.
        """
        session_id = secrets.token_hex(16)
        entry = self.sessions[session_id] = BilledSession(session_id)
        try:
            granted = await self._hold(session_id, run_id, attempt_id, lifetime_seconds)
        except NoCredit:
            del self.sessions[session_id]
            raise
        except asyncio.CancelledError:
            self._close(entry)  # the sweep reports it
            raise
        except Exception:
            # Core may hold credit for it: it is told that the session never started.
            await self.end(entry)
            raise BillingUnavailable from None
        if granted is None:
            del self.sessions[session_id]
            return None
        entry.max_seconds = granted
        return entry

    def started(self, entry: BilledSession) -> None:
        entry.started_at = self._clock()

    def _close(self, entry: BilledSession) -> bool:
        if entry.closed:
            return False
        now = self._clock()
        entry.closed_at = now
        if entry.started_at is not None:
            entry.elapsed_ms = max(0, int((now - entry.started_at) * 1000))
        return True

    async def end(self, entry: BilledSession) -> None:
        """The session ended, or did not start. The first end counts."""
        if self._close(entry):
            await self.report(entry)

    async def report(self, entry: BilledSession) -> None:
        try:
            recorded = await self._report(
                entry.session_id, entry.elapsed_ms, entry.opened
            )
        except Exception:
            recorded = False
        if recorded:
            self.sessions.pop(entry.session_id, None)
        else:
            log.warning("The end of a billed session was not recorded yet.")

    async def retry(self) -> None:
        """Report again what Core did not accept; give it up after a day."""
        for entry in list(self.sessions.values()):
            if entry.closed_at is None:
                continue
            if self._clock() - entry.closed_at > KEEP_SECONDS:
                self.sessions.pop(entry.session_id, None)
                continue
            await self.report(entry)

    def listing(self) -> list[dict[str, Any]]:
        """What Core asks for: the sessions that it has not recorded the end of."""
        now = self._clock()
        found = []
        for entry in self.sessions.values():
            elapsed = entry.elapsed_ms
            if not entry.closed and entry.started_at is not None:
                elapsed = max(0, int((now - entry.started_at) * 1000))
            found.append(
                {
                    "session_id": entry.session_id,
                    "elapsed_ms": elapsed,
                    "closed": entry.closed,
                    "opened": entry.opened,
                }
            )
        return found
