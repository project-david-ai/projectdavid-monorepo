"""A deadline on a stream that somebody reads (specs/005-run-execution, FR-024)."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import contextmanager

#: How often a stream that says nothing is asked whether it is still wanted.
STOP_LOOK_SECONDS = 0.5


async def before_deadline(
    stream,
    deadline: float | None,
    stopped: threading.Event | None = None,
    *,
    ends: bool = False,
):
    """The items of ``stream``, none of them awaited after ``deadline`` (epoch seconds).

    Raises ``TimeoutError``. The deadline is held while the next item is awaited and never
    across the ``yield``: an ``asyncio.timeout`` around a ``yield`` cancels whatever its task
    does when it expires, also the reader of the stream, which then sees a cancellation and
    not a timeout, and cancels the Run (INV-RUN-15). What has already arrived is delivered.

    ``stopped`` is set by another thread when the Run was cancelled. It ends the wait for the
    next item as well, with ``CancelledError``: a provider may be silent for minutes before the
    first word of a reply, and nobody would look at the cancel until then. Where the reader keeps
    the words that it has read, and so leaves its loop at the next item after a cancel, ``ends``
    lets the items end there instead.
    """
    while True:
        try:
            async with asyncio.timeout(
                None if deadline is None else max(0, deadline - time.time())
            ) as wait:
                with _ended_by(stopped, wait):
                    item = await anext(stream)
        except StopAsyncIteration:
            return
        except TimeoutError:
            if stopped is None or not stopped.is_set():
                raise
            if ends:
                return
            raise asyncio.CancelledError() from None
        yield item


@contextmanager
def _ended_by(stopped: threading.Event | None, wait: asyncio.Timeout):
    """Let ``wait`` expire soon after ``stopped`` is set."""
    if stopped is None:
        yield
        return
    loop = asyncio.get_running_loop()

    def look():
        nonlocal next_look
        if stopped.is_set():
            wait.reschedule(loop.time())
        else:
            next_look = loop.call_later(STOP_LOOK_SECONDS, look)

    next_look = loop.call_later(STOP_LOOK_SECONDS, look)
    try:
        yield
    finally:
        next_look.cancel()
