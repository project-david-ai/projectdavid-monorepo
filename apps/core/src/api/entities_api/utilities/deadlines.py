"""A deadline on a stream that somebody reads (specs/005-run-execution, FR-024)."""

import asyncio
import time


async def before_deadline(stream, deadline: float | None):
    """The items of ``stream``, none of them awaited after ``deadline`` (epoch seconds).

    Raises ``TimeoutError``. The deadline is held while the next item is awaited and never
    across the ``yield``: an ``asyncio.timeout`` around a ``yield`` cancels whatever its task
    does when it expires, also the reader of the stream, which then sees a cancellation and
    not a timeout, and cancels the Run (INV-RUN-15). What has already arrived is delivered.
    """
    while True:
        try:
            async with asyncio.timeout(
                None if deadline is None else max(0, deadline - time.time())
            ):
                item = await anext(stream)
        except StopAsyncIteration:
            return
        yield item
