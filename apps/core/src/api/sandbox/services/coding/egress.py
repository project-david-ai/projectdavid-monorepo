"""A coding session's network (spec 016 phase 2b): the sandbox service's side of the proxy.

The sandbox service never reaches the network for a session. When Core's admission answers the
allow-list for a session, the service asks the egress proxy (Core's code, in a container of its
own) to open a socket for that session in the volume that only the two of them mount, mounts that
directory alone into the guest at ``/run/egress`` and starts the guest with gVisor's
``--host-uds=open``, so that the guest can connect to that socket and to no other (INV-COD-14).
The guest helper's relay listens on the guest's loopback, where the proxy variables point.

A session without network gets none of it: no socket, no ``--host-uds``, no variable. When the
proxy cannot open the socket, the session opens without network and each ``terminal`` result
says ``[network: not available]``; nothing is ever sent another way.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
from typing import Any, Iterable, Mapping, Optional

from sandbox.services.isolation import EGRESS_GUEST_PATH

log = logging.getLogger("sandbox.coding")

DEFAULT_RUN_DIR = "/run/coding-egress"
CONTROL_SOCKET = "control.sock"
SESSIONS = "sessions"
#: Where the session's socket and the CA's certificate appear in the guest.
GUEST_DIR = EGRESS_GUEST_PATH
GUEST_SOCKET = GUEST_DIR + "/egress.sock"
GUEST_CA = GUEST_DIR + "/ca.pem"
#: The relay's port on the guest's loopback.
RELAY_PORT = 3128
CONTROL_SECONDS = 5
CONTROL_LIMIT = 1024 * 1024
TEXT_NOT_AVAILABLE = "[network: not available]"
MAX_FACT_CHARS = 1024
MAX_REFUSED_HOSTS = 5

#: The variables that point the guest's tools at the relay and at the CA's certificate
#: (contracts/egress-and-abuse.md, section 2). A tool that ignores them gets no connection.
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
NO_PROXY_VARIABLES = ("NO_PROXY", "no_proxy")
CA_VARIABLES = (
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "PIP_CERT",
    "NODE_EXTRA_CA_CERTS",
    "GIT_SSL_CAINFO",
    "CARGO_HTTP_CAINFO",
    "CURL_CA_BUNDLE",
)


class EgressConfigError(ValueError):
    """The run directory's setting is not valid. Its text names the setting."""


def run_dir_from_env(environ: Mapping[str, str]) -> str:
    """``CODING_EGRESS_RUN_DIR``, as the proxy reads it (``egress/settings.py`` in Core)."""
    value = (environ.get("CODING_EGRESS_RUN_DIR") or "").strip() or DEFAULT_RUN_DIR
    if not value.startswith("/"):
        raise EgressConfigError("CODING_EGRESS_RUN_DIR must be an absolute path.")
    return value.rstrip("/") or "/"


def guest_network_environment() -> dict[str, str]:
    proxy = f"http://127.0.0.1:{RELAY_PORT}"
    environment = {name: proxy for name in PROXY_VARIABLES}
    environment.update({name: "localhost,127.0.0.1,::1" for name in NO_PROXY_VARIABLES})
    environment.update({name: GUEST_CA for name in CA_VARIABLES})
    return environment


def relay_config() -> dict[str, Any]:
    return {"port": RELAY_PORT, "socket": GUEST_SOCKET}


def owner_hash(owner_id: str) -> str:
    """The owner as the proxy's log lines show it: never the id itself."""
    return hashlib.sha256(owner_id.encode("utf-8")).hexdigest()


def network_fact(answer: Optional[Mapping[str, Any]]) -> tuple[str, list[str]]:
    """The fact line of a ``terminal`` result and the hosts it names, from the proxy's
    answer for the call (None: the proxy could not answer)."""
    if answer is None:
        return TEXT_NOT_AVAILABLE, []
    fact = answer.get("fact")
    hosts = answer.get("refused_hosts")
    if (
        not isinstance(fact, str)
        or len(fact) > MAX_FACT_CHARS
        or (fact and not (fact.startswith("[network: ") and fact.endswith("]")))
        or not fact.isprintable()
    ):
        return "", []
    shown = [
        host
        for host in (hosts if isinstance(hosts, list) else [])
        if isinstance(host, str) and 0 < len(host) <= 253 and host.isprintable()
    ][:MAX_REFUSED_HOSTS]
    return fact, shown


def totals(answer: Optional[Mapping[str, Any]]) -> dict[str, int]:
    """The session's counts for its closing event, from the proxy's answer to ``close``."""
    names = {
        "requests": "egress_requests",
        "refused": "egress_refused",
        "bytes_in": "egress_bytes_in",
        "bytes_out": "egress_bytes_out",
    }
    result: dict[str, int] = {}
    for key, name in names.items():
        value = (answer or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            result[name] = value
    return result


class EgressClient:
    """The control socket of the egress proxy: one JSON line each way per request."""

    def __init__(self, run_dir: str):
        self.run_dir = run_dir

    @property
    def control(self) -> str:
        return os.path.join(self.run_dir, CONTROL_SOCKET)

    def directory(self, session_id: str) -> str:
        return os.path.join(self.run_dir, SESSIONS, session_id)

    def present(self) -> bool:
        return os.path.exists(self.control)

    async def ask(self, request: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(self.control, limit=CONTROL_LIMIT),
                CONTROL_SECONDS,
            )
            writer.write(
                (json.dumps(dict(request), separators=(",", ":")) + "\n").encode()
            )
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), CONTROL_SECONDS)
            answer = json.loads(line)
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.LimitOverrunError):
            return None
        finally:
            if writer is not None:
                writer.close()
        return answer if isinstance(answer, dict) and answer.get("ok") is True else None

    async def open(self, owner_id: str, hosts: Iterable[str]) -> Optional[str]:
        """A socket for a new session: its id, or None when the proxy cannot open one."""
        session_id = secrets.token_hex(16)
        answer = await self.ask(
            {
                "op": "open",
                "session": session_id,
                "owner": owner_hash(owner_id),
                "hosts": list(hosts),
            }
        )
        if answer is None or not os.path.isdir(self.directory(session_id)):
            return None
        return session_id

    async def take(self, session_id: str) -> Optional[dict[str, Any]]:
        return await self.ask({"op": "take", "session": session_id})

    async def close(self, session_id: str) -> Optional[dict[str, Any]]:
        return await self.ask({"op": "close", "session": session_id})
