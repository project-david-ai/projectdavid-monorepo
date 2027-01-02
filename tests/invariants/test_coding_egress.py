"""Coding agent context, phase 2b (specs/016-coding-agent): network for coding sessions,
INV-COD-14 to INV-COD-17 and INV-COD-60.

Four kinds of proof, each over production code:

* The egress proxy (``src.api.entities_api.egress``) runs in this process, on a scratch run
  directory. A client in the test speaks to a session's socket as the guest's relay does
  (``CONNECT``, TLS that trusts the session's ``ca.pem``, HTTP/1.1), and an HTTPS server on
  loopback stands in for the internet, with a certificate from a test root that the proxy's
  upstream context trusts. A scripted resolver stands in for DNS and principle VI's policy and
  counts every name it is asked, so a test sees which names were never resolved; one test runs
  principle VI's own function over a scripted DNS answer. Every check of
  contracts/egress-and-abuse.md, section 3, and every bound of its section 4 is a row of a table
  here, refused or forwarded, with what reached the upstream and what reached the log.
* Core's side: the declaration of an Assistant and the session's policy at admission, under the
  operator's switch, owner gates and lists (INV-COD-14).
* The sandbox service: ``CodingService`` with a recording runtime, and the gVisor spec and command
  that a session gets, with network and without (INV-COD-14).
* Deployment files: the egress service of every compose file that the platform ships, its
  network and its volumes, and the image it runs from (INV-COD-14, INV-COD-15).

A real ``git`` clones and fetches through the proxy from ``git http-backend`` (INV-COD-16), as
``test_coding_git.py`` does for the git proxy; those tests need git and are skipped without it.
The hosts that hand on what they are asked (INV-COD-60) have stand-ins that do so: a registry that
publishes a record of each download, and Go's two services, which ask a module's own host for what
they do not hold. A real ``go`` gets a module through the proxy where the machine has one.

The operator's private origins (tasks T058) are proven the same ways: the setting's table, the
marks that Core puts on a session's list and hands to the proxy, the proxy's resolution of a host
that Core marked and its own setting lists (principle VI's function for an operator's networks,
over scripted DNS answers), the operator's CA, which vouches for those hosts only, and the
exceptions that the rules make for exactly their networks.

The proxy's network rules (``wall.py``) need a network namespace and ``CAP_NET_ADMIN``; their
table is proven here against principle VI's own address check, and the rules themselves on a
real engine by the image job of the workflow ``sandbox-isolation``
(``apps/core/tests/sandbox_isolation/coding_network.py``), which also runs pip and git through
the proxy against the real internet. Their netlink messages and their check are proven here
offline, and the rules with the operator's private networks on a real kernel, in a network
namespace, by ``apps/core/tests/sandbox_isolation/test_egress_rules.py`` (the probes job of the
same workflow).
"""

from __future__ import annotations

import ast
import asyncio
import base64
import datetime
import gzip
import hashlib
import http.client
import http.server
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from catalogue import REPO_ROOT
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.x509.oid import NameOID
from invariant_support import COMPOSE_SOURCES, every_compose_document
from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.egress import proxy as proxy_module
from src.api.entities_api.egress import rules
from src.api.entities_api.egress.ca import CAError, EgressCA, create_ca, ensure_ca
from src.api.entities_api.egress.cache import EgressCache
from src.api.entities_api.egress.proxy import EgressProxy
from src.api.entities_api.outbound import destinations
from src.api.entities_api.outbound import hosts as egress_hosts
from src.api.entities_api.outbound import wall
from src.api.entities_api.outbound.destinations import Unresolved, public_destination
from src.api.entities_api.outbound.private import (
    MAX_NETWORKS,
    PRIVATE_RANGES,
    PrivateOriginsError,
    parse_private_origins,
)
from src.api.entities_api.egress.settings import (
    DEFAULT_CA_CERT_FILE,
    DEFAULT_CA_KEY_FILE,
    EgressBounds,
    proxy_settings_from_env,
)
from src.api.entities_api.services import coding_tool
from src.api.entities_api.services import outbound_network_policy as principle_vi

OWNER = "owner_egress_a"
OWNER_HASH = hashlib.sha256(OWNER.encode()).hexdigest()
LISTED = ("pypi.org", "files.pythonhosted.org", "github.com", "private.example")
#: Go's mirror and its checksum database, which an owner adds by name (INV-COD-60), and a host
#: that no list holds.
MIRROR, CHECKSUMS = GO_HOSTS = ("proxy.golang.org", "sum.golang.org")
ELSEWHERE = "elsewhere.example"
#: Hosts of the operator's private origins (T058), and a name of the same kind that only an
#: owner adds.
PRIVATE_NAMES = (
    "pypi.internal.example",
    "git.internal.example",
    "docs.internal.example",
)
#: The operator's setting: two origins, one with an IPv4 and an IPv6 network.
PRIVATE_SETTING = json.dumps(
    {
        "https://pypi.internal.example": ["10.20.0.0/24", "fd12:3456::/64"],
        "https://git.internal.example": ["172.20.5.16/28"],
    }
)
#: Strings that a request carries in its path, query, headers and body; no log line holds one.
PATH_CANARY = "canary-egress-path-3d1f"
QUERY_CANARY = "canary-egress-query-8a2e"
HEADER_CANARY = "canary-egress-header-61b0"
BODY_CANARY = "canary-egress-body-c47d"
CANARIES = (PATH_CANARY, QUERY_CANARY, HEADER_CANARY, BODY_CANARY)

TEXT = {code: text for code, (_status, text) in rules.ANSWERS.items()}

#: A repository of a listed host, and what git and a git host say to each other about it.
GIT = "/octocat/Hello-World.git"
FETCH = "/git-upload-pack"
DISCOVERY = "/info/refs?service=git-upload-pack"
ADVERTISEMENT = "application/x-git-upload-pack-advertisement"
NEGOTIATION = "application/x-git-upload-pack-request"

GIT_PROGRAM = shutil.which("git")
HTTP_BACKEND = None
if GIT_PROGRAM:
    _exec = subprocess.run(  # nosec B603 - git's own exec path
        [GIT_PROGRAM, "--exec-path"], capture_output=True, text=True, check=False
    ).stdout.strip()
    _backend = Path(_exec) / "git-http-backend"
    HTTP_BACKEND = str(_backend) if _backend.exists() else None
needs_git = pytest.mark.skipif(
    HTTP_BACKEND is None, reason="real git and git http-backend are needed"
)


# --- certificates: a test public root for the upstream, the deployment's egress CA ----------------


def _issue(root: tuple[bytes, bytes], names: list[str]) -> tuple[bytes, bytes]:
    certificate = x509.load_pem_x509_certificate(root[0])
    key = serialization.load_pem_private_key(root[1], None)
    leaf = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    issued = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
        .issuer_name(certificate.subject)
        .public_key(leaf.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(
                certificate.public_key()
            ),
            False,
        )
        .sign(key, hashes.SHA256())
    )
    return (
        issued.public_bytes(serialization.Encoding.PEM),
        leaf.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    directory = tmp_path_factory.mktemp("egress-pki")
    public_root = create_ca("Invariant suite public root")
    certificate, key = _issue(public_root, list(LISTED + PRIVATE_NAMES + GO_HOSTS))
    (directory / "upstream.pem").write_bytes(certificate + key)
    (directory / "public-root.pem").write_bytes(public_root[0])
    return SimpleNamespaceLike(
        directory=directory,
        egress=create_ca(),
        upstream_chain=directory / "upstream.pem",
        public_root=directory / "public-root.pem",
    )


class SimpleNamespaceLike:
    def __init__(self, **values):
        self.__dict__.update(values)


# --- the upstream: an HTTPS server on loopback that records what reaches it ----------------------


@dataclass
class Seen:
    method: str
    path: str
    headers: dict
    body: bytes


class Upstream:
    def __init__(self, chain: Path):
        self.seen: list[Seen] = []
        #: What a host answers when git asks what a repository has, by the repository's path: a
        #: status and a content type; for every other path, git's own answer. The question may be
        #: written in other ways than git's: a host reads them all.
        self.offers: dict[str, tuple[int, str]] = {}
        #: Where ``git http-backend`` finds the repositories, for the tests with a real git.
        self.repositories: Path | None = None
        #: What Go's two services hold, ``<module>@<version>`` -> the module's file of each kind,
        #: and what they asked of other hosts for whoever wanted a module that they do not hold.
        self.modules: dict[str, dict[str, bytes]] = {}
        self.asked_elsewhere: list[str] = []
        #: The files of a checksum database that is signed (``signed_sums``), by their address.
        self.sums: dict[str, bytes] = {}
        #: The lifetime that every answer names, for a proxy with a cache.
        self.lifetime = ""
        upstream = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return None

            def _record(self, body: bytes = b"") -> None:
                headers = {name.lower(): value for name, value in self.headers.items()}
                upstream.seen.append(Seen(self.command, self.path, headers, body))

            def _send(self, status: int, body: bytes, extra=()) -> None:
                self.send_response(status)
                if upstream.lifetime:
                    self.send_header("Cache-Control", upstream.lifetime)
                for name, value in extra:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _git(self, body: bytes) -> None:
                """git's own CGI program, for the repositories of a test with a real git."""
                path, _, query = self.path.partition("?")
                environ = {
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "GIT_PROJECT_ROOT": str(upstream.repositories),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "HOME": str(upstream.repositories),
                    "REMOTE_ADDR": "127.0.0.1",
                    "REQUEST_METHOD": self.command,
                    "PATH_INFO": urllib.parse.unquote(path),
                    "QUERY_STRING": query,
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "CONTENT_LENGTH": str(len(body)),
                    "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
                    "GIT_PROTOCOL": self.headers.get("Git-Protocol", ""),
                }
                done = subprocess.run(  # nosec B603 - git's own CGI program
                    [HTTP_BACKEND],
                    input=body,
                    env=environ,
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
                head, _, payload = done.stdout.partition(b"\r\n\r\n")
                status, extra = 200, []
                for line in head.decode("latin-1").splitlines():
                    name, _, value = line.partition(":")
                    if name.lower() == "status":
                        status = int(value.split()[0])
                    else:
                        extra.append((name, value.strip()))
                self._send(status, payload, extra)

            def _go(self) -> None:
                """Go's module mirror and checksum database, as they answer in July 2026: what they
                hold, else what the module's own host says when they ask it, unless they were told
                to look only at what they hold. A server reads a path without its dot segments.
                """
                path = os.path.normpath(
                    urllib.parse.unquote(self.path.partition("?")[0])
                )
                if self.headers.get("Host") == CHECKSUMS:
                    if path in upstream.sums:
                        return self._send(200, upstream.sums[path])
                    if not path.startswith("/lookup/"):
                        return self._send(200, b"tree")
                    module, kind, only_held = path[len("/lookup/") :], "sums", False
                else:
                    only_held = path.startswith("/cached-only/")
                    path = path[len("/cached-only") :] if only_held else path
                    module, _, asked = path[1:].partition("/@")
                    version, _, kind = asked.partition("/")[2].rpartition(".")
                    module, kind = (
                        (f"{module}@{version}", kind) if version else (module, "list")
                    )
                held = upstream.modules.get(module)
                if held is None and not only_held:
                    upstream.asked_elsewhere.append(module)
                if held is None:
                    return self._send(404, b"not found")
                self._send(200, held.get(kind, b"held"))

            def do_GET(self):  # noqa: N802 - the server's own name
                self._record()
                if self.headers.get("Host") in GO_HOSTS:
                    return self._go()
                if upstream.repositories is not None:
                    return self._git(b"")
                if "service=git-upload-pack" in self.path:
                    status, content_type = upstream.offers.get(
                        self.path.partition("/info/refs")[0], (200, ADVERTISEMENT)
                    )
                    return self._send(status, b"0000", [("Content-Type", content_type)])
                if self.path.startswith("/big/"):
                    size = int(self.path.split("/")[2])
                    self.send_response(200)
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    chunk = b"x" * 65536
                    while size > 0:
                        self.wfile.write(chunk[:size])
                        size -= len(chunk)
                    return
                if self.path.startswith("/slow/"):
                    time.sleep(float(self.path.split("/")[2]))
                    return self._send(200, b"slow")
                if self.path.startswith("/ranges/"):
                    return self._send(200, b"whole", [("Accept-Ranges", "bytes")])
                if self.path == "/redirect":
                    return self._send(
                        302, b"", [("Location", "https://elsewhere.example/")]
                    )
                self._send(
                    200,
                    b"downloaded",
                    [("Set-Cookie", "tracking=" + HEADER_CANARY), ("X-Kept", "yes")],
                )

            do_HEAD = do_GET

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                self._record(body)
                if upstream.repositories is not None:
                    return self._git(body)
                self._send(200, b"negotiated")

            def do_PUT(self):  # noqa: N802
                self._record()
                self._send(200, b"stored")

            do_DELETE = do_PATCH = do_OPTIONS = do_PUT

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(chain))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def upstream(pki):
    server = Upstream(pki.upstream_chain)
    try:
        yield server
    finally:
        server.close()


@pytest.fixture(scope="module")
def operator_pki(pki):
    """The operator's own CA (T058), whose certificate names a private origin and a public host
    alike."""
    root = create_ca("Invariant suite operator CA")
    certificate, key = _issue(root, ["pypi.internal.example", "pypi.org"])
    chain = pki.directory / "operator-upstream.pem"
    chain.write_bytes(certificate + key)
    return SimpleNamespaceLike(root=root[0], chain=chain)


@pytest.fixture
def operator_upstream(operator_pki):
    server = Upstream(operator_pki.chain)
    try:
        yield server
    finally:
        server.close()


# --- DNS and principle VI, scripted and counted ------------------------------------------------------


class Resolver:
    """Answers loopback for every name, except the ones it is told to refuse or to fail a number
    of lookups for; counts every ask."""

    def __init__(self):
        self.asked: list[str] = []
        self.refuse = {"private.example"}
        self.fail: dict[str, int] = {}
        self.answers: dict[str, list[str]] = {}

    async def __call__(self, host: str) -> str:
        self.asked.append(host)
        if host in self.refuse:
            raise principle_vi.OutboundPolicyError("Destination is not permitted")
        if self.fail.get(host):
            self.fail[host] -= 1
            raise Unresolved(host)
        answers = self.answers.get(host)
        return answers.pop(0) if answers else "127.0.0.1"


class PrivateResolver:
    """Stands in for DNS and principle VI's check of an operator's private origin (T058):
    answers loopback, where the test's upstream listens, and notes each name with the networks
    that it was given."""

    def __init__(self):
        self.asked: list[tuple[str, tuple[str, ...]]] = []

    async def __call__(self, host: str, networks) -> str:
        self.asked.append((host, tuple(str(network) for network in networks)))
        return "127.0.0.1"


# --- the proxy in its own loop, and a guest that speaks to a session's socket ----------------------


def attempt_key() -> str:
    """A key of Core's for an attempt's socket: a digest of the Run, then of the attempt."""
    return secrets.token_hex(16) + ":" + secrets.token_hex(16)


class Proxy:
    def __init__(
        self, pki, upstream: Upstream, bounds: EgressBounds, resolve, **options
    ):
        self.run_dir = Path(tempfile.mkdtemp(prefix="egress-run-"))
        self.control_dir = Path(tempfile.mkdtemp(prefix="egress-control-"))
        self.loop = asyncio.new_event_loop()
        context = ssl.create_default_context(cafile=str(pki.public_root))
        self.proxy = EgressProxy(
            run_dir=str(self.run_dir),
            control_dir=str(self.control_dir),
            bounds=bounds,
            ca=EgressCA(*pki.egress),
            resolve=resolve,
            upstream=context,
            upstream_port=upstream.port,
            **options,
        )
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.run(self.proxy.start())

    def run(self, coroutine, timeout: float = 30):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def command(self, request: dict) -> dict:
        """A request of the sandbox service, on its control socket."""
        return self.run(self.proxy.command(request))

    def core(self, request: dict) -> dict:
        """A request of Core, on its own control socket."""
        return self.run(self.proxy.core_command(request))

    def open(self, hosts=LISTED, owner=OWNER_HASH, key=None, private=None) -> str:
        """A session's socket, as Core opens it for an attempt (with the hosts that Core
        marked as the operator's private origins, if any)."""
        request = {
            "op": "open",
            "key": key or attempt_key(),
            "owner": owner,
            "hosts": list(hosts),
        }
        if private is not None:
            request["private"] = list(private)
        answer = self.core(request)
        assert answer.get("ok") is True and answer.get("session"), answer
        return answer["session"]

    def directory(self, session: str) -> Path:
        return self.run_dir / "sessions" / session

    def stop(self) -> None:
        try:
            self.run(self.proxy.stop())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            shutil.rmtree(self.run_dir, ignore_errors=True)
            shutil.rmtree(self.control_dir, ignore_errors=True)


@pytest.fixture
def resolver():
    return Resolver()


@pytest.fixture
def start_proxy(pki, upstream, resolver):
    started: list[Proxy] = []

    def start(
        bounds: EgressBounds = EgressBounds(), resolve=None, server=None, **options
    ) -> Proxy:
        proxy = Proxy(pki, server or upstream, bounds, resolve or resolver, **options)
        started.append(proxy)
        return proxy

    yield start
    for proxy in started:
        proxy.stop()


@pytest.fixture
def proxy(start_proxy) -> Proxy:
    return start_proxy()


@dataclass
class Answer:
    status: int
    headers: dict
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace").strip()


def _read_head(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(1)
        if not chunk:
            break
        data += chunk
    return data


def _plain_answer(sock: socket.socket) -> Answer:
    head = _read_head(sock)
    status = int(head.split(b" ", 2)[1]) if head else 0
    headers = {}
    for line in head.split(b"\r\n")[1:]:
        if b":" in line:
            name, value = line.split(b":", 1)
            headers[name.decode().lower()] = value.decode().strip()
    body = b""
    length = int(headers.get("content-length", "0") or 0)
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            break
        body += chunk
    return Answer(status, headers, body)


class Tunnel:
    """The guest's side of one tunnel: CONNECT, then TLS that trusts only the session's CA."""

    def __init__(
        self, proxy: Proxy, session: str, target: str, *, line: bytes | None = None
    ):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(20)
        self.sock.connect(str(proxy.directory(session) / "egress.sock"))
        self.host = target.rsplit(":", 1)[0]
        self.sock.sendall(
            line or f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()
        )
        self.connect = _plain_answer(self.sock)
        self.tls = None
        if self.connect.status == 200:
            context = ssl.create_default_context(
                cafile=str(proxy.directory(session) / "ca.pem")
            )
            self.tls = context.wrap_socket(self.sock, server_hostname=self.host)

    def request(
        self,
        method: str = "GET",
        path: str = "/simple/",
        headers: list[tuple[str, str]] | None = None,
        body: bytes = b"",
    ) -> Answer:
        assert self.tls is not None, self.connect
        lines = [f"{method} {path} HTTP/1.1"]
        given = headers if headers is not None else [("Host", self.host)]
        lines += [f"{name}: {value}" for name, value in given]
        if body:
            lines.append(f"Content-Length: {len(body)}")
        self.tls.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        response = http.client.HTTPResponse(self.tls, method=method)
        try:
            response.begin()
            data = response.read()
        except (http.client.HTTPException, OSError, ssl.SSLError):
            return Answer(0, {}, b"")
        return Answer(
            response.status, {k.lower(): v for k, v in response.getheaders()}, data
        )

    def close(self) -> None:
        (self.tls or self.sock).close()


def fetch(proxy: Proxy, session: str, host: str = "pypi.org", **request) -> Answer:
    tunnel = Tunnel(proxy, session, f"{host}:443")
    try:
        if tunnel.tls is None:
            return tunnel.connect
        return tunnel.request(**request)
    finally:
        tunnel.close()


def pkt(text: str) -> bytes:
    """One line of git's framing: four hexadecimal digits that count the whole line."""
    return b"%04x%s" % (len(text) + 4, text.encode())


#: What git sends to fetch, in protocol version 0 and in version 2.
ASKED = pkt("want " + "1" * 40 + " multi_ack_detailed agent=git/2.43.0\n") + b"0000"
ASKED += pkt("have " + "2" * 40 + "\n") + pkt("done\n")
COMMAND = pkt("command=ls-refs\n") + pkt("agent=git/2.43.0") + b"0001"
COMMAND += pkt("peel\n") + pkt("ref-prefix refs/heads/\n") + b"0000"


#: A host of the list with repositories: a registry that publishes records is sent no query.
GIT_HOST = "github.com"


def discover(
    proxy: Proxy, session: str, host: str = GIT_HOST, repository: str = GIT
) -> Answer:
    """git's first request of every fetch: what the repository has."""
    return fetch(proxy, session, host, path=repository + DISCOVERY)


def negotiate(
    proxy: Proxy,
    session: str,
    host: str = GIT_HOST,
    *,
    path: str = GIT + FETCH,
    headers: tuple = (("Content-Type", NEGOTIATION),),
    body: bytes = ASKED,
) -> Answer:
    """git's second request of a fetch: what the client wants and has."""
    given = [("Host", host), *headers]
    return fetch(
        proxy, session, host, method="POST", path=path, headers=given, body=body
    )


def request_lines(caplog, *, at_least: int = 0, wait: float = 10.0) -> list[dict]:
    """The proxy's request lines in the captured log. The proxy writes a request's line after
    its answer, so a test that reads the log right after an answer waits for ``at_least``
    lines (a busy machine can run the test's thread first)."""
    deadline = time.monotonic() + wait
    while True:
        lines = []
        for record in list(caplog.records):
            if record.name != "coding.egress":
                continue
            try:
                line = json.loads(record.getMessage())
            except ValueError:
                continue
            if line.get("event") == "coding_egress_request":
                lines.append(line)
        if len(lines) >= at_least or time.monotonic() >= deadline:
            return lines
        time.sleep(0.01)


# =================================================================================================
# INV-COD-15  The list before the name, principle VI on every address, HTTPS on 443 only
# =================================================================================================


@pytest.mark.invariant("INV-COD-15")
@pytest.mark.parametrize(
    "target",
    [
        "example.org:443",  # not on the list
        "pypi.org.evil.example:443",
        "evil-pypi.org:443",
        "1.1.1.1:443",  # an IP literal, even a public one
        "[2606:4700:4700::1111]:443",
        "169.254.169.254:443",  # the metadata address
        "localhost:443",
        "api:9000",  # a name of the stack
        "pypi.org:80",  # another port of a listed name
        "pypi.org:8443",
        "pypi.org",  # no port
        "pypi.org.:443",  # not an exact name
        "user@pypi.org:443",
    ],
)
def test_a_host_off_the_list_is_refused_before_its_name_is_resolved(
    proxy, resolver, upstream, target, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    session = proxy.open()
    answer = Tunnel(proxy, session, target).connect
    assert (answer.status, answer.text) == (403, TEXT[rules.NOT_LISTED])
    assert resolver.asked == [] and upstream.seen == []
    [line] = request_lines(caplog, at_least=1)
    assert (line["status"], line["outcome"]) == (403, rules.NOT_LISTED)


@pytest.mark.invariant("INV-COD-15")
def test_plain_http_is_never_forwarded(proxy, resolver, upstream):
    session = proxy.open()
    for line in (
        b"GET http://pypi.org/simple/ HTTP/1.1\r\nHost: pypi.org\r\n\r\n",
        b"GET http://169.254.169.254/latest/meta-data/ HTTP/1.1\r\nHost: 169.254.169.254\r\n\r\n",
        b"GET /simple/ HTTP/1.1\r\nHost: pypi.org\r\n\r\n",
    ):
        answer = Tunnel(proxy, session, "pypi.org:443", line=line).connect
        assert (answer.status, answer.text) == (403, TEXT[rules.NOT_LISTED])
    assert resolver.asked == [] and upstream.seen == []
    # The fact line names the host of an absolute URL, never its path.
    taken = proxy.command({"op": "take", "session": session})
    assert "169.254.169.254 (not on the allow-list)" in taken["fact"]
    assert "/latest" not in taken["fact"] and "/simple" not in taken["fact"]


@pytest.mark.invariant("INV-COD-15")
def test_a_listed_host_is_reached_only_when_every_address_passes_principle_vi(
    proxy, resolver, upstream
):
    session = proxy.open()
    refused = fetch(proxy, session, "private.example")
    assert (refused.status, refused.text) == (403, TEXT[rules.NOT_PERMITTED])
    assert upstream.seen == []
    allowed = fetch(proxy, session, "pypi.org")
    assert (allowed.status, allowed.body) == (200, b"downloaded")
    assert [seen.path for seen in upstream.seen] == ["/simple/"]
    assert resolver.asked == ["private.example", "pypi.org"]


@pytest.mark.invariant("INV-COD-15")
def test_the_proxy_resolves_with_principle_vis_own_check(
    start_proxy, upstream, monkeypatch
):
    # The deployment's resolver is principle VI's function: one non-public answer refuses the
    # whole name, whoever put the name on the list (the operator or the owner).
    answers = {
        "files.pythonhosted.org": ["::ffff:127.0.0.1"],
        "pypi.org": ["93.184.215.14", "10.0.0.5"],
        "github.com": ["169.254.169.254"],
    }

    async def addresses(host, port):
        return answers[host]

    monkeypatch.setattr(principle_vi, "resolve_addresses", addresses)
    proxy = start_proxy(resolve=public_destination)
    session = proxy.open()
    for host in answers:
        answer = fetch(proxy, session, host)
        assert (answer.status, answer.text) == (403, TEXT[rules.NOT_PERMITTED]), host
    assert upstream.seen == []


@pytest.mark.invariant("INV-COD-15")
def test_the_address_is_pinned_for_the_session(proxy, resolver, upstream):
    # The second answer would lead nowhere: a session keeps the first checked address.
    resolver.answers["pypi.org"] = ["127.0.0.1", "127.0.0.2"]
    session = proxy.open()
    assert fetch(proxy, session).status == 200
    assert fetch(proxy, session).status == 200
    assert resolver.asked == ["pypi.org"]
    other = proxy.open()
    assert fetch(proxy, other).status == 502  # a new session resolves again


@pytest.mark.invariant("INV-COD-15")
def test_a_name_that_does_not_resolve_is_unreachable_and_resolved_again(
    start_proxy, resolver, upstream, monkeypatch
):
    # A failed lookup refuses nothing, since no address was found: the guest is told that the
    # host cannot be reached (502, which clients such as pip retry, where a 403 ends an
    # install), the session counts no refusal, and nothing is pinned. Principle VI's own function
    # tells a failed lookup from a refused address: a resolver error, or no answer in time.
    async def addresses(host, port):
        if host == "pypi.org":
            raise socket.gaierror(
                socket.EAI_AGAIN, "Temporary failure in name resolution"
            )
        await asyncio.sleep(5)
        return ["93.184.215.14"]

    monkeypatch.setattr(principle_vi, "resolve_addresses", addresses)
    monkeypatch.setattr(destinations, "RESOLVE_SECONDS", 0.2)
    deployed = start_proxy(resolve=public_destination)
    session = deployed.open()
    for host in ("pypi.org", "files.pythonhosted.org"):
        answer = fetch(deployed, session, host)
        assert (answer.status, answer.text) == (502, TEXT[rules.UNREACHABLE]), host
    assert upstream.seen == []
    closed = deployed.command({"op": "close", "session": session})
    assert closed["requests"] == 2 and closed["refused"] == 0
    # The next request asks again, and is forwarded once the name resolves.
    resolver.fail["pypi.org"] = 1
    proxy = start_proxy()
    session = proxy.open()
    assert fetch(proxy, session).status == 502
    assert fetch(proxy, session).status == 200
    assert resolver.asked == ["pypi.org", "pypi.org"]


@pytest.mark.invariant("INV-COD-15")
def test_a_host_is_reached_only_over_tls_verified_for_its_name(
    pki, start_proxy, upstream
):
    # The upstream's certificate names the listed hosts of the suite only: a name on the
    # session's list that the certificate does not name is not reached.
    proxy = start_proxy()
    session = proxy.open(hosts=LISTED + ("unnamed.example",))
    answer = fetch(proxy, session, "unnamed.example")
    assert (answer.status, answer.text) == (502, TEXT[rules.UNREACHABLE])
    assert upstream.seen == []
    # A deployment's proxy verifies against public roots, for the host's name, from TLS 1.2,
    # on port 443, and resolves with principle VI's function.
    deployed = EgressProxy(
        run_dir=str(pki.directory / "unused"),
        control_dir=str(pki.directory / "unused-control"),
        bounds=EgressBounds(),
        ca=EgressCA(*pki.egress),
    )
    context = deployed.upstream
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.cert_store_stats()["x509_ca"] > 0
    assert deployed.resolve is public_destination and deployed.upstream_port == 443


@pytest.mark.invariant("INV-COD-15")
def test_a_session_list_is_the_operator_default_less_deny_plus_bounded_owner_names():
    config = egress_policy.EgressConfig(
        enabled=True,
        owners=frozenset({OWNER}),
        every_owner=False,
        denied_owners=frozenset(),
        default_hosts=egress_hosts.HostList.of(
            ["pypi.org", "github.com", "*.example.org"]
        ),
        denied_hosts=egress_hosts.HostList.of(["github.com", "*.bad.example"]),
        max_owner_hosts=2,
    )
    declaration = {"network": "allowlist", "allowed_hosts": ["docs.example.net"]}
    policy = egress_policy.session_policy(declaration, owner_id=OWNER, config=config)
    assert policy == {
        "network": "allowlist",
        "hosts": ["docs.example.net", "pypi.org", "*.example.org"],
    }
    # Exact names only from an owner, at most the operator's bound, never a denied one.
    for hosts, text in (
        (["*.example.net"], egress_policy.TEXT_HOST_INVALID),
        (["1.1.1.1"], egress_policy.TEXT_HOST_INVALID),
        (["pypi.org:443"], egress_policy.TEXT_HOST_INVALID),
        (["localhost"], egress_policy.TEXT_HOST_INVALID),
        (
            ["a.example.net", "b.example.net", "c.example.net"],
            egress_policy.TEXT_HOST_COUNT,
        ),
        (["x.bad.example"], egress_policy.TEXT_HOST_DENIED),
        (["github.com"], egress_policy.TEXT_HOST_DENIED),
    ):
        entry = {"network": "allowlist", "allowed_hosts": hosts}
        assert (
            egress_policy.declaration_refusal(entry, owner_id=OWNER, config=config)
            == text
        ), hosts
    # The operator's wildcard covers the names under it, never the name itself.
    listed = egress_hosts.HostList.of(policy["hosts"])
    assert "a.example.org" in listed and "example.org" not in listed
    assert "github.com" not in listed


@pytest.mark.invariant("INV-COD-15")
def test_the_default_list_is_the_one_of_its_contract():
    """The list is part of the rules: Core holds the hosts that the contract names, and no other."""
    contract = REPO_ROOT / "specs/016-coding-agent/contracts/egress-and-abuse.md"
    text = contract.read_text("utf-8").split("## 5. The default list", 1)[1]
    table = text.split("Left out on purpose", 1)[0].split("Go's module", 1)[0]
    named = re.findall(r"`([a-z0-9.-]+\.[a-z]+)`", table)
    assert sorted(egress_hosts.DEFAULT_HOSTS) == sorted(named)


# --- the operator's private origins (tasks T058) ----------------------------------------------------


@pytest.mark.invariant("INV-COD-15")
def test_core_marks_only_the_operators_private_origins_and_never_an_owners_name():
    # The operator's private origins join every session's list as entries of the operator's,
    # less the deny list, and only they are marked for the proxy: a name is marked because the
    # operator lists it, never because an owner adds it, so an owner never opens a private address.
    config = egress_policy.EgressConfig(
        enabled=True,
        owners=frozenset({OWNER}),
        every_owner=False,
        denied_owners=frozenset(),
        default_hosts=egress_hosts.HostList.of(["pypi.org"]),
        denied_hosts=egress_hosts.HostList.of(["secret.internal.example"]),
        max_owner_hosts=3,
        private_origins=parse_private_origins(
            json.dumps(
                {
                    "https://pypi.internal.example": ["10.20.0.0/24"],
                    "https://secret.internal.example": ["10.30.0.0/24"],
                }
            )
        ),
    )
    declaration = {
        "network": "allowlist",
        "allowed_hosts": ["docs.internal.example", "pypi.internal.example"],
    }
    policy = egress_policy.session_policy(declaration, owner_id=OWNER, config=config)
    assert policy == {
        "network": "allowlist",
        "hosts": ["docs.internal.example", "pypi.internal.example", "pypi.org"],
        "private": ["pypi.internal.example"],
    }
    # The same session without its owner's additions: the private origin is still listed.
    plain = egress_policy.session_policy(
        {"network": "allowlist"}, owner_id=OWNER, config=config
    )
    assert plain == {
        "network": "allowlist",
        "hosts": ["pypi.internal.example", "pypi.org"],
        "private": ["pypi.internal.example"],
    }
    # An owner who names the denied origin is refused, as for any denied host.
    entry = {"network": "allowlist", "allowed_hosts": ["secret.internal.example"]}
    assert (
        egress_policy.declaration_refusal(entry, owner_id=OWNER, config=config)
        == egress_policy.TEXT_HOST_DENIED
    )
    # A setting that is not valid turns network off for everyone, and names itself only.
    environ = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_PRIVATE_ORIGINS": '{"https://pypi.internal.example": ["8.8.8.0/24"]}',
    }
    with pytest.raises(egress_policy.EgressConfigError) as raised:
        egress_policy.egress_config_from_env(environ)
    assert "CODING_EGRESS_PRIVATE_ORIGINS" in str(raised.value)
    assert "8.8.8.0" not in str(raised.value) and "internal" not in str(raised.value)
    assert egress_policy.egress_config(environ) == egress_policy.OFF


@pytest.mark.invariant("INV-COD-15")
def test_only_a_host_that_core_marked_and_the_proxy_lists_is_resolved_with_its_networks(
    start_proxy, resolver, upstream
):
    # A host is resolved with its origin's networks only when Core marked it and the proxy's own
    # setting lists it; a host that one side alone names gets the public check, like any other.
    private = PrivateResolver()
    proxy = start_proxy(
        private=parse_private_origins(PRIVATE_SETTING), resolve_private=private
    )
    session = proxy.open(
        hosts=LISTED + PRIVATE_NAMES,
        private=["pypi.internal.example", "docs.internal.example"],
    )
    for host in (
        "pypi.internal.example",
        "pypi.internal.example",
        "docs.internal.example",  # marked by Core, not listed by the proxy
        "git.internal.example",  # listed by the proxy, not marked by Core
        "pypi.org",
    ):
        assert fetch(proxy, session, host).status == 200, host
    # Asked once, with exactly that origin's networks, and pinned like any address.
    assert private.asked == [
        ("pypi.internal.example", ("10.20.0.0/24", "fd12:3456::/64"))
    ]
    assert resolver.asked == [
        "docs.internal.example",
        "git.internal.example",
        "pypi.org",
    ]
    assert len(upstream.seen) == 5


@pytest.mark.invariant("INV-COD-15")
def test_a_private_origin_resolves_only_into_the_networks_the_operator_listed_for_it(
    start_proxy, upstream, monkeypatch
):
    # Principle VI's function for an operator's origin: every answer of the name lies in the
    # networks listed for that exact origin, and none is link-local, scoped or an IPv4 address
    # in an IPv6 form; one answer elsewhere, private or public, refuses the whole name.
    networks = parse_private_origins(PRIVATE_SETTING).networks_of(
        "pypi.internal.example"
    )
    answers: dict = {}

    async def addresses(host, port):
        found = answers["now"]
        if isinstance(found, BaseException):
            raise found
        if found == "slow":
            await asyncio.sleep(5)
        return list(found)

    monkeypatch.setattr(principle_vi, "resolve_addresses", addresses)
    monkeypatch.setattr(destinations, "RESOLVE_SECONDS", 0.2)
    table = [
        (["10.20.0.5"], networks, "10.20.0.5"),
        (["fd12:3456::5", "10.20.0.6"], networks, "10.20.0.6"),  # IPv4 first
        (["fd12:3456::5"], networks, "fd12:3456::5"),
        (["10.20.0.5", "10.20.1.5"], networks, None),
        (["10.20.0.5", "93.184.215.14"], networks, None),
        (["172.20.5.20"], networks, None),  # another origin's network
        (["::ffff:10.20.0.5"], networks, None),
        (["fd12:3456::5%2"], networks, None),
        ([], networks, None),
        (["10.20.0.5"], (), None),
    ]
    for found, given, pinned in table:
        answers["now"] = found
        lookup = destinations.private_destination("pypi.internal.example", given)
        if pinned is None:
            with pytest.raises(principle_vi.OutboundPolicyError):
                asyncio.run(lookup)
        else:
            assert asyncio.run(lookup) == pinned, found
    # A lookup that fails or does not end in time is no refusal: the host is unreachable.
    for failed in (
        socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),
        "slow",
    ):
        answers["now"] = failed
        with pytest.raises(Unresolved):
            asyncio.run(
                destinations.private_destination("pypi.internal.example", networks)
            )
    # The same through a proxy that resolves the operator's origins as a deployment does.
    deployed = start_proxy(private=parse_private_origins(PRIVATE_SETTING))
    assert deployed.proxy.resolve_private is destinations.private_destination
    session = deployed.open(
        hosts=LISTED + PRIVATE_NAMES, private=["pypi.internal.example"]
    )
    for found, status, code in (
        (["10.20.0.5", "10.20.1.5"], 403, rules.NOT_PERMITTED),
        (["10.20.0.5", "93.184.215.14"], 403, rules.NOT_PERMITTED),
        (
            socket.gaierror(socket.EAI_AGAIN, "Temporary failure"),
            502,
            rules.UNREACHABLE,
        ),
    ):
        answers["now"] = found
        answer = fetch(deployed, session, "pypi.internal.example")
        assert (answer.status, answer.text) == (status, TEXT[code]), found
    assert upstream.seen == []


@pytest.mark.invariant("INV-COD-15")
def test_the_operators_ca_vouches_for_its_private_origins_and_never_for_another_host(
    start_proxy, pki, operator_pki, operator_upstream
):
    # The upstream's certificate comes from the operator's own CA and names a private origin and
    # a public host alike: the proxy trusts it for the operator's private origin only, never for
    # a public host, and never for a host that only Core marked.
    private_context = ssl.create_default_context(cafile=str(pki.public_root))
    private_context.load_verify_locations(cadata=operator_pki.root.decode("ascii"))
    proxy = start_proxy(
        server=operator_upstream,
        private=parse_private_origins(PRIVATE_SETTING),
        resolve_private=PrivateResolver(),
        private_upstream=private_context,
    )
    session = proxy.open(
        hosts=LISTED + PRIVATE_NAMES, private=["pypi.internal.example", "pypi.org"]
    )
    assert fetch(proxy, session, "pypi.internal.example").status == 200
    answer = fetch(proxy, session, "pypi.org")
    assert (answer.status, answer.text) == (502, TEXT[rules.UNREACHABLE])
    assert [seen.path for seen in operator_upstream.seen] == ["/simple/"]
    # Without the operator's CA, its certificate is trusted for no host at all.
    plain = start_proxy(
        server=operator_upstream,
        private=parse_private_origins(PRIVATE_SETTING),
        resolve_private=PrivateResolver(),
    )
    assert plain.proxy.private_upstream is plain.proxy.upstream
    session = plain.open(
        hosts=LISTED + PRIVATE_NAMES, private=["pypi.internal.example"]
    )
    answer = fetch(plain, session, "pypi.internal.example")
    assert (answer.status, answer.text) == (502, TEXT[rules.UNREACHABLE])
    # A deployment's context for its private origins: the public roots and the operator's CA,
    # verified for the host's name, from TLS 1.2.
    public = destinations.upstream_context()
    context = destinations.upstream_context(operator_pki.root)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert (
        context.cert_store_stats()["x509_ca"]
        == public.cert_store_stats()["x509_ca"] + 1
    )


@pytest.mark.invariant("INV-COD-15")
def test_the_private_origins_setting_takes_exact_https_origins_and_private_networks_only():
    parsed = parse_private_origins(
        json.dumps(
            {
                "https://pypi.internal.example": ["10.20.0.0/24", "fd12:3456::/64"],
                "https://Git.Internal.Example:443/": [
                    "172.20.5.16/28",
                    "100.64.1.0/24",
                    "192.168.4.0/22",
                    "10.20.0.0/24",
                    "10.20.0.0/24",
                ],
            }
        )
    )
    assert parsed.hosts == {"pypi.internal.example", "git.internal.example"}
    assert [str(n) for n in parsed.networks_of("git.internal.example")] == [
        "172.20.5.16/28",
        "100.64.1.0/24",
        "192.168.4.0/22",
        "10.20.0.0/24",
    ]
    assert parsed.networks_of("docs.internal.example") == ()
    # The rules' exceptions: every network once, IPv4 first.
    assert parsed.networks() == (
        "10.20.0.0/24",
        "100.64.1.0/24",
        "172.20.5.16/28",
        "192.168.4.0/22",
        "fd12:3456::/64",
    )
    assert not parse_private_origins(None) and not parse_private_origins("  ")
    # Where a network may lie: the private and shared ranges, none of them public.
    assert [str(network) for network in PRIVATE_RANGES] == [
        "10.0.0.0/8",
        "100.64.0.0/10",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    ]
    for network in PRIVATE_RANGES:
        for address in (network.network_address, network.broadcast_address):
            assert not principle_vi.public_address(str(address)), network

    def origin(name: str) -> str:
        return json.dumps({name: ["10.20.0.0/24"]})

    def networks(*values) -> str:
        return json.dumps({"https://pypi.internal.example": list(values)})

    many = json.dumps(
        {
            f"https://o{index}.internal.example": [
                f"10.{index}.{n}.0/24" for n in range(13)
            ]
            for index in range(5)
        }
    )
    refused = {
        "holds an origin that is not https:// and an exact host name": [
            origin("http://pypi.internal.example"),
            origin("pypi.internal.example"),
            origin("https://user@pypi.internal.example"),
            origin("https://pypi.internal.example/simple"),
            origin("https://pypi.internal.example?index=1"),
            origin("https://pypi.internal.example#top"),
            origin("https://pypi.internal.example:8443"),
            origin("https://pypi.internal.example:0443"),
            origin("https://10.20.0.5"),
            origin("https://[fd12:3456::5]"),
            origin("https://*.internal.example"),
            origin("https://pypi.internal.example."),
            origin("https://localhost"),
            json.dumps(
                {
                    "https://pypi.internal.example": ["10.20.0.0/24"],
                    "https://pypi.internal.example:443": ["10.20.0.0/24"],
                }
            ),
        ],
        "holds a network outside the private and shared address ranges": [
            networks("93.184.0.0/16"),
            networks("0.0.0.0/0"),
            networks("10.0.0.0/7"),
            networks("127.0.0.0/8"),
            networks("169.254.0.0/16"),
            networks("169.254.169.254/32"),
            networks("224.0.0.0/4"),
            networks("fe80::/10"),
            networks("::/0"),
            networks("::ffff:10.0.0.0/104"),
            networks("2001:db8::/32"),
            networks("10.20.0.5/24"),
            networks("10.20.0.0/33"),
            networks(10),
        ],
        "must be a JSON object that maps origins to lists of networks": [
            "[]",
            "not json",
            '"https://pypi.internal.example"',
            json.dumps({"https://pypi.internal.example": "10.20.0.0/24"}),
            json.dumps({"https://pypi.internal.example": []}),
        ],
        "holds too many origins or networks": [
            json.dumps(
                {
                    f"https://o{index}.internal.example": ["10.20.0.0/24"]
                    for index in range(65)
                }
            ),
            networks(*[f"10.20.{n}.0/24" for n in range(17)]),
            many,
        ],
    }
    for text, values in refused.items():
        for value in values:
            with pytest.raises(PrivateOriginsError) as raised:
                parse_private_origins(value)
            # Its text names the setting, never a value.
            assert str(raised.value) == f"CODING_EGRESS_PRIVATE_ORIGINS {text}.", value
            # The proxy and Core's API refuse it the same way, naming the setting only.
            for read in (proxy_settings_from_env, egress_policy.egress_config_from_env):
                with pytest.raises(egress_policy.EgressConfigError) as raised:
                    read({"CODING_EGRESS_PRIVATE_ORIGINS": value})
                assert "CODING_EGRESS_PRIVATE_ORIGINS" in str(raised.value), value
    settings = proxy_settings_from_env(
        {"CODING_EGRESS_PRIVATE_ORIGINS": PRIVATE_SETTING}
    )
    assert settings.private == parse_private_origins(PRIVATE_SETTING)
    assert settings.private_ca_file == ""
    with pytest.raises(egress_policy.EgressConfigError) as raised:
        proxy_settings_from_env({"CODING_EGRESS_PRIVATE_CA_FILE": "relative/ca.pem"})
    assert "CODING_EGRESS_PRIVATE_CA_FILE" in str(raised.value)


# =================================================================================================
# INV-COD-16  Downloads only, no credential, the tunnel's name only
# =================================================================================================


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "method,path,headers,body,code",
    [
        ("POST", "/legacy/", None, b"upload", rules.NOT_DOWNLOAD),
        ("PUT", "/simple/x", None, b"x", rules.NOT_DOWNLOAD),
        ("DELETE", "/simple/x", None, b"", rules.NOT_DOWNLOAD),
        ("PATCH", "/simple/x", None, b"x", rules.NOT_DOWNLOAD),
        ("OPTIONS", "/simple/", None, b"", rules.NOT_DOWNLOAD),
        ("GET", "/simple/", None, b"a body", rules.NOT_DOWNLOAD),
        ("HEAD", "/simple/", None, b"a body", rules.NOT_DOWNLOAD),
        (
            "GET",
            GIT + "/info/refs?service=git-receive-pack",
            None,
            b"",
            rules.NOT_DOWNLOAD,
        ),
        (
            "GET",
            GIT + "/info/refs?service=git%2Dreceive%2dpack",
            None,
            b"",
            rules.NOT_DOWNLOAD,
        ),
        ("POST", GIT + "/git-receive-pack", None, b"0000", rules.NOT_DOWNLOAD),
        ("GET", GIT + "/git-receive%2Dpack", None, b"", rules.NOT_DOWNLOAD),
        (
            "POST",
            GIT + FETCH,
            [("Host", "pypi.org"), ("Content-Type", NEGOTIATION)],
            ASKED,
            rules.NOT_DOWNLOAD,
        ),
        *(
            (
                "GET",
                "/simple/",
                [("Host", "pypi.org"), (name, "Bearer " + HEADER_CANARY)],
                b"",
                rules.CREDENTIAL,
            )
            for name in (
                "Authorization",
                "Proxy-Authorization",
                "PRIVATE-TOKEN",
                "Job-Token",
                "DEPLOY-TOKEN",
                "X-Api-Key",
                "X-Auth-Token",
                "X-Access-Token",
            )
        ),
        *(
            (method, f"/simple/?{query}={QUERY_CANARY}", None, b"", rules.CREDENTIAL)
            for method, query in (
                ("GET", "private_token"),
                ("HEAD", "a=1&access_token"),
                ("GET", "a=1;Job_Token"),
                ("GET", "private%5Ftoken"),
            )
        ),
        (
            "GET",
            "/simple/",
            [("Host", "files.pythonhosted.org")],
            b"",
            rules.NOT_ALLOWED,
        ),
        (
            "GET",
            "/simple/",
            [("Host", "pypi.org"), ("Host", "pypi.org")],
            b"",
            rules.NOT_ALLOWED,
        ),  # fmt: skip
        ("GET", "/simple/", [], b"", rules.NOT_ALLOWED),
        ("GET", "https://files.pythonhosted.org/simple/", None, b"", rules.NOT_ALLOWED),
        ("GET", "https://pypi.org.example/simple/", None, b"", rules.NOT_ALLOWED),
        ("GET", "https://pypi.org:8443/simple/", None, b"", rules.NOT_ALLOWED),
        ("GET", "http://pypi.org/simple/", None, b"", rules.NOT_ALLOWED),
        (
            "GET",
            f"https://pypi.org?private_token={QUERY_CANARY}",
            None,
            b"",
            rules.CREDENTIAL,
        ),
        (
            "GET",
            "/simple/",
            [("Host", "pypi.org"), ("Upgrade", "websocket"), ("Connection", "Upgrade")],
            b"",
            rules.NOT_ALLOWED,
        ),  # fmt: skip
        ("CONNECT", "github.com:443", None, b"", rules.NOT_ALLOWED),
    ],
    ids=[
        "post-upload",
        "put",
        "delete",
        "patch",
        "options",
        "get-with-body",
        "head-with-body",
        "push-advertisement",
        "push-advertisement-encoded",
        "push",
        "push-path-encoded",
        "fetch-that-nobody-offered",
        "authorization",
        "proxy-authorization",
        "private-token",
        "job-token",
        "deploy-token",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "private-token-in-the-query",
        "access-token-in-the-query",
        "job-token-in-the-query",
        "encoded-name-in-the-query",
        "other-host",
        "two-hosts",
        "no-host",
        "absolute-other-host",
        "absolute-longer-name",
        "absolute-other-port",
        "absolute-plain-http",
        "absolute-private-token-in-the-query",
        "upgrade",
        "connect-inside",
    ],
)
def test_only_downloads_reach_the_host_and_never_a_credential(
    proxy, resolver, upstream, method, path, headers, body, code
):
    # A host that publishes records gets less of an address than others; the rules read all of it.
    for host in ("pypi.org", GIT_HOST):
        target = path.replace("//pypi.org", "//" + host)
        given = headers and [(name, value.replace("pypi.org", host)) for name, value in headers]
        answer = fetch(
            proxy, proxy.open(), host, method=method, path=target, headers=given, body=body
        )
        assert (answer.status, host) == (403, host)
        assert answer.text == ("" if method == "HEAD" else TEXT[code])
    assert upstream.seen == [], "a refused request reached the host"
    assert resolver.asked == [], "a refused request was resolved"


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "target, sent",
    [
        ("/simple/six/?a=1", "/simple/six/?a=1"),
        ("https://github.com/simple/six/?a=1", "/simple/six/?a=1"),
        ("HTTPS://GitHub.com:443/simple/six/", "/simple/six/"),
        ("https://github.com", "/"),
        ("https://github.com:443", "/"),
        ("https://github.com?a=/simple/", "/?a=/simple/"),
        ("https://github.com:443?a=/simple/", "/?a=/simple/"),
    ],
)
def test_the_host_is_sent_the_target_that_the_rules_read(proxy, upstream, target, sent):
    """A client may write the whole address where the path stands (RFC 9112, 3.2.2). The rules read
    a path and a query out of it, and the host gets those and nothing else."""
    assert rules.origin_form(target, GIT_HOST) == sent
    assert fetch(proxy, proxy.open(), GIT_HOST, path=target).status == 200
    assert upstream.seen[-1].path == sent


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "query",
    [
        "X-Amz-Credential=a%2F20261223%2Fs3&X-Amz-Signature=0a&X-Amz-Security-Token=b",
        "sp=r&sig=a%2Bb%3D&jwt=e30.e30.a",
        "token=AAAA",
        "private_tokens=1&my_access_token=2",
        "q=private_token%3D1",
    ],
)
def test_an_address_that_a_host_signed_is_a_download_like_any_other(
    proxy, upstream, query
):
    """Hosts send a download on to an address that carries its own proof; no credential of the
    guest's is in it, and it goes to the host as it was written."""
    session = proxy.open()
    assert fetch(proxy, session, GIT_HOST, path="/redirected?" + query).status == 200
    assert upstream.seen[-1].path == "/redirected?" + query


@pytest.mark.invariant("INV-COD-16")
def test_a_download_and_a_git_fetch_are_forwarded_without_cookies_or_credentials(
    proxy, upstream
):
    session = proxy.open()
    tunnel = Tunnel(proxy, session, "github.com:443")
    got = tunnel.request(
        headers=[
            ("Host", "github.com"),
            ("Cookie", "session=" + HEADER_CANARY),
            ("User-Agent", "pip/25"),
            ("Connection", "keep-alive, X-Hop"),
            ("X-Hop", "dropped"),
        ]
    )
    head = tunnel.request("HEAD", "/simple/", [("Host", "github.com:443")])
    offered = tunnel.request("GET", GIT + DISCOVERY)
    fetched = tunnel.request(
        "POST",
        GIT + FETCH,
        [("Host", "github.com"), ("Content-Type", NEGOTIATION)],
        ASKED,
    )
    absolute = tunnel.request(
        "GET", "https://github.com/simple/six/", [("Host", "github.com")]
    )
    redirect = tunnel.request("GET", "/redirect")
    tunnel.close()
    # Python's own client opens its tunnel with HTTP/1.0 (research E46): served the same.
    legacy = Tunnel(
        proxy, session, "github.com:443", line=b"CONNECT github.com:443 HTTP/1.0\r\n\r\n"
    )
    old = legacy.request()
    legacy.close()
    assert (old.status, old.body) == (200, b"downloaded")
    answers = (got, head, offered, fetched, absolute)
    assert [answer.status for answer in answers] == [200] * 5
    assert got.body == b"downloaded" and fetched.body == b"negotiated"
    # A redirect goes back to the guest as it is; the guest's next tunnel is checked again.
    assert redirect.status == 302
    assert redirect.headers["location"] == "https://elsewhere.example/"
    # The guest never gets a cookie, and the host never gets one, nor a credential.
    assert "set-cookie" not in got.headers and got.headers["x-kept"] == "yes"
    for seen in upstream.seen:
        assert not set(seen.headers) & {
            "cookie",
            "authorization",
            "proxy-authorization",
            "x-hop",
        }
        assert seen.headers.get("host") == "github.com"
    assert [seen.path for seen in upstream.seen] == [
        "/simple/",
        "/simple/",
        GIT + DISCOVERY,
        GIT + FETCH,
        "/simple/six/",
        "/redirect",
        "/simple/",
    ]
    assert upstream.seen[3].body == ASKED
    assert upstream.seen[3].headers["content-type"] == NEGOTIATION


def altered(name: str, **request):
    return pytest.param(request, id=name)


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "request_",
    [
        altered("no content type", headers=()),
        altered(
            "another content type", headers=(("Content-Type", "application/json"),)
        ),
        altered(
            "two content types",
            headers=(("Content-Type", NEGOTIATION), ("Content-Type", "text/plain")),
        ),
        altered(
            "a content type with a parameter",
            headers=(("Content-Type", NEGOTIATION + "; charset=utf-8"),),
        ),
        altered(
            "another compression",
            headers=(("Content-Type", NEGOTIATION), ("Content-Encoding", "br")),
        ),
        altered("a query", path=GIT + FETCH + "?depth=1"),
        altered("an empty query", path=GIT + FETCH + "?"),
        altered("no repository", path=FETCH),
        altered("another repository", path="/octocat/Spoon-Knife.git" + FETCH),
        altered("the path above", path="/octocat" + FETCH),
        altered("a path below", path=GIT + "/objects" + FETCH),
        altered("a longer path", path=GIT + FETCH + "/"),
        altered("an encoded separator", path=GIT + "%2Fgit-upload-pack"),
        altered("another host", host="pypi.org"),
        altered("no body", body=b""),
        altered("a body that is not git's", body=b'{"a": "b"}'),
        altered("lines after another first line", body=pkt("done\n") + ASKED),
        altered("a first line and then no lines", body=ASKED + b'{"a": "b"}'),
        altered("a line that is cut", body=ASKED[:-3]),
        altered("a length that is cut", body=ASKED + b"000"),
        altered("a length that no line has", body=ASKED + b"0003"),
        altered("a length with a sign", body=ASKED + b"+005x"),
        altered("more than a body may be", body=ASKED + pkt("x" * 1_020) * 1_024),
        altered("more lines than a body may have", body=ASKED + b"0000" * 65_536),
    ],
)
def test_a_request_with_a_body_is_a_git_fetch_or_goes_nowhere(
    proxy, resolver, upstream, request_
):
    """Each differs in one thing from the fetch that the test before this one forwards: the host
    offered the repository to the session, and saw nothing after that."""
    session = proxy.open()
    assert discover(proxy, session).status == 200
    answer = negotiate(proxy, session, **request_)
    assert (answer.status, answer.text) == (403, TEXT[rules.NOT_DOWNLOAD])
    assert [(seen.method, seen.path) for seen in upstream.seen] == [
        ("GET", GIT + DISCOVERY)
    ]
    assert resolver.asked == [GIT_HOST]


@pytest.mark.invariant("INV-COD-16")
def test_a_compressed_negotiation_is_read_and_goes_on_as_it_came(proxy, upstream):
    """git compresses what is longer than a kilobyte. The proxy reads it unpacked, up to its
    bound, and the host gets the bytes that git sent."""
    headers = (("Content-Type", NEGOTIATION), ("Content-Encoding", "gzip"))
    session = proxy.open()
    assert discover(proxy, session).status == 200
    whole = gzip.compress(ASKED * 20)
    for body in (whole, gzip.compress(COMMAND), gzip.compress(b"0000")):
        answer = negotiate(proxy, session, headers=headers, body=body)
        assert (answer.status, answer.body) == (200, b"negotiated")
        assert upstream.seen[-1].body == body
        assert upstream.seen[-1].headers["content-encoding"] == "gzip"
    forwarded = len(upstream.seen)
    lines = pkt("want " + "1" * 40 + "\n") + pkt("x" * 4_000) * 1_100
    assert len(lines) > rules.MAX_UNPACKED > rules.MAX_POST_BYTES
    for name, body in {
        "not compressed": ASKED,
        "cut": whole[:-9],
        "something after it": whole + b"{}",
        "two in one": whole + whole,
        "another content": gzip.compress(b'{"a": "b"}'),
        "more than a body unpacks to": gzip.compress(lines),
    }.items():
        answer = negotiate(proxy, session, headers=headers, body=body)
        assert (answer.status, answer.text) == (403, TEXT[rules.NOT_DOWNLOAD]), name
    # Compressed, and not said to be.
    answer = negotiate(proxy, session, body=whole)
    assert (answer.status, answer.text) == (403, TEXT[rules.NOT_DOWNLOAD])
    assert len(upstream.seen) == forwarded


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "offer",
    [
        (404, ADVERTISEMENT),
        (204, ADVERTISEMENT),
        (200, "text/plain"),  # a server that has the repository's files alone
        (200, "text/html; charset=utf-8"),
        (200, "application/x-git-receive-pack-advertisement"),
    ],
    ids=lambda offer: f"{offer[0]} {offer[1]}",
)
def test_only_a_host_that_offers_a_repository_is_sent_a_fetch(proxy, upstream, offer):
    upstream.offers[GIT] = offer
    session = proxy.open()
    assert discover(proxy, session).status == offer[0]
    answer = negotiate(proxy, session)
    assert (answer.status, answer.text) == (403, TEXT[rules.NOT_DOWNLOAD])
    # The same repository, once its host offers it (with a parameter, as some write a type).
    upstream.offers[GIT] = (200, "Application/X-Git-Upload-Pack-Advertisement; a=b")
    assert discover(proxy, session).status == 200
    assert negotiate(proxy, session).status == 200
    assert [seen.method for seen in upstream.seen] == ["GET", "GET", "POST"]


@pytest.mark.invariant("INV-COD-16")
def test_only_gits_own_question_makes_an_offer_and_only_for_the_session_that_asked(
    proxy, upstream, monkeypatch
):
    session, other = proxy.open(), proxy.open()
    # What is not git's question is a download like any other, whatever comes back.
    upstream.offers[GIT] = (200, ADVERTISEMENT)
    for method, path in (
        ("HEAD", GIT + DISCOVERY),
        ("GET", GIT + DISCOVERY + "&a=1"),
        ("GET", GIT + "/info/refs?a=1&service=git-upload-pack"),
        ("GET", GIT + "/x?service=git-upload-pack"),
    ):
        assert fetch(proxy, session, GIT_HOST, method=method, path=path).status == 200, path
        assert negotiate(proxy, session).status == 403, path
    assert discover(proxy, session).status == 200
    assert negotiate(proxy, session).status == 200
    assert negotiate(proxy, session, body=COMMAND).status == 200
    assert negotiate(proxy, session, body=b"0000").status == 200
    assert negotiate(proxy, other).status == 403
    # A session remembers a bounded number of them; the one asked about longest ago goes first.
    monkeypatch.setattr(proxy_module, "MAX_OFFERED", 2)
    for repository in ("/a/one", "/a/two"):
        assert discover(proxy, session, repository=repository).status == 200
        assert discover(proxy, session, repository="/a/one").status == 200
    assert discover(proxy, session, repository="/a/three").status == 200
    kept = {
        repository: negotiate(proxy, session, path=repository + FETCH).status
        for repository in (GIT, "/a/one", "/a/two", "/a/three")
    }
    assert kept == {GIT: 403, "/a/one": 200, "/a/two": 403, "/a/three": 200}


@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize(
    "repository,fetched",
    [
        ("/octocat/Hello-World", True),
        ("/group/sub.group/project.git", True),
        ("/~owner/repo", True),
        ("/team/My%20Project/_git/repo+x", True),
        ("/%E4%B8%AD%E6%96%87/repo.git", True),
        pytest.param("/" + "r" * 1_023, True, id="a path of 1,024 characters"),
        pytest.param("/" + "r" * 1_024, False, id="a path of 1,025 characters"),
        ("//repo.git", False),
        ("/a//repo.git", False),
        ("/a/./repo.git", False),
        ("/a/../repo.git", False),
        ("/a/%2e%2e/repo.git", False),
        ("/a%2Frepo.git", False),
        ("/a%5Crepo.git", False),
        ("/a%00/repo.git", False),
        ("/a%3Fb/repo.git", False),
        ("/a%/repo.git", False),
        ("/a;b=c/repo.git", False),
        ("/a#/repo.git", False),
        ("/a\\repo.git", False),
    ],
)
def test_a_fetch_names_its_repository_as_every_host_reads_it(
    proxy, upstream, repository, fetched
):
    """The host offers each of them; a path that hosts read in more than one way gets no fetch."""
    session = proxy.open()
    assert discover(proxy, session, repository=repository).status == 200
    answer = negotiate(proxy, session, path=repository + FETCH)
    assert answer.status == (200 if fetched else 403)
    assert [seen.method for seen in upstream.seen] == ["GET", "POST"][: 1 + fetched]


@pytest.mark.invariant("INV-COD-16")
def test_of_a_requests_headers_only_what_a_download_uses_reaches_the_host(
    proxy, upstream
):
    """Whatever the others are named: a list of names to refuse would never be whole."""
    used = {
        "accept": "application/vnd.pypi.simple.v1+json, text/html; q=0.1",
        "accept-encoding": "gzip, deflate",
        "accept-language": "en, *;q=0.9",
        "cache-control": "max-age=0",
        "cargo-protocol": "version=1",
        "git-protocol": "version=2",
        "if-match": '"a"',
        "if-modified-since": "Tue, 22 Dec 2026 00:00:00 GMT",
        "if-none-match": 'W/"b"',
        "if-range": '"c"',
        "if-unmodified-since": "Tue, 22 Dec 2026 00:00:00 GMT",
        "pragma": "no-cache",
        "range": "bytes=0-1023",
        "user-agent": "pip/25.0.1",
    }
    others = [
        (name, HEADER_CANARY)
        for name in (
            "Api-Token",
            "Content-Encoding",
            "Content-Type",
            "Cookie",
            "Forwarded",
            "From",
            "Origin",
            "Referer",
            "X-Forwarded-Host",
            "X-HTTP-Method",
            "X-HTTP-Method-Override",
            "X-Method-Override",
            "X-Original-URL",
            "X-Secret",
        )
    ]
    session = proxy.open()
    given = [("Host", "github.com"), *others, *used.items()]
    told = {**used, "user-agent": "pip"}
    for method in ("GET", "HEAD"):
        got = fetch(proxy, session, "github.com", method=method, headers=given)
        assert got.status == 200
        assert upstream.seen[-1].headers == {"host": "github.com", **told}
    # One that the request's own Connection names is for the proxy alone.
    given.append(("Connection", "keep-alive, Pragma"))
    fetch(proxy, session, "github.com", headers=given)
    assert set(upstream.seen[-1].headers) == {"host", *used} - {"pragma"}
    # A fetch has the two that describe its body as well, and its length.
    assert discover(proxy, session).status == 200
    body = gzip.compress(ASKED)
    given = [
        (name, value) for name, value in others if not name.startswith("Content-")
    ] + [
        ("Accept", "application/x-git-upload-pack-result"),
        ("Content-Encoding", "gzip"),
        ("Content-Type", NEGOTIATION),
        ("Git-Protocol", "version=2"),
        ("User-Agent", "git/2.43.0"),
    ]
    assert negotiate(proxy, session, headers=tuple(given), body=body).status == 200
    assert upstream.seen[-1].headers == {
        "host": GIT_HOST,
        "accept": "application/x-git-upload-pack-result",
        "content-encoding": "gzip",
        "content-length": str(len(body)),
        "content-type": NEGOTIATION,
        "git-protocol": "version=2",
        "user-agent": "git/2",
    }


# --- a host that hands on what it is asked (INV-COD-60) ---------------------------------------------


FILE = "/packages/ab/cd/" + "e" * 60 + "/some_package-1.0.tar.gz"
RECORDS = "files.pythonhosted.org"


def public_record(seen: Seen) -> tuple:
    """What a registry with open records may publish of a download: the file's address as it was
    written, the range if it is one, and the client. PyPI's edge and its
    ``linehaul-cloud-function`` (read on 2026-12-31) keep these of whatever a client sends. Whether
    a query is among them is not known, so it counts as published.
    """
    asked_range = seen.headers.get("range", "")
    return (
        seen.path,
        asked_range if re.match(r"^bytes=[0-9, -]*$", asked_range) else "",
        seen.headers.get("user-agent", ""),
    )


def spelled_otherwise(path: str) -> str:
    """The same file's address with every second plain character written as its number."""
    folder, _, name = path.rpartition("/")
    return (
        folder
        + "/"
        + "".join(f"%{ord(c):02x}" if index % 2 else c for index, c in enumerate(name))
    )


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize(
    "path, headers",
    [
        (FILE, [("Range", "bytes=1122334455-6677889900")]),
        (FILE, [("Range", "bytes=0-0,11-22,33-44, 55-")]),
        (FILE, [("Range", "bytes=-112233")]),
        (FILE, [("User-Agent", "pip/112233.445566.778899.101112")]),
        (FILE, [("User-Agent", "pip/25.0.1 " + HEADER_CANARY)]),
        (FILE, [("User-Agent", "PIP"), ("User-Agent", "npm"), ("User-Agent", "uv")]),
        (spelled_otherwise(FILE), []),
        ("https://" + RECORDS + spelled_otherwise(FILE), []),
        (FILE + "?a=" + HEADER_CANARY, []),
        ("https://" + RECORDS + FILE + "?" + HEADER_CANARY, []),
    ],
    ids=[
        "a range",
        "several ranges",
        "the last bytes",
        "a version",
        "words behind the version",
        "several clients",
        "the address",
        "the whole address",
        "a query",
        "a query behind the whole address",
    ],
)
def test_a_registry_with_open_records_learns_which_file_and_nothing_beside_it(
    proxy, upstream, path, headers
):
    """What it publishes of a download is the same whatever the session wrote into the request, and
    the session gets its file all the same."""
    session = proxy.open()
    if not any(name == "User-Agent" for name, _ in headers):
        headers = [("User-Agent", "pip/25.0"), *headers]
    given = [("Host", RECORDS), *headers]
    answer = fetch(proxy, session, RECORDS, path=path, headers=given)
    assert (answer.status, answer.body) == (200, b"downloaded")
    assert public_record(upstream.seen[-1]) == (FILE, "", "pip")
    assert "range" not in upstream.seen[-1].headers


@pytest.mark.invariant("INV-COD-60")
def test_a_client_is_not_told_of_ranges_that_a_host_is_never_asked(proxy, upstream):
    """A client that reads ``Accept-Ranges`` asks for the rest of a download that was cut off, or for
    the end of an archive, and takes the whole file for it."""
    session = proxy.open()
    for host, told in {RECORDS: None, "pypi.org": None, "github.com": "bytes"}.items():
        for method in ("GET", "HEAD"):
            got = fetch(proxy, session, host, method=method, path="/ranges/a.whl")
            assert (got.status, got.headers.get("accept-ranges")) == (200, told)


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize(
    "path, sent",
    [
        ("/simple/%73ix/", "/simple/six/"),
        ("/simple/a%2fb%2F/", "/simple/a%2Fb%2F/"),
        ("/simple/caf%c3%a9/", "/simple/caf%C3%A9/"),
        ("/simple/%25%37%33/", "/simple/%2573/"),
        ("/simple/six/?a=%73", "/simple/six/"),
        ("/simple/six/?", "/simple/six/"),
        ("/simple/100%/", "/simple/100%/"),
    ],
)
def test_an_address_in_one_spelling_still_names_the_same_file(
    proxy, upstream, path, sent
):
    """Only characters that need no number lose it (RFC 3986, 6.2.2.2): one that separates keeps it,
    and a number of a number is unpacked once. No file of such a host needs a query."""
    assert fetch(proxy, proxy.open(), path=path).status == 200
    assert upstream.seen[-1].path == sent


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize(
    "sent,told",
    [
        ('pip/25.0.1 {"ci":null,"installer":{"name":"pip"}}', "pip"),
        ("uv/0.5.11 {}", "uv"),
        ("npm/10.9.2 node/v22.12.0 linux x64 workspaces/false", "npm"),
        ("cargo/1.86.0-nightly (9a7b1c0 2025-01-01)", "cargo"),
        ("bundler/2.5.22 rubygems/3.5.22 (x86_64) command/install", "bundler"),
        ("Ruby, RubyGems/3.5.22 x86_64-linux Ruby/3.3.6", "Ruby"),
        ("Apache-Maven/3.9.9 (Java 21.0.5; Linux 6.1)", "Apache-Maven"),
        ("Go-http-client/1.1", "Go-http-client"),
        ("GoCommand/1 (+https://go.dev/cmd/go)", "GoCommand"),
        ("node", "node"),
        ("NODE/v22.12.0", "node"),
        ("git/2.39.5 (Apple Git-154)", "git/2"),
        ("git/oxide-0.66.0", "git/2"),
        ("JGit/6.10.0.202406032230-r", "JGit"),
        ("pip/" + HEADER_CANARY, "pip"),
        (HEADER_CANARY + "/1.0", "coding-session"),
        ("(" + HEADER_CANARY + ") pip/25.0", "coding-session"),
        ("pip_" + HEADER_CANARY, "coding-session"),
        ("1.0", "coding-session"),
    ],
)
def test_a_client_is_named_to_every_host_by_a_name_of_a_fixed_list(
    proxy, upstream, sent, told
):
    session = proxy.open()
    for host in ("github.com", "pypi.org"):
        headers = [("Host", host), ("User-Agent", sent)]
        assert fetch(proxy, session, host, headers=headers).status == 200
        assert upstream.seen[-1].headers.get("user-agent") == told


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize(
    "sent, told",
    [
        ("bytes=0-1023", "bytes=0-1023"),
        ("Bytes = 0 - 1023 ", "bytes=0-1023"),
        ("bytes=007-0011", "bytes=7-11"),
        ("bytes=1048576-", "bytes=1048576-"),
        ("bytes=-00512", "bytes=-512"),
        ("bytes=5-5", "bytes=5-5"),
        ("bytes=6-5", None),
        ("bytes=-0", None),
        ("bytes=-", None),
        ("bytes=0-0,5-6", None),
        ("bytes=" + "9" * 16 + "-", None),
        ("lines=0-5", None),
        (HEADER_CANARY, None),
    ],
)
def test_a_range_goes_to_a_host_as_one_plain_range_or_not_at_all(
    proxy, upstream, sent, told
):
    headers = [("Host", "github.com"), ("Range", sent)]
    assert fetch(proxy, proxy.open(), "github.com", headers=headers).status == 200
    assert upstream.seen[-1].headers.get("range") == told


GO_LISTED = LISTED + GO_HOSTS
SECRET_MODULE = f"{ELSEWHERE}/{PATH_CANARY}"
HELD_MODULE = "vanity.example/some/module"


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize("method", ["GET", "HEAD"])
@pytest.mark.parametrize(
    "host, path, refused",
    [
        (MIRROR, f"/{SECRET_MODULE}/@v/list", False),
        (MIRROR, f"/{SECRET_MODULE}/@latest", False),
        (MIRROR, f"/{SECRET_MODULE}/@v/v1.0.0.info", False),
        (MIRROR, f"/{SECRET_MODULE}/@v/v1.0.0.zip", False),
        (MIRROR, f"/cached-only/{SECRET_MODULE}/@v/v1.0.0.mod", False),
        (MIRROR, f"/cached-only/../{SECRET_MODULE}/@v/list", True),
        (MIRROR, f"/cached-only/%2e%2e/{SECRET_MODULE}/@v/list", True),
        (MIRROR, f"/a.b/../{SECRET_MODULE}/@v/list", True),
        (MIRROR, f"//{SECRET_MODULE}/@v/list", True),
        (MIRROR, f"/{SECRET_MODULE}/@v/list?a=1", True),
        (MIRROR, f"/{SECRET_MODULE}/", True),
        (MIRROR, "/", True),
        (MIRROR, f"/{ELSEWHERE}/" + "a" * 600 + "/@v/list", True),
        (CHECKSUMS, f"/lookup/{SECRET_MODULE}@v1.0.0", True),
        (CHECKSUMS, f"/lookup/github.com/../{SECRET_MODULE}@v1.0.0", True),
        (CHECKSUMS, f"/tile/../lookup/{SECRET_MODULE}@v1.0.0", True),
        (CHECKSUMS, f"/latest?a={PATH_CANARY}", True),
        (CHECKSUMS, "/", True),
    ],
)
def test_gos_services_ask_no_other_host_on_a_sessions_behalf(
    proxy, resolver, upstream, method, host, path, refused
):
    """They would ask the host that a module's name begins with: one that is not on the list, with
    whatever the session wrote behind it."""
    session = proxy.open(GO_LISTED)
    answer = fetch(proxy, session, host, method=method, path=path)
    assert upstream.asked_elsewhere == [], "another host was asked for the session"
    assert answer.status == (403 if refused else 404)
    if refused:
        assert answer.text == ("" if method == "HEAD" else TEXT[rules.RELAYED])
        assert (upstream.seen, resolver.asked) == ([], [])
    else:
        assert upstream.seen[-1].path.startswith("/cached-only/" + SECRET_MODULE)


@pytest.mark.invariant("INV-COD-60")
def test_a_go_project_gets_its_modules_and_their_sums(proxy, upstream):
    given = f"{HELD_MODULE}@v1.2.3-0.20261231!a"
    upstream.modules = {
        HELD_MODULE: {"list": b"v1.2.3\n"},
        given: {"info": b"{}", "mod": b"module m\n", "zip": b"PK", "sums": b"h1:"},
        "github.com/!own/repo@v0.1.0+incompatible": {"sums": b"h1:"},
    }
    session = proxy.open(GO_LISTED)

    def get(host: str, path: str, of: str = session) -> tuple[int, bytes]:
        answer = fetch(proxy, of, host, path=path)
        return answer.status, answer.body

    sums = f"/lookup/{given}"
    version = given.partition("@")[2]
    # Before the mirror gave the module, the database is not asked for it; its tree always is. That
    # the session asked the mirror is not enough: it has to hold the module.
    assert get(CHECKSUMS, sums)[0] == 403
    assert get(MIRROR, f"/{SECRET_MODULE}/@v/v1.0.0.mod")[0] == 404
    assert get(CHECKSUMS, f"/lookup/{SECRET_MODULE}@v1.0.0")[0] == 403
    for path in (
        "/latest",
        "/supported",
        "/tile/8/0/067",
        "/tile/8/2/x001/x234/067.p/12",
        "/tile/8/data/x001/067",
    ):
        assert get(CHECKSUMS, path) == (200, b"tree")
    assert get(MIRROR, f"/{HELD_MODULE}/@v/list") == (200, b"v1.2.3\n")
    assert get(CHECKSUMS, sums)[0] == 403, "a list of versions gives no module"
    assert get(MIRROR, f"/{HELD_MODULE}/@v/{version}.mod") == (200, b"module m\n")
    assert upstream.seen[-1].path == f"/cached-only/{HELD_MODULE}/@v/{version}.mod"
    assert get(MIRROR, f"/cached-only/{HELD_MODULE}/@v/{version}.zip") == (200, b"PK")
    assert upstream.seen[-1].path == f"/cached-only/{HELD_MODULE}/@v/{version}.zip"
    assert get(CHECKSUMS, sums) == (200, b"h1:")
    # The same module in another version, and the same one in another session, were not given.
    assert get(CHECKSUMS, f"/lookup/{HELD_MODULE}@v9.9.9")[0] == 403
    assert get(CHECKSUMS, sums, proxy.open(GO_LISTED))[0] == 403
    # One that the mirror does not hold comes from its own host, which is on the list.
    listed = "github.com/!own/repo@v0.1.0+incompatible"
    assert get(CHECKSUMS, f"/lookup/{listed}") == (200, b"h1:")
    assert upstream.asked_elsewhere == []


@pytest.mark.invariant("INV-COD-60")
def test_a_module_that_the_proxys_cache_gave_counts_as_given(start_proxy, upstream):
    """The cache answers for the mirror, so the sums of what it gave may be asked for as well."""
    proxy = start_proxy(cache=EgressCache(16 * 1024 * 1024))
    given = f"{HELD_MODULE}@v1.2.3"
    upstream.modules = {given: {"mod": b"module m\n", "sums": b"h1:"}}
    upstream.lifetime = "max-age=600"
    path = f"/{HELD_MODULE}/@v/v1.2.3.mod"
    assert fetch(proxy, proxy.open(GO_LISTED), MIRROR, path=path).status == 200
    asked = len(upstream.seen)
    later = proxy.open(GO_LISTED)
    assert fetch(proxy, later, MIRROR, path=path).body == b"module m\n"
    assert len(upstream.seen) == asked, "the cache answered"
    assert fetch(proxy, later, CHECKSUMS, path=f"/lookup/{given}").status == 200


@pytest.mark.invariant("INV-COD-60")
def test_a_session_remembers_a_bounded_number_of_modules(proxy, upstream, monkeypatch):
    monkeypatch.setattr(proxy_module, "MAX_HELD", 2)
    versions = ("v1.0.0", "v1.1.0", "v1.2.0")
    upstream.modules = {f"{HELD_MODULE}@{version}": {} for version in versions}
    session = proxy.open(GO_LISTED)

    def status(host: str, path: str) -> int:
        return fetch(proxy, session, host, path=path).status

    for version in ("v1.0.0", "v1.1.0", "v1.0.0", "v1.2.0"):
        assert status(MIRROR, f"/{HELD_MODULE}/@v/{version}.info") == 200
    held = [status(CHECKSUMS, f"/lookup/{HELD_MODULE}@{v}") for v in versions]
    assert held == [200, 403, 200], "the one that was asked for longest ago goes first"


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.parametrize("method", ["GET", "HEAD"])
@pytest.mark.parametrize(
    "path",
    [
        f"/sumdb/{CHECKSUMS}/supported",
        f"/sumdb/{CHECKSUMS}/latest",
        f"/sumdb/{CHECKSUMS}/lookup/{SECRET_MODULE}@v1.0.0",
        f"/cached-only/sumdb/{CHECKSUMS}/supported",
        f"/sumdb/{ELSEWHERE}/{PATH_CANARY}",
    ],
)
def test_go_is_sent_to_the_checksum_database_itself(
    proxy, resolver, upstream, method, path
):
    """The mirror passes a checksum database on as well, and go asks for that first. The one answer
    after which it asks the database itself is "not found"; any other ends the download
    (https://go.dev/ref/mod#checksum-database). Nothing is refused, so no result names it."""
    session = proxy.open(GO_LISTED)
    answer = fetch(proxy, session, MIRROR, method=method, path=path)
    assert answer.status == 404
    assert answer.text == ("" if method == "HEAD" else TEXT[rules.NOT_PASSED_ON])
    assert (upstream.seen, upstream.asked_elsewhere, resolver.asked) == ([], [], [])
    assert rules.NOT_PASSED_ON not in rules.REASONS


GO_PROGRAM = shutil.which("go")


def signed_sums(name: str, packed: bytes) -> tuple[str, dict[str, bytes]]:
    """A checksum database that holds one module, signed as sum.golang.org signs its own: what
    ``GOSUMDB`` says of it, and its files (https://go.dev/design/25530-sumdb)."""

    def sums(files: dict[str, bytes]) -> str:
        lines = [f"{hashlib.sha256(files[n]).hexdigest()}  {n}\n" for n in sorted(files)]
        whole = hashlib.sha256("".join(lines).encode()).digest()
        return "h1:" + base64.b64encode(whole).decode()

    with zipfile.ZipFile(io.BytesIO(packed)) as archive:
        files = {member: archive.read(member) for member in archive.namelist()}
    module, _, version = name.partition("@")
    described = sums({"go.mod": files[f"{name}/go.mod"]})
    record = (
        f"{module} {version} {sums(files)}\n{module} {version}/go.mod {described}\n"
    ).encode()
    leaf = hashlib.sha256(b"\0" + record).digest()
    tree = f"go.sum database tree\n1\n{base64.b64encode(leaf).decode()}\n".encode()
    private = ed25519.Ed25519PrivateKey.generate()
    public = b"\1" + private.public_key().public_bytes_raw()
    number = hashlib.sha256(CHECKSUMS.encode() + b"\n" + public).digest()[:4]
    signature = base64.b64encode(number + private.sign(tree)).decode()
    signed = tree + f"\n\u2014 {CHECKSUMS} {signature}\n".encode()
    return f"{CHECKSUMS}+{number.hex()}+{base64.b64encode(public).decode()}", {
        "/latest": signed,
        f"/lookup/{name}": b"0\n" + record + b"\n" + signed,
        "/tile/8/0/000.p/1": leaf,
    }


@pytest.mark.invariant("INV-COD-60")
@pytest.mark.skipif(GO_PROGRAM is None, reason="a real go is needed")
def test_a_real_go_gets_a_module_through_the_proxy(proxy, upstream, tmp_path):
    """With go's own settings, as a session has them, except the key of the checksum database: go
    holds the module against its sums, which it asks the mirror for first."""
    name = f"{HELD_MODULE}@v1.2.3"
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr(f"{name}/go.mod", f"module {HELD_MODULE}\n")
        archive.writestr(f"{name}/m.go", "package module\n")
    upstream.modules = {
        name: {
            "info": b'{"Version":"v1.2.3","Time":"2026-01-01T00:00:00Z"}',
            "mod": f"module {HELD_MODULE}\n".encode(),
            "zip": packed.getvalue(),
        }
    }
    database, upstream.sums = signed_sums(name, packed.getvalue())
    session = proxy.open(GO_LISTED)
    relay = Relay(proxy.directory(session) / "egress.sock")
    try:
        done = subprocess.run(  # nosec B603 - a real go, fixed arguments
            [GO_PROGRAM, "mod", "download", "-json", name],
            cwd=tmp_path,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(tmp_path),
                "GOPATH": str(tmp_path / "go"),
                "GOFLAGS": "-modcacherw",
                "GOSUMDB": database,
                "GOTOOLCHAIN": "local",
                "HTTPS_PROXY": f"http://127.0.0.1:{relay.port}",
                "SSL_CERT_FILE": str(proxy.directory(session) / "ca.pem"),
            },
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    finally:
        relay.close()
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["Version"] == "v1.2.3"
    paths = {
        host: {seen.path for seen in upstream.seen if seen.headers["host"] == host}
        for host in GO_HOSTS
    }
    assert {path.partition("/@v/")[0] for path in paths[MIRROR]} == {
        "/cached-only/" + HELD_MODULE
    }
    assert paths[CHECKSUMS] >= {f"/lookup/{name}", "/tile/8/0/000.p/1"}, "held against"
    assert {seen.headers["user-agent"] for seen in upstream.seen} <= {
        "Go-http-client",
        "GoCommand",
    }
    assert upstream.asked_elsewhere == []


# --- a real git --------------------------------------------------------------------------------------


class Relay:
    """The guest's relay: plain TCP on loopback to the session's socket, deciding nothing."""

    def __init__(self, socket_path: Path):
        self.socket_path = str(socket_path)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            guest = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            guest.connect(self.socket_path)
            for source, sink in ((client, guest), (guest, client)):
                threading.Thread(
                    target=self._pump, args=(source, sink), daemon=True
                ).start()

    @staticmethod
    def _pump(source: socket.socket, sink: socket.socket) -> None:
        try:
            while data := source.recv(65_536):
                sink.sendall(data)
            sink.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def close(self) -> None:
        self.listener.close()


def run_git(*arguments: str, cwd: Path | None = None, stdin=None, **environ) -> str:
    done = subprocess.run(  # nosec B603 - a real git, fixed arguments
        [GIT_PROGRAM, *arguments],
        cwd=cwd,
        stdin=stdin,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": tempfile.gettempdir(),
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Coding agent",
            "GIT_AUTHOR_EMAIL": "agent@example.invalid",
            "GIT_COMMITTER_NAME": "Coding agent",
            "GIT_COMMITTER_EMAIL": "agent@example.invalid",
            **environ,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, f"git {' '.join(arguments)}:\n{done.stderr}"
    return done.stdout.strip()


@pytest.fixture
def hosted(upstream, tmp_path) -> Path:
    """A repository of a listed host, and the working copy that adds commits to it."""
    upstream.repositories = tmp_path / "host"
    bare = upstream.repositories / GIT[1:]
    work = tmp_path / "work"
    run_git("init", "--quiet", "--bare", "--initial-branch=main", str(bare))
    for setting in ("allowFilter", "allowAnySHA1InWant"):
        run_git("config", f"uploadpack.{setting}", "true", cwd=bare)
    run_git("init", "--quiet", "--initial-branch=main", str(work))
    run_git("remote", "add", "host", str(bare), cwd=work)
    commit(work, "first", 3)
    return work


def commit(work: Path, name: str, number: int) -> None:
    for index in range(number):
        (work / f"{name}-{index}.txt").write_text(f"{name} {index}\n")
        run_git("add", ".", cwd=work)
        run_git("commit", "--quiet", "-m", f"{name} {index}", cwd=work)
    run_git("push", "--quiet", "host", "main", cwd=work)


@needs_git
@pytest.mark.invariant("INV-COD-16")
@pytest.mark.parametrize("version", ["0", "2"])
def test_a_real_git_clones_and_fetches_through_the_proxy(
    proxy, upstream, hosted, tmp_path, version
):
    """Whole, shallow and partial clones, a fetch with a long negotiation (which git compresses)
    and one that git sends in pieces after it has asked whether it may."""
    session = proxy.open()
    relay = Relay(proxy.directory(session) / "egress.sock")
    environ = {
        "HTTPS_PROXY": f"http://127.0.0.1:{relay.port}",
        "GIT_SSL_CAINFO": str(proxy.directory(session) / "ca.pem"),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "protocol.version",
        "GIT_CONFIG_VALUE_0": version,
    }
    source = "https://github.com" + GIT
    try:
        listed = run_git("ls-remote", source, "refs/heads/main", **environ)
        assert listed.split()[0] == run_git("rev-parse", "main", cwd=hosted)
        for name, options in (
            ("whole", ()),
            ("shallow", ("--depth", "1")),
            ("partial", ("--filter=blob:none",)),
        ):
            clone = tmp_path / name
            run_git("clone", "--quiet", *options, source, str(clone), **environ)
            assert (clone / "first-2.txt").read_text() == "first 2\n"
        run_git("fetch", "--quiet", "--unshallow", cwd=tmp_path / "shallow", **environ)
        assert run_git("rev-list", "--count", "HEAD", cwd=tmp_path / "shallow") == "3"
        # Thousands of commits of the clone's own, which git tells the host about, more at a
        # time as it finds none that the host has.
        clone = tmp_path / "whole"
        start = run_git("rev-parse", "HEAD", cwd=clone)
        (tmp_path / "own").write_text(
            "".join(
                f"commit refs/heads/main\ncommitter a <a@example.invalid> {when} +0000\n"
                "data 0\n" + (f"from {start}\n" if when == 2_000_000_000 else "")
                for when in range(2_000_000_000, 2_000_005_000)
            )
        )
        with open(tmp_path / "own", "rb") as stream:
            run_git("fast-import", "--quiet", cwd=clone, stdin=stream)
        for name, options in (
            ("second", ()),
            ("third", ("-c", "http.postBuffer=66000")),
        ):
            commit(hosted, name, 1)
            run_git(*options, "fetch", "--quiet", "origin", cwd=clone, **environ)
            fetched = run_git("rev-parse", "origin/main", cwd=clone)
            assert fetched == run_git("rev-parse", "main", cwd=hosted)
    finally:
        relay.close()
    posts = [seen for seen in upstream.seen if seen.method == "POST"]
    assert any(seen.headers.get("content-encoding") == "gzip" for seen in posts)
    # What git asks before it sends more than its buffer holds, and what it sends then.
    asked = [index for index, seen in enumerate(posts) if seen.body == b"0000"]
    assert max(len(posts[index + 1].body) for index in asked) > 66_000
    protocols = {seen.headers.get("git-protocol") for seen in posts}
    assert ("version=2" in protocols) == (version == "2")
    closed = proxy.command({"op": "close", "session": session})
    assert closed["refused"] == 0 and closed["requests"] == len(upstream.seen)


@pytest.mark.invariant("INV-COD-16")
def test_the_work_on_a_requests_headers_grows_with_their_number_and_no_faster(
    proxy, upstream, monkeypatch
):
    """The guest writes the head, thousands of headers if it wants to, and one event loop serves
    every session: what the head's ``Connection`` names is read once, not for each header.
    """
    read = proxy_module._connection_tokens
    reads: list = []

    def counted(headers):
        reads.append(len(headers))
        return read(headers)

    monkeypatch.setattr(proxy_module, "_connection_tokens", counted)
    extra = [("Accept", f"dropped/{number}") for number in range(500)]
    named = ", ".join(f"X-Hop-{number}" for number in range(500)) + ", Accept"
    session = proxy.open()
    got = fetch(
        proxy,
        session,
        headers=[
            ("Host", "pypi.org"),
            ("Connection", named),
            *extra,
            ("Accept-Encoding", "gzip"),
        ],
    )
    assert got.status == 200
    (seen,) = upstream.seen
    assert seen.headers == {"host": "pypi.org", "accept-encoding": "gzip"}
    assert reads == [503]


# =================================================================================================
# INV-COD-17  Bounds, the log and the session's totals
# =================================================================================================


@pytest.mark.invariant("INV-COD-17")
def test_requests_over_the_rate_are_refused_and_logged_once_a_second(
    start_proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    proxy = start_proxy(EgressBounds(requests_per_minute=4))
    session = proxy.open()
    # A tunnel's CONNECT counts as a request, like each request in it and a refused one.
    assert fetch(proxy, session).status == 200  # 2 of 4
    assert fetch(proxy, session, "example.org").status == 403  # 3 of 4
    tunnel = Tunnel(proxy, session, "pypi.org:443")  # 4 of 4
    over = tunnel.request()
    tunnel.close()
    assert (over.status, over.text) == (429, TEXT[rules.TOO_MANY])
    for _ in range(5):
        answer = Tunnel(proxy, session, "pypi.org:443").connect
        assert (answer.status, answer.text) == (429, TEXT[rules.TOO_MANY])
    assert len(upstream.seen) == 1
    throttled = [
        line for line in request_lines(caplog) if line["outcome"] == rules.TOO_MANY
    ]
    assert 1 <= len(throttled) <= 2, throttled  # one line a second, with its count


@pytest.mark.invariant("INV-COD-17")
def test_open_connections_are_bounded(start_proxy, upstream):
    proxy = start_proxy(EgressBounds(max_connections=1))
    session = proxy.open()
    held = Tunnel(proxy, session, "pypi.org:443")
    assert held.connect.status == 200
    refused = Tunnel(proxy, session, "pypi.org:443").connect
    assert (refused.status, refused.text) == (429, TEXT[rules.TOO_MANY])
    assert held.request().status == 200
    held.close()


@pytest.mark.invariant("INV-COD-17")
def test_bytes_in_are_bounded_during_and_after_a_download(start_proxy, upstream):
    proxy = start_proxy(EgressBounds(bytes_in=200_000))
    session = proxy.open()
    assert fetch(proxy, session, path="/big/150000").status == 200
    cut = fetch(proxy, session, path="/big/150000")
    assert len(cut.body) < 150_000  # cut while it ran
    spent = fetch(proxy, session, path="/simple/")
    assert (spent.status, spent.text) == (403, TEXT[rules.BUDGET])
    totals = proxy.command({"op": "close", "session": session})
    assert 200_000 < totals["bytes_in"] < 200_000 + 70_000


@pytest.mark.invariant("INV-COD-17")
def test_bytes_out_are_bounded_before_they_are_sent(start_proxy, upstream):
    proxy = start_proxy(EgressBounds(bytes_out=3_000))
    session = proxy.open()
    assert discover(proxy, session).status == 200
    body = pkt("want " + "y" * 1_491)
    assert negotiate(proxy, session, body=body).status == 200
    # The tunnel is cut, nothing more is sent.
    assert negotiate(proxy, session, body=body).status == 0
    assert [len(seen.body) for seen in upstream.seen] == [0, 1_500]
    closed = proxy.command({"op": "close", "session": session})
    assert 1_500 < closed["bytes_out"] <= 3_000 and closed["refused"] == 1


@pytest.mark.invariant("INV-COD-17")
def test_a_request_is_bounded_in_time(start_proxy, upstream):
    proxy = start_proxy(EgressBounds(request_seconds=1))
    session = proxy.open()
    started = time.monotonic()
    answer = fetch(proxy, session, path="/slow/4")
    assert answer.status == 0 and time.monotonic() - started < 3.5


@pytest.mark.invariant("INV-COD-17")
def test_log_lines_name_the_host_and_never_a_path_a_query_a_header_or_a_body(
    proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    session = proxy.open()
    tunnel = Tunnel(proxy, session, "github.com:443")
    tunnel.request(
        "GET",
        f"/simple/{PATH_CANARY}/?q={QUERY_CANARY}",
        [
            ("Host", "github.com"),
            ("User-Agent", HEADER_CANARY),
            ("Cookie", HEADER_CANARY),
        ],
    )
    offered = f"/{PATH_CANARY}.git"
    tunnel.request("GET", offered + DISCOVERY)
    tunnel.request(
        "POST",
        offered + FETCH,
        [("Host", "github.com"), ("Content-Type", NEGOTIATION)],
        pkt("want " + BODY_CANARY),
    )
    tunnel.request("POST", f"/{PATH_CANARY}?{QUERY_CANARY}", None, BODY_CANARY.encode())
    tunnel.close()
    # A tunnel's target is shown only when it is a host name: never what follows it.
    named = Tunnel(proxy, session, f"pypi.org/{PATH_CANARY}?{QUERY_CANARY}:443")
    named.close()
    assert named.connect.status == 403
    fetch(proxy, session, path="/simple/", headers=[("Host", "pypi.org"),
                                                     ("Authorization", HEADER_CANARY)])  # fmt: skip
    closed = proxy.command({"op": "close", "session": session})
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for canary in CANARIES:
        assert canary not in logged, canary
    lines = request_lines(caplog)
    assert [(line["method"], line["status"]) for line in lines] == [
        ("GET", 200),
        ("GET", 200),
        ("POST", 200),
        ("POST", 403),
        ("CONNECT", 403),
        ("GET", 403),
    ]
    assert {line["host"] for line in lines} == {
        "github.com",
        "pypi.org",
        "(not a host name)",
    }
    assert {line["owner"] for line in lines} == {OWNER_HASH}
    assert OWNER not in logged
    assert {line["session"] for line in lines} == {session}
    for line in lines:
        assert set(line) <= {
            "event", "session", "owner", "host", "method", "status", "outcome",
            "bytes_in", "bytes_out", "duration_ms", "count",
        }  # fmt: skip
    assert [line["outcome"] for line in lines] == [
        "forwarded",
        "forwarded",
        "forwarded",
        rules.NOT_DOWNLOAD,
        rules.NOT_LISTED,
        rules.CREDENTIAL,
    ]
    assert closed["requests"] == len(lines) and closed["refused"] == 3
    assert closed["bytes_in"] > 0 and closed["bytes_out"] > len(BODY_CANARY)


@pytest.mark.invariant("INV-COD-17")
def test_a_terminal_result_names_the_refused_hosts_and_the_session_its_totals(
    proxy, upstream
):
    session = proxy.open()
    for host in ("example.org", "example.org", "example.net", "private.example"):
        fetch(proxy, session, host)
    fetch(proxy, session, method="POST", path="/legacy/", headers=None, body=b"x")
    taken = proxy.command({"op": "take", "session": session})
    assert taken["fact"] == (
        "[network: 5 requests refused: example.org (not on the allow-list), "
        "example.net (not on the allow-list), private.example (destination not permitted), "
        "pypi.org (not a download)]"
    )
    assert taken["refused_hosts"] == [
        "example.org",
        "example.net",
        "private.example",
        "pypi.org",
    ]
    # The fact covers the requests since the last call only.
    assert proxy.command({"op": "take", "session": session})["fact"] == ""
    for index in range(7):
        fetch(proxy, session, f"host{index}.example")
    taken = proxy.command({"op": "take", "session": session})
    assert taken["fact"].endswith(", and others]") and len(taken["refused_hosts"]) == 5


# =================================================================================================
# INV-COD-14  Network only when the Run, the operator and the owner allow it, only through the
#             session's own socket, and none once the session or the proxy ends
# =================================================================================================

ON = {"CODING_EGRESS_ENABLED": "true", "CODING_EGRESS_OWNERS": OWNER}
DECLARED = [
    {
        "type": "coding",
        "mode": "build",
        "network": "allowlist",
        "allowed_hosts": ["docs.example.net"],
    }
]


@pytest.mark.invariant("INV-COD-14")
@pytest.mark.parametrize(
    "environ,owner,refused",
    [
        ({}, OWNER, True),  # the switch is off by default
        ({"CODING_EGRESS_ENABLED": "false", "CODING_EGRESS_OWNERS": "*"}, OWNER, True),
        (
            {"CODING_EGRESS_ENABLED": "true"},
            OWNER,
            True,
        ),  # no owner is permitted by default
        (ON, "owner_other", True),
        ({**ON, "CODING_EGRESS_DENIED_OWNERS": OWNER}, OWNER, True),
        (
            {
                "CODING_EGRESS_ENABLED": "true",
                "CODING_EGRESS_OWNERS": "*",
                "CODING_EGRESS_DENIED_OWNERS": OWNER,
            },
            OWNER,
            True,
        ),  # fmt: skip
        ({"CODING_EGRESS_ENABLED": "maybe", "CODING_EGRESS_OWNERS": "*"}, OWNER, True),
        (ON, OWNER, False),
        ({"CODING_EGRESS_ENABLED": "true", "CODING_EGRESS_OWNERS": "*"}, OWNER, False),
    ],
)
def test_a_declaration_asks_for_network_only_where_the_operator_permits_its_owner(
    environ, owner, refused
):
    refusal = coding_tool.declaration_refusal(
        DECLARED, agent_mode=True, environ=environ, owner_id=owner
    )
    assert (refusal == egress_policy.TEXT_NETWORK) is refused, refusal
    assert refusal in (None, egress_policy.TEXT_NETWORK)
    # The session's policy is computed again at every admission, as the settings are now.
    coding = {"mode": "build", "environment": "standard", **DECLARED[0]}
    policy = coding_tool.egress(coding, owner, environ)
    if refused:
        assert policy == {"network": "none"}
    else:
        assert (
            policy["network"] == "allowlist" and "docs.example.net" in policy["hosts"]
        )
        assert set(egress_hosts.DEFAULT_HOSTS) <= set(policy["hosts"])
    # A declaration without network never gets any.
    assert coding_tool.egress(
        {"mode": "build", "environment": "standard"}, owner, environ
    ) == {"network": "none"}


class RecordingRuntime:
    """Starts nothing: it records each launch request and fails it, as a runtime may."""

    def __init__(self):
        self.requests = []

    async def launch_session(self, request):
        self.requests.append(request)
        from sandbox.services.isolation import IsolationError

        raise IsolationError("recorded")


def _coding_service(tmp_path: Path, run_dir: Path):
    from sandbox.services.coding.egress import EgressClient
    from sandbox.services.coding.environments import CodingEnvironment
    from sandbox.services.coding.service import CodingService
    from sandbox.services.coding.settings import coding_settings_from_env

    root = tmp_path / "root"
    (root / "run" / "egress").mkdir(parents=True)
    (root / "workspace").mkdir()
    environment = CodingEnvironment(
        name="standard",
        root=str(root),
        workspace_path="/workspace",
        shell="/bin/bash",
        python="/usr/bin/python3",
    )
    settings = coding_settings_from_env({"CODING_WORKSPACE_ROOT": str(tmp_path / "ws")})
    runtime = RecordingRuntime()
    service = CodingService(
        settings=settings,
        environments={"standard": environment},
        runtime=runtime,
        egress=EgressClient(str(run_dir)),
    )
    return service, runtime


def _admission(hosts=(), socket="", network=None):
    from sandbox.services.coding.service import CallAdmission

    return CallAdmission(
        owner_id=OWNER,
        thread_id="thread_egress",
        run_id="run_egress",
        attempt_id="ep_egress",
        action_id="act_egress",
        mode="build",
        environment="standard",
        network=network or ("allowlist" if hosts else "none"),
        hosts=tuple(hosts),
        egress_socket=socket or ("a" * 32 if hosts else ""),
    )


@pytest.mark.invariant("INV-COD-14")
def test_a_session_gets_its_own_socket_only_when_its_admission_gives_it_network(
    proxy, tmp_path
):
    from sandbox.services.coding.session import guest_environment, helper_config
    from sandbox.services.isolation.gvisor import build_session_spec

    service, runtime = _coding_service(tmp_path, proxy.run_dir)

    async def call(admission):
        return await service.call(admission, "terminal", {"command": "true"})

    asyncio.run(call(_admission()))
    # The socket that Core opened for the attempt, which the admission names (T059); a name
    # whose socket is gone, a name that is a path, or an admission that Core could not give a
    # socket, gets none.
    opened = proxy.open(hosts=("pypi.org",))
    asyncio.run(call(_admission(("pypi.org",), socket="0" * 32)))
    asyncio.run(call(_admission(("pypi.org",), socket="..")))
    asyncio.run(call(_admission(network="unavailable")))
    asyncio.run(call(_admission(("pypi.org",), socket=opened)))
    without, gone, path, unavailable, with_network = runtime.requests
    assert gone.egress_dir is None and unavailable.egress_dir is None
    assert path.egress_dir is None and "HTTPS_PROXY" not in path.env
    # Without network: no socket, no proxy settings, nothing asked of the proxy.
    assert without.egress_dir is None
    assert not {name for name in without.env if "proxy" in name.lower()}
    # With network: the session's own directory alone, never the run directory or the control
    # socket; the proxy session was closed again when the launch failed.
    egress_dir = Path(with_network.egress_dir)
    assert egress_dir == proxy.run_dir / "sessions" / opened
    assert with_network.env["HTTPS_PROXY"] == "http://127.0.0.1:3128"
    assert with_network.env["SSL_CERT_FILE"] == "/run/egress/ca.pem"
    assert not egress_dir.exists() and proxy.proxy.sessions == {}

    for request, mounted in ((without, False), (with_network, True)):
        spec = build_session_spec(request=request)
        mounts = [m for m in spec["mounts"] if m["destination"] == "/run/egress"]
        if not mounted:
            assert mounts == []
            continue
        [mount] = mounts
        assert mount["source"] == str(egress_dir)
        assert {"ro", "nosuid", "nodev", "noexec"} <= set(mount["options"])
    # The guest never has a network namespace of its own with an interface: still loopback only.
    environment = service.environments["standard"]
    assert "relay" not in helper_config(environment, service.settings, "build")
    assert helper_config(environment, service.settings, "build", network=True)[
        "relay"
    ] == {
        "port": 3128,
        "socket": "/run/egress/egress.sock",
    }
    assert "HTTPS_PROXY" not in guest_environment(environment)


@pytest.mark.invariant("INV-COD-14")
def test_runsc_keeps_its_network_off_and_opens_host_sockets_only_for_network(tmp_path):
    from sandbox.services.isolation.gvisor import GVisorSettings, runsc_command

    settings = GVisorSettings(runsc="/usr/local/bin/runsc", state_dir=str(tmp_path))
    arguments = {"bundle": "bundle", "container_id": "id", "rootless": True}
    base = runsc_command(settings, **arguments)
    shared = runsc_command(settings, **arguments, host_uds=True)
    assert "--network=none" in base and "--network=none" in shared
    assert not [flag for flag in base if flag.startswith("--host-uds")]
    assert [flag for flag in shared if flag.startswith("--host-uds")] == [
        "--host-uds=open"
    ]
    assert not [
        flag
        for flag in shared
        if flag.startswith("--network=") and flag != "--network=none"
    ]


@pytest.mark.invariant("INV-COD-14")
def test_a_session_whose_network_changes_is_closed_before_its_call_runs(
    tmp_path, monkeypatch
):
    # A session never keeps more network than its current admission gives: the operator's switch,
    # owner gates and deny list are read again at each admission.
    from sandbox.services.coding.service import egress_policy as policy_of
    from sandbox.services.coding.session import CodingSession

    service, _runtime = _coding_service(tmp_path, tmp_path / "no-proxy")
    opened, closed = [], []

    async def open_session(admission, environment):
        session = CodingSession(
            owner_id=admission.owner_id,
            thread_id=admission.thread_id,
            run_id=admission.run_id,
            attempt_id=admission.attempt_id,
            mode=admission.mode,
            environment=environment.name,
            workspace_dir=str(tmp_path),
            launched=SimpleNamespaceLike(
                process=SimpleNamespaceLike(returncode=None), accounting_pid=None
            ),
            channel=None,
            policy=policy_of(admission),
        )
        opened.append(session.policy)
        return session

    async def close(session, reason):
        session.closed_reason = reason
        closed.append((session.policy, reason))
        service.sessions.pop((session.owner_id, session.thread_id), None)

    async def run(session, tool, request, operation, on_output):
        return {"outcome": "ok", "text": "", "operation": operation}

    monkeypatch.setattr(service, "_open", open_session)
    monkeypatch.setattr(service, "close", close)
    monkeypatch.setattr(service, "_run", run)

    async def calls():
        for admission in (
            _admission(),
            _admission(),
            _admission(("pypi.org",)),
            _admission(("pypi.org",)),
            _admission(("pypi.org", "github.com")),
            # Core replaced the attempt's socket (the proxy started again): a new socket
            _admission(("pypi.org", "github.com"), socket="b" * 32),
            _admission(network="unavailable"),
            _admission(),
        ):
            await service.call(admission, "terminal", {"command": "true"})

    asyncio.run(calls())
    none, one, two, replaced, unavailable = (
        ("none", ()),
        ("allowlist", ("pypi.org",), "a" * 32),
        ("allowlist", ("pypi.org", "github.com"), "a" * 32),
        ("allowlist", ("pypi.org", "github.com"), "b" * 32),
        ("unavailable", ()),
    )
    assert opened == [none, one, two, replaced, unavailable, none]
    assert closed == [
        (none, "network_changed"),
        (one, "network_changed"),
        (two, "network_changed"),
        (replaced, "network_changed"),
        (unavailable, "network_changed"),
    ]


@pytest.mark.invariant("INV-COD-14")
def test_a_session_has_no_network_once_it_or_the_proxy_ends(proxy, upstream):
    session = proxy.open()
    held = Tunnel(proxy, session, "pypi.org:443")
    assert held.request().status == 200
    totals = proxy.command({"op": "close", "session": session})
    assert totals["requests"] == 1 and totals["refused"] == 0
    # The live tunnel is cut, the socket and its directory are gone, the id is unknown.
    assert held.request().status == 0
    assert not proxy.directory(session).exists()
    assert proxy.command({"op": "take", "session": session}) == {
        "ok": False,
        "error": "unknown",
    }
    other = proxy.open()
    proxy.run(proxy.proxy.stop())
    assert not proxy.directory(other).exists()
    assert not (proxy.run_dir / "control.sock").exists()
    assert not (proxy.control_dir / "control.sock").exists()


@pytest.mark.invariant("INV-COD-14")
def test_the_proxy_puts_its_rules_in_place_and_gives_up_root_before_it_serves(
    pki, tmp_path, monkeypatch
):
    from src.api.entities_api.egress import __main__ as entry

    cert, key = tmp_path / "ca.pem", tmp_path / "ca.key"
    cert.write_bytes(pki.egress[0])
    key.write_bytes(pki.egress[1])
    environ = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_RUN_DIR": str(tmp_path / "run"),
        "CODING_EGRESS_CA_CERT_FILE": str(cert),
        "CODING_EGRESS_CA_KEY_FILE": str(key),
    }
    done: list[str] = []
    given: dict = {}

    def step(name):
        def record(*_args, **kwargs):
            done.append(name)
            if "exceptions" in kwargs:
                given[name] = kwargs["exceptions"]

        return record

    async def serve(_settings, _ca, private_ca=b""):
        done.append("serve")
        given["private_ca"] = private_ca

    async def stopped():
        return None

    monkeypatch.setattr(
        entry, "proxy_settings_from_env", lambda _env: proxy_settings_from_env(environ)
    )
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0)
    for name in ("install", "verify", "prepare_run_dir", "drop_privileges"):
        monkeypatch.setattr(entry, name, step(name))
    monkeypatch.setattr(entry, "serve", serve)
    monkeypatch.setattr(entry, "_wait_for_stop", stopped)
    assert entry.main() == 0
    # Both of its sockets' volumes, the sessions' and Core's control socket's, are given to
    # its unprivileged user before it gives root up.
    assert done == [
        "install",
        "verify",
        "prepare_run_dir",
        "prepare_run_dir",
        "drop_privileges",
        "serve",
    ]
    # Without private origins, the rules make no exception (T058).
    assert given == {"install": (), "verify": (), "private_ca": b""}

    # Rules that are not in place: it never gives its sockets to anyone and never serves.
    def not_in_place(*_args, **_kwargs):
        raise wall.WallError("rules")

    done.clear()
    monkeypatch.setattr(entry, "verify", not_in_place)
    assert entry.main() == 2 and done == ["install"]
    # Not root: it cannot put its rules in place, so it does not start.
    done.clear()
    monkeypatch.setattr(entry.os, "geteuid", lambda: 65534)
    assert entry.main() == 2 and done == []
    # Network off: nothing is served and no rule is needed.
    environ["CODING_EGRESS_ENABLED"] = "false"
    assert entry.main() == 0 and done == []


@pytest.mark.invariant("INV-COD-15")
def test_the_proxy_excepts_exactly_its_private_origins_networks_and_reads_their_ca_as_root(
    pki, operator_pki, tmp_path, monkeypatch
):
    # T058: the rules let through exactly the networks of the operator's private origins, and the
    # operator's CA for them is read while the proxy is still root; a CA file that it cannot use
    # stops it before any rule is written, so no session has network.
    from src.api.entities_api.egress import __main__ as entry

    cert, key = tmp_path / "ca.pem", tmp_path / "ca.key"
    cert.write_bytes(pki.egress[0])
    key.write_bytes(pki.egress[1])
    operator_ca = tmp_path / "operator-ca.pem"
    operator_ca.write_bytes(operator_pki.root)
    environ = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_RUN_DIR": str(tmp_path / "run"),
        "CODING_EGRESS_CA_CERT_FILE": str(cert),
        "CODING_EGRESS_CA_KEY_FILE": str(key),
        "CODING_EGRESS_PRIVATE_ORIGINS": PRIVATE_SETTING,
        "CODING_EGRESS_PRIVATE_CA_FILE": str(operator_ca),
    }
    done: list = []

    def step(name):
        def record(*_args, **kwargs):
            done.append((name, kwargs.get("exceptions")))

        return record

    async def serve(settings, _ca, private_ca=b""):
        done.append(("serve", settings.private, private_ca))

    async def stopped():
        return None

    deployed_serve = entry.serve
    monkeypatch.setattr(
        entry, "proxy_settings_from_env", lambda _env: proxy_settings_from_env(environ)
    )
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0)
    for name in ("install", "verify", "prepare_run_dir", "drop_privileges"):
        monkeypatch.setattr(entry, name, step(name))
    monkeypatch.setattr(entry, "serve", serve)
    monkeypatch.setattr(entry, "_wait_for_stop", stopped)
    assert entry.main() == 0
    networks = ("10.20.0.0/24", "172.20.5.16/28", "fd12:3456::/64")
    assert done[:2] == [("install", networks), ("verify", networks)]
    assert done[-1] == (
        "serve",
        parse_private_origins(PRIVATE_SETTING),
        operator_pki.root,
    )
    for content in (
        b"",
        b"not a certificate",
        pki.egress[1],  # a key, no certificate
        b"-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n",
        operator_pki.root + b"#" * (1024 * 1024),
    ):
        operator_ca.write_bytes(content)
        done.clear()
        assert entry.main() == 2 and done == [], content[:40]
    operator_ca.unlink()
    assert entry.main() == 2 and done == []
    assert entry.read_private_ca("") == b""
    for path, text in (
        (operator_ca, "CODING_EGRESS_PRIVATE_CA_FILE cannot be read."),
        (cert.parent, "CODING_EGRESS_PRIVATE_CA_FILE cannot be read."),
        (key, "CODING_EGRESS_PRIVATE_CA_FILE is not a PEM file of CA certificates."),
    ):
        with pytest.raises(CAError) as raised:
            entry.read_private_ca(str(path))
        assert str(raised.value) == text
    # serve() builds the deployment's proxy with the private origins, and with a TLS context
    # that trusts the operator's CA beside the public roots only when the operator gave one.
    made: dict = {}

    class Recorded:
        def __init__(self, **options):
            made.update(options)

        async def start(self):
            return None

        async def stop(self):
            return None

    monkeypatch.setattr(entry, "EgressProxy", Recorded)
    settings = proxy_settings_from_env(environ)
    asyncio.run(deployed_serve(settings, EgressCA(*pki.egress), operator_pki.root))
    assert made["private"] == parse_private_origins(PRIVATE_SETTING)
    public = destinations.upstream_context().cert_store_stats()["x509_ca"]
    assert made["private_upstream"].cert_store_stats()["x509_ca"] == public + 1
    made.clear()
    asyncio.run(deployed_serve(settings, EgressCA(*pki.egress)))
    assert made["private"] == settings.private and made["private_upstream"] is None


@pytest.mark.invariant("INV-COD-14")
def test_the_proxy_answers_its_control_sockets_only_with_valid_requests(proxy):
    # The sandbox service's socket never opens a session's socket, however it is asked (T059).
    for request in (
        {"op": "open", "session": "0" * 32, "owner": OWNER_HASH, "hosts": ["pypi.org"]},
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
        },
        {"op": "close_key", "key": attempt_key()},
        {"op": "forward", "session": "0" * 32},
    ):
        assert proxy.command(request) == {"ok": False, "error": "op"}, request
    for op in ("take", "close"):
        assert proxy.command({"op": op, "session": "../x"}) == {
            "ok": False,
            "error": "session",
        }
    # The same on the socket itself, in the volume that the sandbox mounts, with its own client:
    # it answers, and opens nothing for hosts that the sandbox's container names.
    from sandbox.services.coding.egress import EgressClient

    client = EgressClient(str(proxy.run_dir))
    assert asyncio.run(client.ask({"op": "status"})) == {"ok": True, "sessions": 0}
    for request in (
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
        },
        {"op": "open", "session": "0" * 32, "owner": OWNER_HASH, "hosts": ["pypi.org"]},
    ):
        assert asyncio.run(client.ask(request)) is None, request
    assert proxy.proxy.sessions == {}
    assert sorted(path.name for path in proxy.run_dir.iterdir()) == [
        "control.sock",
        "sessions",
    ]
    # Core's socket opens one only for a valid key, owner and list.
    bad = (
        {"op": "open", "key": "../x", "owner": OWNER_HASH, "hosts": ["pypi.org"]},
        {"op": "open", "key": "0" * 32, "owner": OWNER_HASH, "hosts": ["pypi.org"]},
        {"op": "open", "key": attempt_key(), "owner": OWNER, "hosts": ["pypi.org"]},
        {"op": "open", "key": attempt_key(), "owner": OWNER_HASH, "hosts": []},
        {"op": "open", "key": attempt_key(), "owner": OWNER_HASH, "hosts": ["1.1.1.1"]},
        {"op": "open", "key": attempt_key(), "owner": OWNER_HASH, "hosts": ["*"]},
        # The hosts that Core marked as the operator's private origins (T058): a list of exact
        # names that the list itself holds, each once.
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
            "private": "pypi.org",
        },
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
            "private": ["github.com"],
        },
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
            "private": ["pypi.org", "pypi.org"],
        },
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org", "*.example.org"],
            "private": ["*.example.org"],
        },
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
            "private": [None],
        },
        {"op": "close_key", "key": "x"},
        {"op": "close_prefix", "prefix": "0" * 33},
        {"op": "take", "session": "0" * 32},
    )
    for request in bad:
        assert proxy.core(request)["ok"] is False, request
    assert proxy.proxy.sessions == {}


@pytest.mark.invariant("INV-COD-14")
def test_only_core_opens_a_sessions_socket_for_the_hosts_of_its_admission(
    proxy, tmp_path, monkeypatch
):
    # Core opens an attempt's socket after the admission's transaction, for exactly the hosts
    # of the admission's EgressPolicy; the sandbox service only mounts the socket that the
    # answer names (T059).
    from src.api.entities_api.services import coding_egress

    environ = {"CODING_EGRESS_CONTROL_DIR": str(proxy.control_dir)}

    def admit(policy, attempt="ep_1", **overrides):
        return coding_egress.session_egress(
            policy,
            owner_id=OWNER,
            run_id="run_1",
            attempt_id=attempt,
            environ=overrides.get("environ", environ),
        )

    listed = {"network": "allowlist", "hosts": ["pypi.org"]}
    first = admit(listed)
    assert first["network"] == "allowlist" and first["hosts"] == ["pypi.org"]
    session = proxy.proxy.sessions[first["socket"]]
    assert session.listed == ("pypi.org",) and session.owner == OWNER_HASH
    assert proxy.directory(first["socket"]).is_dir()
    # The same list at the next call keeps the attempt's socket.
    assert admit(listed) == first
    # Another list replaces it: the older socket and its directory are gone.
    wider = admit({"network": "allowlist", "hosts": ["pypi.org", "github.com"]})
    assert wider["socket"] != first["socket"]
    assert not proxy.directory(first["socket"]).exists()
    assert list(proxy.proxy.sessions) == [wider["socket"]]
    assert proxy.proxy.sessions[wider["socket"]].listed == ("pypi.org", "github.com")
    # Another attempt of the Run has a socket of its own.
    other = admit(listed, attempt="ep_2")
    assert other["socket"] not in (first["socket"], wider["socket"])
    # Network off at the next admission: the attempt's socket closes.
    assert admit({"network": "none"}) == {"network": "none"}
    assert list(proxy.proxy.sessions) == [other["socket"]]
    # Without a proxy, or with a setting that is not a path, a session gets no network.
    for missing in ({"CODING_EGRESS_CONTROL_DIR": str(tmp_path)},
                    {"CODING_EGRESS_CONTROL_DIR": "relative/dir"}):  # fmt: skip
        assert admit(listed, environ=missing) == {"network": "unavailable"}
    # The sandbox service takes the socket by the name that Core's answer gives, never a path,
    # and has no network when the answer names none.
    from sandbox.services.core_artifacts import _egress_policy

    assert _egress_policy({**first, "hosts": ["pypi.org"]}) == {
        "network": "allowlist",
        "hosts": ("pypi.org",),
        "egress_socket": first["socket"],
    }
    for name in (None, "", "..", "../" + "0" * 29, "0" * 31, first["socket"] + "/"):
        assert _egress_policy({**listed, "socket": name}) == {
            "network": "unavailable",
            "hosts": (),
        }, name
    assert _egress_policy({"network": "unavailable"})["network"] == "unavailable"
    assert _egress_policy({"network": "none"})["network"] == "none"
    # The end of an attempt, and the end of the whole Run, close their sockets.
    monkeypatch.setenv("CODING_EGRESS_CONTROL_DIR", str(proxy.control_dir))
    again = admit(listed, attempt="ep_3")
    coding_egress.close_attempt("run_1", "ep_3")
    assert again["socket"] not in proxy.proxy.sessions
    assert list(proxy.proxy.sessions) == [other["socket"]]
    coding_egress.close_attempt("run_1")
    assert proxy.proxy.sessions == {}
    # The proxy never puts Core's control socket in the volume that the sandbox mounts.
    assert proxy_settings_from_env({}).control_dir == "/run/coding-egress-control"
    for settings in (
        {"CODING_EGRESS_CONTROL_DIR": "/run/coding-egress"},
        {"CODING_EGRESS_RUN_DIR": "/run/x", "CODING_EGRESS_CONTROL_DIR": "/run/x/"},
        {"CODING_EGRESS_CONTROL_DIR": "/run/coding-egress/control"},
        {"CODING_EGRESS_RUN_DIR": "/run/coding-egress-control/run"},
        {"CODING_EGRESS_CONTROL_DIR": "run/control"},
    ):
        with pytest.raises(egress_policy.EgressConfigError) as raised:
            proxy_settings_from_env(settings)
        assert "CODING_EGRESS_CONTROL_DIR" in str(raised.value)


@pytest.mark.invariant("INV-COD-14")
def test_core_hands_the_proxy_its_marks_and_a_socket_is_kept_only_for_the_same_marks(
    start_proxy,
):
    # T058: Core's request carries the hosts that it marked as the operator's private origins;
    # the attempt keeps its socket only for the same list with the same marks, the sandbox
    # service never sees the marks, and the proxy resolves with networks only the marked hosts
    # that its own setting lists too.
    from src.api.entities_api.services import coding_egress

    proxy = start_proxy(private=parse_private_origins(PRIVATE_SETTING))
    environ = {"CODING_EGRESS_CONTROL_DIR": str(proxy.control_dir)}

    def admit(policy):
        return coding_egress.session_egress(
            policy,
            owner_id=OWNER,
            run_id="run_private",
            attempt_id="ep_private",
            environ=environ,
        )

    hosts = ["pypi.org", "pypi.internal.example", "docs.internal.example"]
    marked = {
        "network": "allowlist",
        "hosts": hosts,
        "private": ["pypi.internal.example", "docs.internal.example"],
    }
    first = admit(marked)
    assert first == {"network": "allowlist", "hosts": hosts, "socket": first["socket"]}
    session = proxy.proxy.sessions[first["socket"]]
    assert session.marked == ("pypi.internal.example", "docs.internal.example")
    assert session.private == frozenset({"pypi.internal.example"})
    assert admit(marked) == first
    # The same list without the marks: the older socket closes, the new one resolves publicly.
    unmarked = admit({"network": "allowlist", "hosts": hosts})
    assert unmarked["socket"] != first["socket"]
    assert list(proxy.proxy.sessions) == [unmarked["socket"]]
    assert proxy.proxy.sessions[unmarked["socket"]].private == frozenset()
    assert not proxy.directory(first["socket"]).exists()


# =================================================================================================
# The proxy's own rules, CA and settings (INV-COD-15, INV-COD-17)
# =================================================================================================


@pytest.mark.invariant("INV-COD-15")
def test_the_proxys_rules_refuse_every_range_that_principle_vi_refuses():
    samples = [
        "10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.1.1", "100.64.0.1",
        "169.254.169.254", "168.63.129.16", "0.0.0.1", "192.0.0.1", "192.0.2.1",
        "198.18.0.1", "198.51.100.1", "203.0.113.1", "224.0.0.1", "240.0.0.1",
        "fd00:ec2::254", "fc00::1", "fe80::1", "ff02::1", "::ffff:10.0.0.1", "64:ff9b::a00:1",
        "2001:db8::1", "2002:a00:1::1", "100::1",
    ]  # fmt: skip
    networks = [ipaddress.ip_network(network) for network in wall.REFUSED_NETWORKS]
    for address in samples:
        assert not principle_vi.public_address(address), address
        ip = ipaddress.ip_address(address)
        assert any(ip in network for network in networks), address
    # And the rules refuse nothing that principle VI calls public.
    for network in networks:
        for ip in (network.network_address, network.broadcast_address):
            assert not principle_vi.public_address(str(ip)), network
    for address in ("1.1.1.1", "93.184.215.14", "2606:4700:4700::1111"):
        ip = ipaddress.ip_address(address)
        assert not any(ip in network for network in networks), address


class RuleChannel:
    """Stands in for the kernel's netlink socket: keeps each message and acknowledges it."""

    def __init__(self, sent: list):
        self.sent = sent

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def bind(self, _address):
        return None

    def send(self, message: bytes) -> int:
        self.sent.append(message)
        return len(message)

    def recv(self, _size: int) -> bytes:
        sequence = struct.unpack("=IHHII", self.sent[-1][:16])[3]
        return struct.pack("=IHHIIi", 36, 2, 0, sequence, 0, 0) + self.sent[-1][:16]


def written_rules(messages: list) -> list:
    """Each rule message as (destination, priority, table, action)."""
    found = []
    for message in messages:
        (length,) = struct.unpack("=I", message[:4])
        header = struct.unpack("=BBBBBBBBI", message[16:28])
        prefix, table, action = header[1], header[4], header[7]
        attributes, offset = {}, 28
        while offset < length:
            size, kind = struct.unpack("=HH", message[offset : offset + 4])
            attributes[kind] = message[offset + 4 : offset + size]
            offset += (size + 3) & ~3
        destination = ipaddress.ip_address(attributes[1])
        (priority,) = struct.unpack("=I", attributes[6])
        found.append(
            (ipaddress.ip_network((destination, prefix)), priority, table, action)
        )
    return found


@pytest.mark.invariant("INV-COD-15")
def test_the_rules_let_through_only_the_private_origins_networks_ahead_of_the_refusing_ones(
    monkeypatch,
):
    # T058: one rule for each network of the operator's private origins sends it to the main
    # routing table, ahead of every refusing rule; nothing else is let through, and a network
    # outside the private and shared ranges stops the proxy before any rule is written.
    sent: list = []
    stand_in = types.SimpleNamespace(
        socket=lambda *_args: RuleChannel(sent),
        AF_NETLINK=socket.AF_NETLINK,
        SOCK_RAW=socket.SOCK_RAW,
        NETLINK_ROUTE=socket.NETLINK_ROUTE,
        AF_INET=socket.AF_INET,
        AF_INET6=socket.AF_INET6,
    )
    monkeypatch.setattr(wall, "socket", stand_in)
    lookup_main, prohibit = (254, 1), (0, 8)
    exceptions = ("10.20.0.0/24", "172.20.5.16/28", "fd12:3456::/64")
    wall.install(networks=("10.0.0.0/8", "169.254.0.0/16"), exceptions=exceptions)
    assert written_rules(sent) == [
        (ipaddress.ip_network("10.20.0.0/24"), 10, *lookup_main),
        (ipaddress.ip_network("172.20.5.16/28"), 11, *lookup_main),
        (ipaddress.ip_network("fd12:3456::/64"), 12, *lookup_main),
        (ipaddress.ip_network("10.0.0.0/8"), 100, *prohibit),
        (ipaddress.ip_network("169.254.0.0/16"), 101, *prohibit),
    ]
    # Without private origins: the refusing rules alone, for every refused network.
    sent.clear()
    wall.install()
    assert [rule[0] for rule in written_rules(sent)] == [
        ipaddress.ip_network(network) for network in wall.REFUSED_NETWORKS
    ]
    assert {rule[2:] for rule in written_rules(sent)} == {prohibit}
    sent.clear()
    for refused in (
        ("93.184.0.0/16",),
        ("127.0.0.0/8",),
        ("169.254.0.0/16",),
        ("0.0.0.0/0",),
        ("fe80::/10",),
        ("2001:db8::/32",),
        tuple(f"10.{n}.0.0/16" for n in range(wall.MAX_EXCEPTIONS + 1)),
    ):
        with pytest.raises(wall.WallError):
            wall.install(exceptions=refused)
        assert sent == [], refused
    assert (
        wall.MAX_EXCEPTIONS >= MAX_NETWORKS
    )  # every network that the setting may hold


@pytest.mark.invariant("INV-COD-15")
def test_the_check_after_the_rules_finds_an_exception_wider_than_the_operators_network(
    monkeypatch,
):
    # The check probes each refused network's edges outside the exceptions and each
    # exception's neighbours: a rule that lets through more than the operator's network stops
    # the proxy, so no session has network.
    probed: list[str] = []
    reached: list = []

    def refused(address: str) -> bool:
        probed.append(address)
        ip = ipaddress.ip_address(address)
        return not any(ip in network for network in reached)

    monkeypatch.setattr(wall, "refused", refused)
    exceptions = ("10.0.0.0/24", "10.20.0.0/24", "fd12:3456::/64")
    reached[:] = [ipaddress.ip_network(network) for network in exceptions]
    wall.verify(exceptions=exceptions)
    assert "10.0.0.0" not in probed and "9.255.255.255" not in probed
    assert {
        "10.0.1.0",
        "10.19.255.255",
        "10.20.1.0",
        "10.255.255.255",
        "fd12:3455:ffff:ffff:ffff:ffff:ffff:ffff",
        "fd12:3456:0:1::",
    } <= set(probed)
    for wider in ("10.20.0.0/23", "10.19.255.0/24", "fd12:3456::/63", "10.0.0.0/8"):
        reached[:] = [ipaddress.ip_network(n) for n in exceptions + (wider,)]
        with pytest.raises(wall.WallError):
            wall.verify(exceptions=exceptions)
    # And with no exception, the refused networks' edges are all probed, as before.
    probed.clear()
    reached[:] = []
    wall.verify()
    assert {"10.0.0.0", "10.255.255.255", "169.254.0.0"} <= set(probed)
    reached[:] = [ipaddress.ip_network("10.0.0.0/8")]
    with pytest.raises(wall.WallError):
        wall.verify()


@pytest.mark.invariant("INV-COD-17")
def test_the_proxys_bounds_have_defaults_and_refuse_a_value_that_is_not_one():
    settings = proxy_settings_from_env({})
    assert settings.enabled is False
    assert settings.bounds == EgressBounds(
        requests_per_minute=600,
        max_connections=16,
        bytes_in=2 * 1024**3,
        bytes_out=64 * 1024**2,
        request_seconds=300,
    )
    for name in (
        "CODING_EGRESS_REQUESTS_PER_MINUTE",
        "CODING_EGRESS_MAX_CONNECTIONS",
        "CODING_EGRESS_BYTES_IN",
        "CODING_EGRESS_BYTES_OUT",
        "CODING_EGRESS_REQUEST_SECONDS",
    ):
        for value in ("0", "-1", "unlimited", "1.5"):
            with pytest.raises(egress_policy.EgressConfigError) as raised:
                proxy_settings_from_env({name: value})
            assert name in str(raised.value) and value not in str(raised.value)


@pytest.mark.invariant("INV-COD-15")
def test_the_proxy_creates_its_ca_once_and_never_replaces_it(tmp_path):
    cert, key = tmp_path / "ca" / "ca.pem", tmp_path / "ca" / "ca.key"
    assert ensure_ca(str(cert), str(key)) is True
    assert (key.stat().st_mode & 0o777) == 0o600
    first = cert.read_bytes()
    assert ensure_ca(str(cert), str(key)) is False and cert.read_bytes() == first
    ca = EgressCA.from_files(str(cert), str(key))
    leaf = x509.load_pem_x509_certificate(ca.leaf("pypi.org")[0])
    assert leaf.extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    ).value.get_values_for_type(x509.DNSName) == ["pypi.org"]
    assert not leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    key.unlink()
    from src.api.entities_api.egress.ca import CAError

    with pytest.raises(CAError):
        ensure_ca(str(cert), str(key))
    assert (DEFAULT_CA_CERT_FILE, DEFAULT_CA_KEY_FILE) == (
        "/var/lib/coding-egress-ca/ca.pem",
        "/var/lib/coding-egress-ca/ca.key",
    )


# =================================================================================================
# Deployment files: the egress service, its network and volumes (INV-COD-14, INV-COD-15)
# =================================================================================================

EGRESS_SERVICE = "coding-egress"
EGRESS_NETWORK = "coding_egress_network"
EGRESS_SOURCE = "apps/core/src/api/entities_api/egress"
#: The outbound planes' shared core (spec 017), which the proxy runs as well.
OUTBOUND_SOURCE = "apps/core/src/api/entities_api/outbound"
#: What the proxy needs as root before it drops to its user, and nothing more.
EGRESS_CAPABILITIES = {"NET_ADMIN", "CHOWN", "SETUID", "SETGID"}


def _compose_documents(code_root: Path) -> dict[str, dict]:
    found = {}
    for relative, kind in COMPOSE_SOURCES.items():
        path = code_root / relative
        if not path.is_file():
            continue
        text = path.read_text("utf-8")
        if kind == "python":
            text = next(
                node.value.value
                for node in ast.walk(ast.parse(text))
                if isinstance(node, ast.Assign)
                and any(getattr(t, "id", "") == "compose_yaml" for t in node.targets)
                and isinstance(node.value, ast.Constant)
            )
        found[relative] = yaml.safe_load(text)
    if not found:
        pytest.fail("no compose file was found")
    return found


def names_the_proxy_reads(code_root: Path) -> set[str]:
    """The proxy process reads its switch and the names of its own settings module; the owner
    gates and host lists are Core's (the API reads them), never the proxy's."""
    text = (code_root / EGRESS_SOURCE / "settings.py").read_text("utf-8")
    return set(re.findall(r'"(CODING_EGRESS_[A-Z_]+)"', text)) | {
        "CODING_EGRESS_ENABLED"
    }


@pytest.mark.invariant("INV-COD-14")
@pytest.mark.invariant("INV-COD-15")
@pytest.mark.invariant("INV-COD-31")
def test_every_compose_file_runs_the_proxy_alone_on_its_own_network(code_root):
    proxy_reads = names_the_proxy_reads(code_root)
    assert {
        "CODING_EGRESS_ENABLED",
        "CODING_EGRESS_RUN_DIR",
        "CODING_EGRESS_CA_CERT_FILE",
        "CODING_EGRESS_REQUESTS_PER_MINUTE",
        "CODING_EGRESS_BYTES_IN",
    } <= proxy_reads
    for relative, document in _compose_documents(code_root).items():
        services = document["services"]
        proxy = services.get(EGRESS_SERVICE)
        assert proxy, f"{relative}: no egress proxy"
        assert proxy.get("entrypoint") == [
            "python",
            "-m",
            "src.api.entities_api.egress",
        ]
        image = str(proxy.get("image") or "")
        build = proxy.get("build") or {}
        assert "projectdavid-core-api" in image or build.get("dockerfile") == (
            "docker/api/Dockerfile"
        ), relative
        assert proxy.get("user") == "0:0", relative
        assert proxy.get("cap_drop") == ["ALL"], relative
        assert set(proxy.get("cap_add") or []) == EGRESS_CAPABILITIES, relative
        assert "no-new-privileges:true" in (proxy.get("security_opt") or []), relative
        assert proxy.get("read_only") is True, relative
        for key in ("env_file", "ports", "expose", "network_mode", "extra_hosts", "privileged",
                    "devices", "pid", "ipc"):  # fmt: skip
            assert key not in proxy, f"{relative}: {key}"
        environment = proxy.get("environment")
        assert isinstance(environment, list) and not [
            e for e in environment if "=" in e
        ]
        assert (
            set(environment) == proxy_reads
        ), f"{relative}: {sorted(set(environment) ^ proxy_reads)}"
        assert list(proxy.get("networks") or []) == [EGRESS_NETWORK], relative
        network = (document.get("networks") or {}).get(EGRESS_NETWORK) or {}
        assert network.get("driver") == "bridge" and not network.get(
            "internal"
        ), relative
        assert "external" not in network and "name" not in network, relative
        joined = {
            name
            for name, service in services.items()
            if EGRESS_NETWORK in ((service or {}).get("networks") or [])
        }
        assert joined == {EGRESS_SERVICE}, f"{relative}: {sorted(joined)}"
        assert all(
            ipaddress.ip_address(server).is_global for server in proxy.get("dns") or []
        ) and proxy.get(
            "dns"
        ), f"{relative}: the proxy resolves with the host's resolver"
        # The sockets' volume: the proxy writes it, the sandbox reads it, nobody else mounts it;
        # the CA's volume is the proxy's alone.
        mounts = {
            name: [str(v) for v in (service or {}).get("volumes") or []]
            for name, service in services.items()
        }
        sockets = {
            name: [v for v in volumes if v.split(":")[0] == "coding_egress"]
            for name, volumes in mounts.items()
        }
        assert {name for name, found in sockets.items() if found} == {
            EGRESS_SERVICE,
            "sandbox",
        }
        assert sockets[EGRESS_SERVICE] == ["coding_egress:/run/coding-egress"], relative
        assert sockets["sandbox"] == ["coding_egress:/run/coding-egress:ro"], relative
        ca_mounts = {
            name for name, volumes in mounts.items()
            if any(v.split(":")[0] == "coding_egress_ca" for v in volumes)
        }  # fmt: skip
        assert ca_mounts == {EGRESS_SERVICE}, relative
        # The volume of Core's control socket: the proxy and Core's API mount it, never the
        # sandbox, so only Core opens a session's socket (T059).
        control = {
            name: [v for v in volumes if v.split(":")[0] == "coding_egress_control"]
            for name, volumes in mounts.items()
        }
        assert {name for name, found in control.items() if found} == {
            EGRESS_SERVICE,
            "api",
        }, relative
        for name in (EGRESS_SERVICE, "api"):
            assert control[name] == [
                "coding_egress_control:/run/coding-egress-control"
            ], f"{relative}: {name}"
        assert (
            "coding_egress" in document["volumes"]
            and "coding_egress_ca" in document["volumes"]
            and "coding_egress_control" in document["volumes"]
        )
        # The sandbox's network stays its own: the proxy is not on it.
        assert "sandbox_network" not in (proxy.get("networks") or [])


@pytest.mark.invariant("INV-COD-14")
def test_every_compose_file_that_starts_the_sandbox_is_checked_and_no_other_runs_the_proxy(
    code_root,
):
    # The checks above read a list of files. The search finds every compose file and generator
    # of the repository by itself: each one that starts the sandbox is on the list, so its proxy
    # is checked, and no other one runs the proxy or touches its network or volumes.
    found = every_compose_document(code_root)
    checked = {
        relative for relative in COMPOSE_SOURCES if (code_root / relative).is_file()
    }
    assert checked and checked <= set(found), sorted(checked - set(found))
    for relative, document in found.items():
        services = document.get("services") or {}
        if relative in checked:
            continue
        assert "sandbox" not in services, f"{relative}: starts the sandbox, unchecked"
        assert EGRESS_SERVICE not in services, f"{relative}: runs the proxy, unchecked"
        for name, service in services.items():
            service = service or {}
            assert "src.api.entities_api.egress" not in str(
                service.get("entrypoint") or ""
            ) + str(service.get("command") or ""), f"{relative}: {name}"
            assert EGRESS_NETWORK not in (service.get("networks") or []), relative
            volumes = [str(v).split(":")[0] for v in service.get("volumes") or []]
            assert not {"coding_egress", "coding_egress_ca"} & set(volumes), relative
        assert EGRESS_NETWORK not in (document.get("networks") or {}), relative


@pytest.mark.invariant("INV-COD-15")
def test_the_proxy_runs_from_the_api_image_with_only_its_pinned_libraries(code_root):
    allowed = {"h11", "cryptography", "certifi"}
    imported = set()
    sources = [code_root / EGRESS_SOURCE, code_root / OUTBOUND_SOURCE]
    for path in sorted(path for source in sources for path in source.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
    third_party = imported - set(sys.stdlib_module_names) - {"src"}
    assert third_party == allowed, sorted(third_party)
    pinned = (code_root / "apps/core/api_reqs_hashed.txt").read_text("utf-8")
    for name in allowed:
        assert re.search(rf"^{name}==\S+ \\$", pinned, re.M), name
