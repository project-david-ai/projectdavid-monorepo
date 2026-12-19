"""``python -m src.api.entities_api.gitproxy``: the git proxy of coding sessions (spec 016 2c).

It starts as root in a container of its own, puts the egress proxy's network rules in place in its
own namespace (``egress/wall.py``: no private, link-local or metadata address), gives its two
volumes to the unprivileged user, gives up every privilege and only then listens, on Unix sockets
only. With git off (``CODING_GIT_ENABLED``) it serves nothing and waits. A setting or a rule that
is not right stops it with a fixed message, and then no session can push (it fails closed).
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from src.api.entities_api.egress.wall import (
    UNPRIVILEGED,
    WallError,
    drop_privileges,
    install,
    verify,
)

from .proxy import GitProxy
from .settings import GitConfigError, GitProxySettings, proxy_settings_from_env

log = logging.getLogger("coding.git")


async def _wait_for_stop() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    await stop.wait()


async def serve(settings: GitProxySettings) -> None:
    proxy = GitProxy(
        control_dir=settings.control_dir,
        run_dir=settings.run_dir,
        bounds=settings.bounds,
    )
    await proxy.start()
    log.info("The git proxy of coding sessions is ready.")
    try:
        await _wait_for_stop()
    finally:
        await proxy.stop()


def prepare_dir(path: str, user: int, group: int) -> None:
    """A volume belongs to the proxy's user, who sets its mode once it is that user."""
    os.makedirs(path, mode=0o755, exist_ok=True)
    info = os.stat(path)
    if (info.st_uid, info.st_gid) != (user, group):
        os.chown(path, user, group)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        settings = proxy_settings_from_env(os.environ)
    except GitConfigError as error:
        log.error("The git proxy does not start: %s", error)
        return 2
    if not settings.enabled:
        log.info(
            "Git for coding sessions is off (CODING_GIT_ENABLED); the git proxy serves no "
            "session."
        )
        asyncio.run(_wait_for_stop())
        return 0
    if os.geteuid() != 0:
        log.error(
            "The git proxy does not start: it must start as root to put its network rules "
            "in place, and then gives root up."
        )
        return 2
    try:
        install()
        verify()
        prepare_dir(settings.control_dir, *UNPRIVILEGED)
        prepare_dir(settings.run_dir, *UNPRIVILEGED)
        drop_privileges(*UNPRIVILEGED)
    except (WallError, OSError) as error:
        log.error("The git proxy does not start: %s", error)
        return 2
    asyncio.run(serve(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
