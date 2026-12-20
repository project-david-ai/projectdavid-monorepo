"""``python -m src.api.entities_api.egress``: the egress proxy of coding sessions (spec 016).

It starts as root in a container of its own, creates the deployment's CA in its own volume on
its first start (it never replaces one), reads the CA's key and the operator's own CA
certificates for its private origins, puts its network rules in place (``wall.py``, with an
exception for exactly the private origins' networks), gives up every privilege and only then
listens, on Unix sockets only. With
network off (``CODING_EGRESS_ENABLED``) it serves nothing and waits, so a stack that never turns
network on keeps a quiet container. A setting, the CA or a rule that is not right stops it with
a fixed message, and then no session has network (it fails closed).
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import ssl
import sys

from src.api.entities_api.outbound.destinations import upstream_context
from src.api.entities_api.outbound.wall import (
    UNPRIVILEGED,
    WallError,
    drop_privileges,
    install,
    verify,
)

from .ca import CAError, EgressCA, ensure_ca
from .cache import EgressCache
from .policy import EgressConfigError
from .proxy import EgressProxy
from .settings import ProxySettings, proxy_settings_from_env

log = logging.getLogger("coding.egress")

#: The largest file of the operator's own CA certificates that the proxy reads.
MAX_PRIVATE_CA_BYTES = 1024 * 1024


async def _wait_for_stop() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    await stop.wait()


def read_private_ca(path: str) -> bytes:
    """The operator's own CA certificates for its private origins (PEM), read while the proxy
    is still root; nothing when no file is given. Raises ``CAError`` for a file that holds no
    CA certificate that TLS can use."""
    if not path:
        return b""
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_PRIVATE_CA_BYTES + 1)
    except OSError:
        raise CAError("CODING_EGRESS_PRIVATE_CA_FILE cannot be read.") from None
    try:
        if (
            len(data) > MAX_PRIVATE_CA_BYTES
            or b"-----BEGIN CERTIFICATE-----" not in data
        ):
            raise ValueError
        ssl.create_default_context(cadata=data.decode("ascii"))
    except (ValueError, ssl.SSLError):
        raise CAError(
            "CODING_EGRESS_PRIVATE_CA_FILE is not a PEM file of CA certificates."
        ) from None
    return data


async def serve(settings: ProxySettings, ca: EgressCA, private_ca: bytes = b"") -> None:
    proxy = EgressProxy(
        run_dir=settings.run_dir,
        control_dir=settings.control_dir,
        bounds=settings.bounds,
        ca=ca,
        private=settings.private,
        private_upstream=upstream_context(private_ca) if private_ca else None,
        cache=EgressCache(settings.cache_bytes) if settings.cache_bytes else None,
    )
    await proxy.start()
    log.info("The egress proxy of coding sessions is ready.")
    if settings.cache_bytes:
        log.info(
            "The egress proxy keeps up to %d MB of anonymous downloads in memory, for the "
            "same owner's sessions only.",
            settings.cache_bytes // (1024 * 1024),
        )
    try:
        await _wait_for_stop()
    finally:
        await proxy.stop()


def prepare_run_dir(path: str, user: int, group: int) -> None:
    """A volume of the proxy's sockets (the sessions' and the sandbox's, or Core's) belongs to
    the proxy's user, who sets its mode once it is that user (``EgressProxy.start``): root here
    needs only CHOWN, not FOWNER."""
    os.makedirs(path, mode=0o755, exist_ok=True)
    info = os.stat(path)
    if (info.st_uid, info.st_gid) != (user, group):
        os.chown(path, user, group)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        settings = proxy_settings_from_env(os.environ)
    except EgressConfigError as error:
        log.error("The egress proxy does not start: %s", error)
        return 2
    if not settings.enabled:
        log.info(
            "Network for coding sessions is off (CODING_EGRESS_ENABLED); the egress proxy "
            "serves no session."
        )
        asyncio.run(_wait_for_stop())
        return 0
    if os.geteuid() != 0:
        log.error(
            "The egress proxy does not start: it must start as root to put its network "
            "rules in place, and then gives root up."
        )
        return 2
    try:
        if settings.creates_ca and ensure_ca(
            settings.ca_cert_file, settings.ca_key_file
        ):
            log.info(
                "The egress proxy created the deployment's egress CA. Only the guests of "
                "coding sessions trust it; its key stays in this container's volume."
            )
        ca = EgressCA.from_files(settings.ca_cert_file, settings.ca_key_file)
        private_ca = read_private_ca(settings.private_ca_file)
    except (CAError, OSError) as error:
        log.error("The egress proxy does not start: %s", error)
        return 2
    exceptions = settings.private.networks()
    try:
        install(exceptions=exceptions)
        verify(exceptions=exceptions)
        prepare_run_dir(settings.run_dir, *UNPRIVILEGED)
        prepare_run_dir(settings.control_dir, *UNPRIVILEGED)
        drop_privileges(*UNPRIVILEGED)
    except (WallError, OSError) as error:
        log.error("The egress proxy does not start: %s", error)
        return 2
    if exceptions:
        log.info(
            "The egress proxy reaches %d private network(s) of the operator's private origins.",
            len(exceptions),
        )
    asyncio.run(serve(settings, ca, private_ca))
    return 0


if __name__ == "__main__":
    sys.exit(main())
