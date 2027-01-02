"""What is asked of the sandbox, counted since the service started (spec 016, FR-122).

Numbers alone: no account, thread or Run is named here or in an answer (INV-COD-62). A reader
that comes back takes the difference of two answers, and ``started_at`` tells it when the counts
began again. Counting never stops a call: nothing here raises.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, OrderedDict, deque
from typing import Any, Callable

#: The last start-up times that are kept, for a reader that comes back every few minutes.
STARTS = 200
#: The refusals that are remembered, so that a Run which asks again is not counted again.
REMEMBERED = 1000

#: Why a session or a workspace was refused: the account holds as many as it may, the service
#: does, the account has as many workspaces as it may, or the session could not be started.
REFUSALS = ("owner", "total", "workspaces", "failed")


class Measures:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.started_at = int(time.time())
        self._clock = clock
        self._lock = threading.Lock()  # a workspace is refused on a thread of its own
        self._opened = 0
        self._closed: Counter[str] = Counter()
        self._refused: Counter[str] = Counter()
        self._removed = 0
        self._starts: deque[float] = deque(maxlen=STARTS)
        self._told: OrderedDict[tuple[str, str], None] = OrderedDict()
        #: For each number of live sessions, the seconds in which there were that many.
        self._seconds_at: Counter[int] = Counter()
        self._live = 0
        self._since = clock()

    def live(self, sessions: int) -> None:
        """There are this many live sessions from now on."""
        with self._lock:
            self._count(sessions)

    def _count(self, sessions: int) -> None:
        now = self._clock()
        self._seconds_at[self._live] += now - self._since
        self._live, self._since = sessions, now

    def opened(self, seconds: float) -> None:
        """A session is ready, this long after its first call asked for it."""
        with self._lock:
            self._opened += 1
            self._starts.append(round(seconds, 2))

    def closed(self, reason: str) -> None:
        with self._lock:
            self._closed[reason] += 1

    def refused(self, reason: str, asked_by: str) -> None:
        """Count a refusal, once for whoever asks for the same again."""
        with self._lock:
            key = (reason, asked_by)
            if key not in self._told:
                self._refused[reason] += 1
            self._told[key] = None
            self._told.move_to_end(key)
            while len(self._told) > REMEMBERED:
                self._told.popitem(last=False)

    def removed(self) -> None:
        """A workspace's retention has ended."""
        with self._lock:
            self._removed += 1

    def read(self) -> dict[str, Any]:
        """Everything since the start. Nothing is reset: several readers never disturb each
        other."""
        with self._lock:
            self._count(self._live)
            return {
                "sessions": {
                    "live": self._live,
                    "opened": self._opened,
                    "closed": dict(sorted(self._closed.items())),
                    "seconds_at": {
                        str(level): round(seconds, 1)
                        for level, seconds in sorted(self._seconds_at.items())
                    },
                    "start_seconds": list(self._starts),
                },
                "refused": {reason: self._refused[reason] for reason in REFUSALS},
                "workspaces": {"removed": self._removed},
            }
