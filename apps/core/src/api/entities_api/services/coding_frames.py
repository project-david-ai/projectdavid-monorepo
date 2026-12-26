"""Coding Runs that keep running when their stream closes (spec 016 T080, research D88).

A Run whose stream closes is cancelled (research E31, INV-HRN-06). A client that streams a coding
Run may ask instead, with ``keep_running``, that the Run go on (PI-21):

1. the attempt runs in a task of its own in the API's process, apart from the request that
   started it, as a managed provider call does (PI-18): its owner counts as active for account
   erasure until it ends, and only the owner's cancel, the Run's own end or the process's stop
   ends it (a stop cancels it, as it cancels a Run whose stream is open);
2. each frame of the stream is numbered and also written to the Run's buffer: a Redis stream under
   its owner's key, bounded in bytes, that expires and that the owner's erasure removes; the
   request that started the Run reads the frames from the task, each with its number;
3. the owner follows the buffer from any process with ``GET /v1/runs/{run_id}/stream``, after the
   last frame they read; the follower is told how many of the frames it asked for are gone, and
   when the stream stopped without its end (its worker was lost, the Run ended, the buffer is
   gone).

The buffer holds the frames that the owner's stream carries, capped like the model's view
(INV-COD-18), and nothing else keeps them: no table and no log.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import Counter, deque
from typing import Any, AsyncIterator, Deque, Optional, Set, Tuple

from anyio import CancelScope
from fastapi import HTTPException
from redis.exceptions import RedisError

from src.api.entities_api.services import request_activity
from src.api.entities_api.services.logging_service import LoggingUtility

LOG = LoggingUtility()

#: The bytes of frames that one Run's buffer holds: the oldest frames go first.
MAX_BYTES = 8 * 1024 * 1024
#: How far, in bytes of frames, the request that started the Run may fall behind it: a reader
#: further behind is let go with a note, and its client follows the buffer.
READER_BYTES = 8 * 1024 * 1024
#: A longer frame is held in the buffer as a note of its size; the stream that started the Run
#: still gets it whole.
MAX_FRAME_BYTES = 1024 * 1024
#: The buffer expires this long after its last frame, and this long after its end.
TTL_SECONDS = 3600
END_TTL_SECONDS = 600
#: A follower waits this long for frames at a time; after this long without any it looks at the
#: Run's attempt, and it reads this many frames at a time.
BLOCK_MILLISECONDS = 5000
IDLE_SECONDS = 15.0
READ_COUNT = 100
#: How many Runs of one owner keep running at once, unless ``CODING_KEPT_RUNS_PER_OWNER`` says
#: otherwise: each holds a task and a buffer of up to ``MAX_BYTES``, and no request waits for it.
DEFAULT_KEPT_RUNS_PER_OWNER = 8
#: How long a write to the buffer may take: a later one is counted as failed, never waited for
#: by the Run.
WRITE_SECONDS = 5.0
#: How long a stop of the process waits for its Runs to end their cancel. The server waits first
#: for the replies that are nearly done (``--timeout-graceful-shutdown`` in
#: docker/api/supervisord.conf), and a container is given ten seconds for both.
STOP_SECONDS = 4.0

TEXT_CODING_ONLY = "Only a coding Run keeps running when its stream closes."
TEXT_NEEDS_STREAM = "A Run keeps running only when it is streamed: set stream to true."
TEXT_RUNNING = "This Run is running already: follow its stream."
TEXT_TOO_MANY = "This account keeps as many Runs running as it may. Wait for one to end, or cancel one."
TEXT_UNAVAILABLE = "Runs that keep running are not available now."
TEXT_NO_STREAM = "This Run has no stream to follow."
TEXT_AFTER = "after must be the id of a frame of this Run's stream."

#: The notes that a reader gets in place of frames (``coding_stream`` frames).
OMITTED = "omitted"
BEHIND = "behind"
LOST = "lost"
WORKER_LOST = "worker_lost"
ENDED = "ended"
GONE = "gone"

_FRAME = "f"
_START = "start"
_END_MARK = "end"
_ID = re.compile(r"(\d{1,20})-(\d{1,20})")

_END = object()
_BEHIND = object()
# The Runs that keep running in this process, held so that a task whose reader left is not
# collected, and so that a stop of the process can cancel them.
_KEPT: Set[asyncio.Task] = set()
#: How many Runs of each owner this process keeps running, or is starting to.
_HELD: Counter = Counter()


def redis_client() -> Any:
    """The buffers' Redis: the API's own (``REDIS_URL``), asynchronous."""
    from src.api.entities_api.dependencies import get_redis_sync

    return get_redis_sync()


def frames_key(user_id: str, run_id: str) -> str:
    """The Run's buffer, under its owner's id, which erasure's scan finds."""
    return f"coding:frames:{user_id}:{run_id}"


def owner_pattern(user_id: str) -> str:
    """Every buffer of an owner, for erasure (Redis glob characters escaped)."""
    escaped = "".join("\\" + c if c in "*?[]\\" else c for c in user_id)
    return f"coding:frames:{escaped}:*"


def note(run_id: str, status: str, **counts: Optional[int]) -> str:
    """A ``coding_stream`` frame: what a reader is told in place of frames (``frames``: how many
    are gone, when that is known; ``bytes``: the size of a frame too long to hold)."""
    frame: dict = {"type": "coding_stream", "run_id": run_id, "status": status}
    frame.update({name: value for name, value in counts.items() if value is not None})
    return f"data: {json.dumps(frame)}\n\n"


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _parse(entry_id: Any) -> Tuple[int, int]:
    base, number = _text(entry_id).split("-", 1)
    return int(base), int(number)


def parse_after(value: Optional[str]) -> Optional[Tuple[int, int]]:
    """The frame id a follower read last, as (stream, number); None to follow from the start."""
    if value is None or value == "":
        return None
    match = _ID.fullmatch(value)
    if match is None:
        raise HTTPException(status_code=422, detail=TEXT_AFTER)
    return int(match[1]), int(match[2])


def _lease_state(run_id: str) -> str:
    """The state of the Run's newest attempt (``harness.lease``), from any process."""
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.harness import lease, recorder

    with SessionLocal() as db:
        return lease.lease_state(db, recorder.latest_epoch(db, run_id))


def is_coding_run(run_id: str) -> bool:
    """Whether the Run's own snapshot declares the coding tool (INV-COD-01)."""
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Run
    from src.api.entities_api.services import coding_tool

    with SessionLocal() as db:
        return coding_tool.run_declaration(db.get(Run, run_id)) is not None


async def _write(pipe: Any) -> None:
    """Apply a pipeline of the buffer, all or nothing; one that takes too long fails."""
    try:
        await asyncio.wait_for(pipe.execute(), timeout=WRITE_SECONDS)
    except asyncio.TimeoutError:
        raise RedisError("the buffer did not answer in time") from None


async def _close_stream(frames: Any) -> None:
    # The stream's own cleanup (the engine's, on a stop) runs whatever cancels the task.
    with CancelScope(shield=True):
        await frames.aclose()


class KeptRun:
    """One Run that keeps running: its attempt in a task, its frames numbered for the request
    that started it and written to its buffer."""

    def __init__(self, owner_id: str, run_id: str, frames: Any, client: Any) -> None:
        self.owner_id = owner_id
        self.run_id = run_id
        self.key = frames_key(owner_id, run_id)
        self._frames = frames
        self._client = client
        # A new stream of the Run replaces its buffer: its ids begin with when it began.
        self._base = int(time.time() * 1000)
        self._number = 0
        self._held: Deque[Tuple[int, int]] = deque()
        self._bytes = 0
        self._queue: asyncio.Queue = asyncio.Queue()
        self._queued = 0
        self._released = False
        self.task: Optional[asyncio.Task] = None

    def frame_id(self, number: int) -> str:
        return f"{self._base}-{number}"

    async def open(self) -> None:
        """Replace the Run's buffer with one that holds its start only (Redis errors raise)."""
        pipe = self._client.pipeline(transaction=True)
        pipe.delete(self.key)
        pipe.xadd(self.key, {_START: "1"}, id=self.frame_id(0))
        pipe.pexpire(self.key, TTL_SECONDS * 1000)
        await _write(pipe)

    async def _hold(self, number: int, text: str, size: int) -> None:
        """Write a frame to the buffer, dropping the oldest past its bytes; a failure leaves a
        gap that a follower is told of, never a stop of the Run."""
        held = (
            text if size <= MAX_FRAME_BYTES else note(self.run_id, OMITTED, bytes=size)
        )
        weight = len(held.encode())
        # Only the frames that go are looked at: a full buffer holds many thousands.
        total, gone = self._bytes + weight, 0
        for _number, oldest_weight in self._held:
            if total <= MAX_BYTES:
                break
            total -= oldest_weight
            gone += 1
        pipe = self._client.pipeline(transaction=True)
        pipe.xadd(self.key, {_FRAME: held}, id=self.frame_id(number))
        if gone:
            oldest = self._held[gone][0] if gone < len(self._held) else number
            # Exactly: the default trims only whole nodes of the stream.
            pipe.xtrim(self.key, minid=self.frame_id(oldest), approximate=False)
        pipe.pexpire(self.key, TTL_SECONDS * 1000)
        try:
            await _write(pipe)
        except RedisError:
            LOG.warning("CODING_FRAME_NOT_HELD run=%s frame=%s", self.run_id, number)
            return
        for _ in range(gone):
            self._held.popleft()
        self._held.append((number, weight))
        self._bytes = total

    async def _end(self) -> None:
        pipe = self._client.pipeline(transaction=True)
        pipe.xadd(self.key, {_END_MARK: "1"}, id=self.frame_id(self._number + 1))
        pipe.pexpire(self.key, END_TTL_SECONDS * 1000)
        try:
            with CancelScope(shield=True):
                await _write(pipe)
        except RedisError:
            LOG.warning("CODING_FRAMES_END_NOT_HELD run=%s", self.run_id)

    async def run(self) -> None:
        frames = self._frames
        try:
            try:
                async for text in frames:
                    self._number += 1
                    size = len(text.encode())
                    await self._hold(self._number, text, size)
                    self._pass(self.frame_id(self._number), text, size)
            finally:
                await _close_stream(frames)
        except Exception as exc:
            if not self._released:
                self._queue.put_nowait(exc)
            LOG.warning(
                "CODING_RUN_KEPT_FAILED run=%s outcome=%s",
                self.run_id,
                type(exc).__name__,
            )
        finally:
            await self._end()
            self._queue.put_nowait(_END)

    def _pass(self, frame_id: str, text: str, size: int) -> None:
        """Hand a frame to the request that started the Run. A reader that falls further behind
        than ``READER_BYTES`` is let go with a note: its client follows the buffer.
        """
        if self._released:
            return
        if self._queued and self._queued + size > READER_BYTES:
            self.release()
            self._queue.put_nowait(_BEHIND)
            return
        self._queued += size
        self._queue.put_nowait((frame_id, text, size))

    async def read(self) -> AsyncIterator[str]:
        """The frames for the request that started the Run, each with its id. Closing this
        releases them: the Run goes on, and its frames wait in the buffer."""
        try:
            while True:
                item = await self._queue.get()
                if item is _END:
                    return
                if item is _BEHIND:
                    yield note(self.run_id, BEHIND)
                    return
                if isinstance(item, BaseException):
                    raise item
                frame_id, text, size = item
                self._queued -= size
                yield f"id: {frame_id}\n{text}"
        finally:
            self.release()

    def release(self) -> None:
        """The reader left: drop the frames that wait for it."""
        self._released = True
        self._queued = 0
        while not self._queue.empty():
            self._queue.get_nowait()


def kept_runs_per_owner() -> int:
    value = os.getenv("CODING_KEPT_RUNS_PER_OWNER", "").strip()
    if value.isdecimal() and int(value) > 0:
        return int(value)
    return DEFAULT_KEPT_RUNS_PER_OWNER


def _give_back(owner_id: str) -> None:
    _HELD[owner_id] -= 1
    if not _HELD[owner_id]:
        del _HELD[owner_id]


async def start(owner_id: str, run_id: str, frames: Any) -> KeptRun:
    """Run the Run's stream (``frames``: the SSE text of each frame) in a task of its own, its
    frames written to its buffer. 429 when the owner keeps as many Runs running as they may,
    409 while another worker executes the Run, 503 when the buffer cannot be opened; the stream
    is not started then."""
    from src.api.entities_api.harness import lease

    # Counted before anything is awaited, so that no number of requests at once passes it.
    if _HELD[owner_id] >= kept_runs_per_owner():
        await _close_stream(frames)
        raise HTTPException(status_code=429, detail=TEXT_TOO_MANY)
    _HELD[owner_id] += 1
    try:
        state = await request_activity.run_tracked_sync(_lease_state, run_id)
        if state == lease.HELD:
            raise HTTPException(status_code=409, detail=TEXT_RUNNING)
        kept = KeptRun(owner_id, run_id, frames, redis_client())
        try:
            await kept.open()
        except RedisError:
            raise HTTPException(status_code=503, detail=TEXT_UNAVAILABLE) from None
        kept.task = request_activity.create_account_task(owner_id, kept.run)
    except BaseException:
        _give_back(owner_id)
        await _close_stream(frames)
        raise
    _KEPT.add(kept.task)
    kept.task.add_done_callback(_KEPT.discard)
    kept.task.add_done_callback(lambda _done: _give_back(owner_id))
    return kept


async def stop_all() -> None:
    """A stop of the process cancels the Runs that keep running in it, as its server has
    cancelled the requests whose stream was open (E31). It waits for the last steps of both, or
    they would be cut short: each Run ends its record, and a kept one its buffer."""
    tasks = list(_KEPT)
    for task in tasks:
        task.cancel()
    ended = request_activity.request_activity.requests_ended(STOP_SECONDS)
    await asyncio.gather(
        ended, *([asyncio.wait(tasks, timeout=STOP_SECONDS)] if tasks else [])
    )


async def kept_runs() -> None:
    """Wait until every Run that keeps running in this process has ended (tests)."""
    while _KEPT:
        await asyncio.gather(*tuple(_KEPT), return_exceptions=True)


async def follow(
    owner_id: str, run_id: str, after: Optional[str]
) -> AsyncIterator[str]:
    """The owner's follow of the Run's buffer after the frame ``after`` (or from its start).

    The caller has checked that the Run is the owner's. 422 for an ``after`` that is no frame id,
    404 when the Run has no buffer, 503 when Redis cannot be read; then the frames, each with its
    id, until the stream's end, with a ``coding_stream`` note for frames that are gone and for a
    stream that stopped without its end.
    """
    position = parse_after(after)
    client = redis_client()
    key = frames_key(owner_id, run_id)
    try:
        first = await client.xrange(key, count=1)
    except RedisError:
        raise HTTPException(status_code=503, detail=TEXT_UNAVAILABLE) from None
    if not first:
        raise HTTPException(status_code=404, detail=TEXT_NO_STREAM)
    base = _parse(first[0][0])[0]
    return _follow(client, key, run_id, base, position)


async def _follow(
    client: Any,
    key: str,
    run_id: str,
    base: int,
    position: Optional[Tuple[int, int]],
) -> AsyncIterator[str]:
    if position is not None and position[0] == base:
        cursor, expected = f"{base}-{position[1]}", position[1] + 1
    else:
        # From the start; an id of another stream of the Run means that frames are gone, how
        # many is not known.
        cursor, expected = "0-0", (1 if position is None else None)
    idle, quiet = 0.0, 0
    while True:
        answer = await client.xread(
            {key: cursor}, count=READ_COUNT, block=BLOCK_MILLISECONDS
        )
        entries = answer[0][1] if answer else []
        if not entries:
            idle += BLOCK_MILLISECONDS / 1000
            if idle < IDLE_SECONDS:
                continue
            idle = 0.0
            stop = await _stopped(client, key, run_id, base)
            quiet = quiet + 1 if stop == ENDED else 0
            if stop == ENDED and quiet < 2:
                # The end of an attempt that ended may still be on its way.
                continue
            if stop is not None:
                yield note(run_id, stop)
                return
            continue
        idle, quiet = 0.0, 0
        for entry_id, fields in entries:
            cursor = _text(entry_id)
            stream, number = _parse(cursor)
            values = {_text(k): v for k, v in fields.items()}
            if stream != base:
                # A new stream of the Run replaced this one.
                yield note(run_id, GONE)
                return
            if _END_MARK in values:
                return
            if _FRAME not in values:
                continue
            if expected is None or number > expected:
                yield note(
                    run_id, LOST, frames=None if expected is None else number - expected
                )
            expected = number + 1
            yield f"id: {cursor}\n{_text(values[_FRAME])}"


async def _stopped(client: Any, key: str, run_id: str, base: int) -> Optional[str]:
    """Why a quiet stream will bring nothing more, or None while its attempt is alive."""
    from src.api.entities_api.harness import lease

    first = await client.xrange(key, count=1)
    if not first or _parse(first[0][0])[0] != base:
        return GONE
    state = await request_activity.run_tracked_sync(_lease_state, run_id)
    if state == lease.STALLED:
        return WORKER_LOST
    if state == lease.HELD:
        return None
    return ENDED
