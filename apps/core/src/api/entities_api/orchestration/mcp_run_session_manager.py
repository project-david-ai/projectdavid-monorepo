"""Run-affine MCP connection ownership.

Stateful MCP servers such as Playwright require multiple tools/call requests to
share one live MCP protocol session.  Project David therefore keeps one live
remote MCP connection per tenant/run/registration execution scope.

The connection is owned by a dedicated asyncio task.  This is intentional:
async context managers used by the MCP SDK may own AnyIO task groups/cancel
scopes and must be entered and exited by the same task.

A session ends with its Run (``end_run``). A Run that is not over keeps it: its
caller may be running a tool of its own, with the next request to come. If that
request never comes, or the Run's worker was lost, the session ends by itself
once it has had no call for ``IDLE_SECONDS`` (INV-TOL-07). Until it has ended,
its account counts as active, and an active account is not erased.

A connection that breaks, or a session that the server no longer knows, fails the
calls that it has and no more: the Run goes on, and its next call opens a new one.
"""

from __future__ import annotations

import asyncio
import threading
import weakref
from dataclasses import dataclass
from functools import partial
from typing import Any, AsyncContextManager

from src.api.entities_api.services.request_activity import create_tracked_task

from .mcp_remote_client import RemoteMcpClient
from .mcp_tool_executor import McpToolExecutor
from .tool_abi import ToolCallEnvelope, ToolResultEnvelope

#: Seconds without a call after which a session ends although its Run has not.
#: A call that comes later opens a new one.
IDLE_SECONDS = 3600.0
#: Seconds that the end of a session may take, its goodbye to the server included.
GOODBYE_SECONDS = 30.0


@dataclass(frozen=True)
class McpRunSessionKey:
    owner_scope: str
    run_id: str
    server_id: str


@dataclass
class _Invocation:
    executor: McpToolExecutor
    call: ToolCallEnvelope
    progress_callback: Any | None
    future: asyncio.Future[ToolResultEnvelope]


class _McpSessionActor:
    """Own exactly one live RemoteMcpClient context."""

    def __init__(
        self,
        client_context: AsyncContextManager[RemoteMcpClient],
    ) -> None:
        self._client_context = client_context
        self._queue: asyncio.Queue[_Invocation | None] = asyncio.Queue()
        self._serving: _Invocation | None = None
        #: What ended the session, unless its owner did.
        self._fault: Exception | None = None
        self._closing = False
        self._task = create_tracked_task(self._serve)
        self._task.add_done_callback(self._on_done)

    def _on_done(self, _task: asyncio.Task[None]) -> None:
        """Answer the call that was being served and those that wait: with the fault that ended
        the session or, where the session was stopped, by cancelling them."""
        # Cancellation before the first coroutine step skips _serve entirely.
        waiting = [self._serving]
        while not self._queue.empty():
            waiting.append(self._queue.get_nowait())
        for invocation in waiting:
            if invocation is None or invocation.future.done():
                continue
            if self._fault is None:
                invocation.future.cancel()
            else:
                invocation.future.set_exception(self._fault)

    @property
    def task(self) -> asyncio.Task[None]:
        return self._task

    @property
    def ending(self) -> bool:
        """Whether the session takes no more calls."""
        return self._closing or self._task.done()

    def end(self) -> None:
        """Let the session end once the calls that it has are answered. Nobody waits for it."""
        if not self.ending:
            self._leave()
            self._queue.put_nowait(None)

    def _leave(self) -> None:
        self._closing = True
        asyncio.get_running_loop().call_later(GOODBYE_SECONDS, self._task.cancel)

    async def _next(self) -> _Invocation | None:
        """The next call, or None when the session is to end."""
        while True:
            try:
                async with asyncio.timeout(IDLE_SECONDS):
                    return await self._queue.get()
            except TimeoutError:
                # A call that came at the last moment is still served. Nothing
                # comes between this look and the end.
                if self._queue.empty():
                    self._leave()
                    return None

    async def _serve(self) -> None:
        try:
            async with self._client_context as client:
                while True:
                    invocation = await self._next()

                    if invocation is None:
                        return

                    if invocation.future.cancelled():
                        continue

                    self._serving = invocation
                    try:
                        result = await invocation.executor.execute_connected(
                            client,
                            invocation.call,
                            progress_callback=invocation.progress_callback,
                        )
                    except Exception as exc:  # noqa: BLE001
                        # The session is of no more use, and there is nobody to say goodbye to.
                        self._fault = exc
                        self._task.cancel()
                        return
                    # A cancellation is not caught, because it does not say whose it is. The MCP
                    # SDK ends the calls of a connection that broke in the same way, and says
                    # what broke once the connection is left.
                    if not invocation.future.done():
                        invocation.future.set_result(result)

        except Exception as exc:  # noqa: BLE001
            self._fault = exc

    async def execute(
        self,
        *,
        executor: McpToolExecutor,
        call: ToolCallEnvelope,
        progress_callback: Any | None,
    ) -> ToolResultEnvelope:
        if self.ending:
            raise RuntimeError("MCP run session is closing or terminated")

        future: asyncio.Future[ToolResultEnvelope] = (
            asyncio.get_running_loop().create_future()
        )

        # Queue immediately: the actor opens its connection before consuming
        # invocations. Startup failure is delivered through _on_done.
        # No separate readiness future or extra scheduling handoff is needed.
        self._queue.put_nowait(
            _Invocation(
                executor=executor,
                call=call,
                progress_callback=progress_callback,
                future=future,
            )
        )

        return await future

    async def close(self, *, cancel: bool = False) -> None:
        # A second close waits for the same shutdown, without injecting
        # another cancellation into an in-progress context teardown.
        if not self.ending:
            if cancel:
                self._closing = True
                self._task.cancel()
            else:
                self.end()
        try:
            await asyncio.shield(self._task)
        except asyncio.CancelledError:
            if not self._task.cancelled():
                raise


class McpRunSessionManager:
    """Own live MCP connections at tenant/run/registration scope."""

    def __init__(self) -> None:
        self._actors: dict[McpRunSessionKey, _McpSessionActor] = {}
        self._registry_lock = asyncio.Lock()

    async def _actor_for(
        self,
        *,
        key: McpRunSessionKey,
        executor: McpToolExecutor,
    ) -> _McpSessionActor:
        async with self._registry_lock:
            actor = self._actors.get(key)

            if actor is not None and not actor.ending:
                return actor

            actor = _McpSessionActor(executor.client_context())
            self._actors[key] = actor
            actor.task.add_done_callback(partial(self._forget, key, actor))
            return actor

    def _forget(
        self,
        key: McpRunSessionKey,
        actor: _McpSessionActor,
        _task: asyncio.Task[None],
    ) -> None:
        """Drop a session that has ended, unless another took its place."""
        if self._actors.get(key) is actor:
            self._actors.pop(key)

    def has_run(self, run_id: str) -> bool:
        return any(key.run_id == run_id for key in self._actors)

    def end_run(self, run_id: str) -> None:
        """Let the sessions of a Run that is over end. Nobody waits for them: a
        server that is slow to answer the goodbye holds up no Run."""
        for key, actor in list(self._actors.items()):
            if key.run_id == run_id:
                actor.end()

    async def execute(
        self,
        *,
        owner_scope: str,
        executor: McpToolExecutor,
        call: ToolCallEnvelope,
        progress_callback: Any | None = None,
    ) -> ToolResultEnvelope:
        key = McpRunSessionKey(
            owner_scope=owner_scope,
            run_id=call.run_id,
            server_id=executor.server_id,
        )

        actor = await self._actor_for(
            key=key,
            executor=executor,
        )

        try:
            return await actor.execute(
                executor=executor,
                call=call,
                progress_callback=progress_callback,
            )
        except Exception as exc:  # noqa: BLE001
            # Only a session that has ended lets a call fail: none is orphaned.
            return executor.failure_result(exc)

    async def _close_selected(
        self,
        selected: list[tuple[McpRunSessionKey, _McpSessionActor]],
        *,
        cancel: bool,
    ) -> None:
        for key, actor in selected:
            try:
                await actor.close(cancel=cancel)
            finally:
                # Preserve live actors so another close can retry. Never remove
                # a replacement actor created after this one terminated.
                async with self._registry_lock:
                    if actor.task.done() and self._actors.get(key) is actor:
                        self._actors.pop(key, None)

    async def close_run(
        self,
        run_id: str,
        *,
        cancel: bool = False,
    ) -> None:
        async with self._registry_lock:
            selected = [
                (key, actor)
                for key, actor in self._actors.items()
                if key.run_id == run_id
            ]
        await self._close_selected(selected, cancel=cancel)

    async def close_all(
        self,
        *,
        cancel: bool = False,
    ) -> None:
        async with self._registry_lock:
            selected = list(self._actors.items())
        await self._close_selected(selected, cancel=cancel)


_RUNTIME_MANAGERS_LOCK = threading.RLock()

# One manager per live asyncio event loop.
#
# This is deliberately NOT one manager per provider/orchestrator instance:
# inference continuation may construct a new handler for the same Project
# David Run. The session itself remains isolated by owner/run/registration
# inside McpRunSessionManager.
_RUNTIME_MANAGERS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    McpRunSessionManager,
] = weakref.WeakKeyDictionary()


def get_mcp_run_session_manager() -> McpRunSessionManager:
    """Return the MCP runtime manager owned by the current application loop."""

    loop = asyncio.get_running_loop()

    with _RUNTIME_MANAGERS_LOCK:
        manager = _RUNTIME_MANAGERS.get(loop)

        if manager is None:
            manager = McpRunSessionManager()
            _RUNTIME_MANAGERS[loop] = manager

        return manager


__all__ = [
    "McpRunSessionKey",
    "McpRunSessionManager",
    "get_mcp_run_session_manager",
]
