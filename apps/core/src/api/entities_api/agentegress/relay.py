"""``python -m src.api.entities_api.agentegress.relay``: SearxNG's way out (spec 017,
contracts/network-placement.md, section 4).

It runs in SearxNG's network namespace (``network_mode: "service:searxng"``), as an unprivileged
user, and listens on ``127.0.0.1:3128``, which SearxNG's ``outgoing.proxies`` names. For each
connection it opens the agent egress plane's search socket and copies bytes both ways until either
side closes. It reads nothing, decides nothing and holds nothing: the plane checks every tunnel.
It logs only its start and, at most once a minute, that it cannot reach the plane.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from typing import Any, Callable, Mapping

from .settings import DEFAULT_SEARCH_DIR, SEARCH_SOCKET, PlaneConfigError

log = logging.getLogger("agent.egress.relay")

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 3128
READ_SIZE = 64 * 1024
#: Seconds between two lines that say the plane cannot be reached.
UNREACHABLE_LOG_SECONDS = 60.0


def search_socket_from_env(environ: Mapping[str, str]) -> str:
    """The plane's search socket, from ``AGENT_EGRESS_SEARCH_DIR`` (the relay's only setting)."""
    directory = (environ.get("AGENT_EGRESS_SEARCH_DIR") or "").strip()
    directory = directory or DEFAULT_SEARCH_DIR
    if not directory.startswith("/"):
        raise PlaneConfigError("AGENT_EGRESS_SEARCH_DIR must be an absolute path.")
    return os.path.join(directory.rstrip("/") or "/", SEARCH_SOCKET)


class Relay:
    """Byte for byte between SearxNG's proxy connections and the plane's search socket."""

    def __init__(self, path: str, clock: Callable[[], float] = time.monotonic):
        self.path = path
        self.clock = clock
        self.unreachable_logged = float("-inf")
        self.tasks: set[asyncio.Task] = set()

    async def handle(self, reader: Any, writer: Any) -> None:
        task = asyncio.current_task()
        if task is not None:
            self.tasks.add(task)
        try:
            try:
                plane_reader, plane_writer = await asyncio.open_unix_connection(
                    self.path
                )
            except OSError:
                now = self.clock()
                if now - self.unreachable_logged >= UNREACHABLE_LOG_SECONDS:
                    self.unreachable_logged = now
                    log.warning("The relay cannot reach the agent egress plane.")
                return
            try:
                await _copy_both_ways(reader, writer, plane_reader, plane_writer)
            finally:
                plane_writer.close()
        except asyncio.CancelledError:
            pass
        finally:
            if task is not None:
                self.tasks.discard(task)
            writer.close()


async def _copy(source: Any, sink: Any) -> None:
    try:
        while True:
            data = await source.read(READ_SIZE)
            if not data:
                return
            sink.write(data)
            await sink.drain()
    except (ConnectionError, OSError):
        return


async def _copy_both_ways(
    reader: Any, writer: Any, plane_reader: Any, plane_writer: Any
) -> None:
    """Until either side closes; then both close."""
    copies = [
        asyncio.ensure_future(_copy(reader, plane_writer)),
        asyncio.ensure_future(_copy(plane_reader, writer)),
    ]
    try:
        await asyncio.wait(copies, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for copy in copies:
            copy.cancel()
        await asyncio.gather(*copies, return_exceptions=True)


async def _wait_for_stop() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    await stop.wait()


async def serve(path: str) -> None:
    relay = Relay(path)
    server = await asyncio.start_server(relay.handle, LISTEN_HOST, LISTEN_PORT)
    log.info("The relay to the agent egress plane is ready.")
    try:
        await _wait_for_stop()
    finally:
        server.close()
        for task in list(relay.tasks):
            task.cancel()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        path = search_socket_from_env(os.environ)
    except PlaneConfigError as error:
        log.error("The relay does not start: %s", error)
        return 2
    if os.geteuid() == 0:
        log.error("The relay does not start: it runs as an unprivileged user only.")
        return 2
    asyncio.run(serve(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
