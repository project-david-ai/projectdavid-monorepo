"""Coding agent context, network credentials (specs/016-coding-agent, task T047):
INV-COD-29 and INV-COD-30.

An owner stores a secret for one exact host with their own key; a Run whose snapshot names that
host in ``credentials`` has the egress proxy add the secret to the requests that its session
makes to that host, after each request has left the session (contracts/network-credentials.md).
Two kinds of proof, each over production code:

* The egress proxy (``src.api.entities_api.egress``) runs in this process, on a scratch run
  directory, exactly as ``test_coding_egress.py`` runs it (its fixtures are repeated here: a test
  module imports nothing of another). A client in the test speaks to a session's socket as the
  guest's relay does, and an HTTPS server on loopback stands in for the internet and records
  every request that reaches it: which headers, how many of each, for which host (INV-COD-30).
* Core's side: the settings, the declaration and the session's policy, the owner's routes with
  their database rows and their encryption, the entries that admission hands the proxy and the
  answer that the sandbox service gets (INV-COD-29).

Every secret here is generated at run time; none is written in the source.
"""

from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import http.client
import http.server
import importlib
import json
import logging
import secrets
import shutil
import socket
import ssl
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient
from invariant_support import app_routes, principal
from projectdavid_orm import Run
from projectdavid_orm.projectdavid_orm.models import Credential
from src.api.entities_api.egress import credentials as wire_rules
from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.egress import rules
from src.api.entities_api.egress.ca import EgressCA, create_ca
from src.api.entities_api.egress.proxy import EgressProxy
from src.api.entities_api.egress.settings import EgressBounds
from src.api.entities_api.outbound import hosts as egress_hosts
from src.api.entities_api.services import coding_credentials, coding_egress, coding_tool
from src.api.entities_api.services import outbound_network_policy as principle_vi

OWNER = "owner_credentials_a"
OWNER_HASH = hashlib.sha256(OWNER.encode()).hexdigest()
OTHER_OWNER_HASH = hashlib.sha256(b"owner_credentials_b").hexdigest()
#: An owner's own registry: an exact name that the owner adds to a session's list.
REGISTRY = "registry.owner-example.net"
LISTED = (
    "pypi.org",
    "files.pythonhosted.org",
    "github.com",
    "private.example",
    REGISTRY,
)
#: What every credential here holds: made at run time, visible ASCII, so it is a value that
#: Core accepts.
SECRET = "tok-" + secrets.token_urlsafe(24)
OTHER_SECRET = "tok-" + secrets.token_urlsafe(24)
USERNAME = "user-" + secrets.token_hex(4)
TEXT = {code: text for code, (_status, text) in rules.ANSWERS.items()}
GIT = "/octocat/Hello-World.git"
#: What git and a git host say to each other about it (contracts/egress-and-abuse.md, section 3).
FETCH = "/git-upload-pack"
DISCOVERY = "/info/refs?service=git-upload-pack"
NEGOTIATION = "application/x-git-upload-pack-request"


# --- certificates: a test public root for the upstream, the deployment's egress CA -------------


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


class _Namespace:
    def __init__(self, **values):
        self.__dict__.update(values)


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    directory = tmp_path_factory.mktemp("credentials-pki")
    public_root = create_ca("Invariant suite public root")
    certificate, key = _issue(public_root, list(LISTED))
    (directory / "upstream.pem").write_bytes(certificate + key)
    (directory / "public-root.pem").write_bytes(public_root[0])
    return _Namespace(
        directory=directory,
        egress=create_ca(),
        upstream_chain=directory / "upstream.pem",
        public_root=directory / "public-root.pem",
    )


# --- the upstream: an HTTPS server on loopback that records what reaches it ----------------------


@dataclass
class Seen:
    method: str
    path: str
    headers: dict
    #: Every header name as it arrived, so that a header sent twice shows twice.
    names: list
    body: bytes


class Upstream:
    def __init__(self, chain: Path):
        self.seen: list[Seen] = []
        upstream = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return None

            def _record(self, body: bytes = b"") -> None:
                headers = {name.lower(): value for name, value in self.headers.items()}
                names = [name.lower() for name in self.headers.keys()]
                upstream.seen.append(
                    Seen(self.command, self.path, headers, names, body)
                )

            def _send(self, status: int, body: bytes, extra=()) -> None:
                self.send_response(status)
                for name, value in extra:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_GET(self):  # noqa: N802 - the server's own name
                self._record()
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
                if self.path == "/cut":
                    # A body that ends before its length: the connection breaks mid-answer.
                    self.send_response(200)
                    self.send_header("Content-Length", "100000")
                    self.end_headers()
                    self.wfile.write(b"x" * 10)
                    self.wfile.flush()
                    self.close_connection = True
                    self.connection.close()
                    return
                if self.path == "/redirect":
                    return self._send(
                        302, b"", [("Location", "https://elsewhere.example/")]
                    )
                if self.path.endswith(DISCOVERY):
                    kind = "application/x-git-upload-pack-advertisement"
                    return self._send(200, b"0000", [("Content-Type", kind)])
                self._send(200, b"downloaded", [("X-Kept", "yes")])

            do_HEAD = do_GET

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self._record(self.rfile.read(length))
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

    def of(self, host: str) -> list[Seen]:
        """The requests that arrived for ``host`` (the one server answers for every name)."""
        return [seen for seen in self.seen if seen.headers.get("host") == host]


@pytest.fixture
def upstream(pki):
    server = Upstream(pki.upstream_chain)
    try:
        yield server
    finally:
        server.close()


# --- DNS and principle VI, scripted and counted ------------------------------------------------------


class Resolver:
    """Answers loopback for every name, except the ones it is told to refuse; counts every
    ask."""

    def __init__(self):
        self.asked: list[str] = []
        self.refuse = {"private.example"}

    async def __call__(self, host: str) -> str:
        self.asked.append(host)
        if host in self.refuse:
            raise principle_vi.OutboundPolicyError("Destination is not permitted")
        return "127.0.0.1"


@pytest.fixture
def resolver():
    return Resolver()


# --- the proxy in its own loop, and a guest that speaks to a session's socket ----------------------


def attempt_key() -> str:
    """A key of Core's for an attempt's socket: a digest of the Run, then of the attempt."""
    return secrets.token_hex(16) + ":" + secrets.token_hex(16)


def entry(host: str, kind: str = "bearer", value: str = SECRET, **names) -> dict:
    """What Core hands the proxy for one stored credential: built by the production function
    (its own proof is below), so that the tests of the proxy start from what Core sends.
    """
    return wire_rules.wire_entry(
        host, kind, names.get("username"), names.get("header"), value
    )


class Proxy:
    def __init__(self, pki, upstream: Upstream, bounds: EgressBounds, resolve):
        self.run_dir = Path(tempfile.mkdtemp(prefix="credentials-run-"))
        self.control_dir = Path(tempfile.mkdtemp(prefix="credentials-control-"))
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

    def ask_open(self, hosts=LISTED, owner=OWNER_HASH, key=None, credentials=None):
        request = {
            "op": "open",
            "key": key or attempt_key(),
            "owner": owner,
            "hosts": list(hosts),
        }
        if credentials is not None:
            request["credentials"] = credentials
        return self.core(request)

    def open(self, credentials=None, **options) -> str:
        """A session's socket, as Core opens it for an attempt, with the owner's credentials
        for some hosts of its list."""
        answer = self.ask_open(credentials=credentials, **options)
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
def start_proxy(pki, upstream, resolver):
    started: list[Proxy] = []

    def start(bounds: EgressBounds = EgressBounds()) -> Proxy:
        proxy = Proxy(pki, upstream, bounds, resolver)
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

    def __init__(self, proxy: Proxy, session: str, target: str):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(20)
        self.sock.connect(str(proxy.directory(session) / "egress.sock"))
        self.host = target.rsplit(":", 1)[0]
        self.sock.sendall(
            f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()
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


def request_lines(caplog, *, at_least: int = 0, wait: float = 10.0) -> list[dict]:
    """The proxy's request lines in the captured log. The proxy writes a request's line after
    its answer, so a test that reads the log right after an answer waits for ``at_least``
    lines."""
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


def basic(username: str, secret: str) -> str:
    """The basic form of two strings, computed here and not by the code under test."""
    return "Basic " + base64.b64encode(f"{username}:{secret}".encode()).decode()


# =================================================================================================
# INV-COD-30  The proxy adds only Core's credential, to the tunnel's own host, after every check
# =================================================================================================


@pytest.mark.invariant("INV-COD-30")
def test_the_proxy_adds_the_owners_credential_to_requests_for_its_own_host_only(
    proxy, upstream
):
    session = proxy.open(credentials=[entry("github.com")])
    assert fetch(proxy, session, "github.com", path="/simple/").status == 200
    assert fetch(proxy, session, "github.com", method="HEAD", path="/head").status == 200
    assert fetch(proxy, session, "github.com", path=GIT + DISCOVERY).status == 200
    fetched = fetch(
        proxy,
        session,
        "github.com",
        method="POST",
        path=GIT + FETCH,
        headers=[("Host", "github.com"), ("Content-Type", NEGOTIATION)],
        body=b"0032want " + b"0" * 40 + b"\n",
    )
    assert fetched.status == 200 and fetched.body == b"negotiated"
    # The other hosts of the same session, listed or not, get none.
    for other in ("files.pythonhosted.org", "pypi.org"):
        assert fetch(proxy, session, other, path="/simple/").status == 200
    assert fetch(proxy, session, "example.org", path="/simple/").status == 403

    ours = upstream.of("github.com")
    assert [(s.method, s.path) for s in ours] == [
        ("GET", "/simple/"),
        ("HEAD", "/head"),
        ("GET", GIT + DISCOVERY),
        ("POST", GIT + FETCH),
    ]
    for seen in ours:
        assert seen.headers["authorization"] == "Bearer " + SECRET
        assert seen.names.count("authorization") == 1
    for other in ("files.pythonhosted.org", "pypi.org"):
        (seen,) = upstream.of(other)
        assert "authorization" not in seen.headers
    assert len(upstream.seen) == 6
    # What the session itself received holds none of it.
    answer = fetch(proxy, session, "github.com", path="/simple/")
    assert SECRET not in json.dumps(answer.headers) + answer.text


@pytest.mark.invariant("INV-COD-29", "INV-COD-30")
@pytest.mark.parametrize(
    "kind,username,header,name,expected",
    [
        ("bearer", None, None, "authorization", "Bearer " + SECRET),
        ("basic", USERNAME, None, "authorization", basic(USERNAME, SECRET)),
        ("header", None, "X-Index-Token", "x-index-token", SECRET),
        ("header", None, "PRIVATE-TOKEN", "private-token", SECRET),
        ("header", None, "Authorization", "authorization", "Token " + SECRET),
    ],
)
def test_each_kind_of_credential_reaches_the_host_as_its_one_header(
    proxy, upstream, kind, username, header, name, expected
):
    value = "Token " + SECRET if header == "Authorization" else SECRET
    session = proxy.open(
        credentials=[entry("pypi.org", kind, value, username=username, header=header)]
    )
    assert fetch(proxy, session, "pypi.org").status == 200
    (seen,) = upstream.seen
    assert seen.headers[name] == expected
    assert seen.names.count(name) == 1


@pytest.mark.invariant("INV-COD-30")
@pytest.mark.parametrize(
    "header, own",
    [("X-Index-Token", "guest-" + OTHER_SECRET), ("User-Agent", "pip/25.0.1")],
)
def test_a_header_of_the_guest_with_the_credentials_name_is_replaced_never_added_to(
    proxy, upstream, header, own
):
    # One that no download uses, so that the guest's own goes nowhere (INV-COD-16), and one
    # that goes upstream as it is without a credential: some hosts know their clients by it.
    session = proxy.open(
        credentials=[entry("pypi.org", "header", SECRET, header=header)]
    )
    answer = fetch(
        proxy,
        session,
        "pypi.org",
        headers=[
            ("Host", "pypi.org"),
            (header.swapcase(), own),
            ("Accept", "text/html"),
        ],
    )
    assert answer.status == 200
    (seen,) = upstream.seen
    assert seen.headers == {
        "host": "pypi.org",
        "accept": "text/html",
        header.lower(): SECRET,
    }
    assert len(seen.names) == 3


@pytest.mark.invariant("INV-COD-30")
def test_a_credential_is_added_only_after_every_rule_has_passed(
    proxy, upstream, resolver, caplog
):
    """Each request below is refused by one of the proxy's rules, on the host that has the
    credential: none reaches the host, so none carries it."""
    caplog.set_level(logging.DEBUG)
    session = proxy.open(credentials=[entry("pypi.org"), entry("private.example")])
    refused = [
        ("PUT", "/simple/x", None, b"x", rules.NOT_DOWNLOAD),
        ("DELETE", "/simple/x", None, b"", rules.NOT_DOWNLOAD),
        ("POST", "/legacy/", None, b"upload", rules.NOT_DOWNLOAD),
        ("GET", "/simple/", None, b"a body", rules.NOT_DOWNLOAD),
        (
            "GET",
            GIT + "/info/refs?service=git-receive-pack",
            None,
            b"",
            rules.NOT_DOWNLOAD,
        ),
        ("POST", GIT + "/git-receive-pack", None, b"0000", rules.NOT_DOWNLOAD),
        # A fetch from a repository that no host has offered to this session.
        (
            "POST",
            GIT + FETCH,
            [("Host", "pypi.org"), ("Content-Type", NEGOTIATION)],
            b"0000",
            rules.NOT_DOWNLOAD,
        ),
        (
            "GET",
            "/simple/",
            [("Host", "pypi.org"), ("Authorization", "Bearer " + OTHER_SECRET)],
            b"",
            rules.CREDENTIAL,
        ),
        ("GET", "/simple/?private_token=x", None, b"", rules.CREDENTIAL),
        (
            "GET",
            "/simple/",
            [("Host", "pypi.org"), ("Proxy-Authorization", "Basic eA==")],
            b"",
            rules.CREDENTIAL,
        ),
        (
            "GET",
            "/simple/",
            [("Host", "files.pythonhosted.org")],
            b"",
            rules.NOT_ALLOWED,
        ),
    ]
    for method, path, headers, body, code in refused:
        answer = fetch(
            proxy,
            session,
            "pypi.org",
            method=method,
            path=path,
            headers=headers,
            body=body,
        )
        assert (answer.status, answer.text) == (
            rules.ANSWERS[code][0],
            TEXT[code],
        ), (method, path)
    # A host that principle VI refuses is never connected to, so nothing is sent to it.
    answer = fetch(proxy, session, "private.example")
    assert answer.status == 403 and answer.text == TEXT[rules.NOT_PERMITTED]
    # A host that is not on the list is refused before its name is resolved.
    assert fetch(proxy, session, "example.org").status == 403
    assert upstream.seen == []
    assert "example.org" not in resolver.asked
    assert SECRET not in caplog.text and OTHER_SECRET not in caplog.text


@pytest.mark.invariant("INV-COD-30")
def test_a_redirect_goes_back_to_the_guest_without_the_credential_and_nothing_follows_it(
    proxy, upstream
):
    session = proxy.open(credentials=[entry("pypi.org")])
    redirected = fetch(proxy, session, "pypi.org", path="/redirect")
    assert redirected.status == 302
    assert redirected.headers["location"] == "https://elsewhere.example/"
    assert SECRET not in json.dumps(redirected.headers) + redirected.text
    # The host that the guest is sent to is another tunnel: not on the list, and a listed host
    # has no credential of pypi.org's.
    assert fetch(proxy, session, "elsewhere.example").status == 403
    assert fetch(proxy, session, "files.pythonhosted.org").status == 200
    assert "authorization" not in upstream.of("files.pythonhosted.org")[0].headers
    assert [s.path for s in upstream.of("pypi.org")] == ["/redirect"]


@pytest.mark.invariant("INV-COD-30")
def test_a_credential_belongs_to_the_session_that_was_handed_it(proxy, upstream):
    with_it = proxy.open(credentials=[entry("pypi.org")], owner=OWNER_HASH)
    without = proxy.open(owner=OTHER_OWNER_HASH)
    other = proxy.open(
        credentials=[entry("pypi.org", value=OTHER_SECRET)], owner=OTHER_OWNER_HASH
    )
    for session in (with_it, without, other):
        assert fetch(proxy, session, "pypi.org").status == 200
    assert [s.headers.get("authorization") for s in upstream.seen] == [
        "Bearer " + SECRET,
        None,
        "Bearer " + OTHER_SECRET,
    ]


@pytest.mark.invariant("INV-COD-30")
def test_the_log_says_that_a_request_carried_a_credential_and_never_what_it_was(
    start_proxy, upstream, caplog
):
    caplog.set_level(logging.DEBUG)
    proxy = start_proxy(EgressBounds(bytes_in=200_000, request_seconds=1))
    session = proxy.open(credentials=[entry("pypi.org")])
    # Forwarded, cut by the byte bound, timed out, broken by the host, and one that is refused.
    assert fetch(proxy, session, "pypi.org", path="/simple/").status == 200
    fetch(proxy, session, "pypi.org", path="/big/150000")
    fetch(proxy, session, "pypi.org", path="/big/150000")
    assert fetch(proxy, session, "github.com").status == 403
    cut = proxy.open(credentials=[entry("pypi.org")])
    assert fetch(proxy, cut, "pypi.org", path="/slow/4").status == 0
    assert fetch(proxy, cut, "pypi.org", path="/cut").status == 0
    assert fetch(proxy, cut, "files.pythonhosted.org").status == 200
    assert fetch(proxy, cut, "pypi.org", method="PUT", path="/x").status == 403

    lines = request_lines(caplog, at_least=9)
    by_outcome = {}
    for line in lines:
        by_outcome.setdefault((line["host"], line["outcome"]), []).append(line)
    carried = {key for key, found in by_outcome.items() if found[0].get("credential")}
    assert carried == {
        ("pypi.org", "forwarded"),
        ("pypi.org", "budget"),
        ("pypi.org", "time"),
        ("pypi.org", "aborted"),
    }, sorted(by_outcome)
    # A line that carries the flag says only that; it has no other field about it.
    for line in lines:
        assert line.get("credential") in (None, True)
        assert SECRET not in json.dumps(line)
    assert SECRET not in caplog.text


@pytest.mark.invariant("INV-COD-30")
def test_a_request_that_never_left_does_not_say_that_it_carried_a_credential(
    start_proxy, upstream, caplog
):
    """The flag is about what was written to the host: a request that is cut before it is sent
    (the session's byte budget for requests is spent) never carried it."""
    caplog.set_level(logging.INFO, logger="coding.egress")
    proxy = start_proxy(EgressBounds(bytes_out=3_000))
    session = proxy.open(credentials=[entry("github.com")])
    fetch(proxy, session, "github.com", path=GIT + DISCOVERY)
    headers = [("Host", "github.com"), ("Content-Type", NEGOTIATION)]
    body = b"05dcwant " + b"y" * 1_491
    for _ in range(2):
        fetch(
            proxy,
            session,
            "github.com",
            method="POST",
            path=GIT + FETCH,
            headers=headers,
            body=body,
        )
    assert [len(seen.body) for seen in upstream.seen] == [0, 1_500]
    _offer, first, second = request_lines(caplog, at_least=3)
    assert first.get("credential") is True and "credential" not in second


@pytest.mark.invariant("INV-COD-14", "INV-COD-30")
def test_nothing_that_the_sandbox_can_reach_holds_a_credential_or_changes_one(
    proxy, upstream
):
    session = proxy.open(credentials=[entry("pypi.org")])
    # The sandbox service's own control socket knows no op that opens or forgets.
    for request in (
        {
            "op": "open",
            "key": attempt_key(),
            "owner": OWNER_HASH,
            "hosts": ["pypi.org"],
        },
        {"op": "forget", "owner": OWNER_HASH},
        {"op": "forget", "owner": OWNER_HASH, "host": "pypi.org"},
        {"op": "credentials", "session": session},
    ):
        assert proxy.command(request) == {"ok": False, "error": "op"}, request
    assert fetch(proxy, session, "pypi.org").status == 200
    assert upstream.seen[0].headers["authorization"] == "Bearer " + SECRET
    # What it can ask for holds the counts of a session and nothing else.
    for answer in (
        proxy.command({"op": "status"}),
        proxy.command({"op": "take", "session": session}),
    ):
        assert SECRET not in json.dumps(answer)
        assert "credential" not in json.dumps(answer)
    # The session's directory (the guest sees its socket and the CA's certificate) names none,
    # and neither does the session as the proxy shows it.
    names = sorted(path.name for path in proxy.directory(session).iterdir())
    assert names == ["ca.pem", "egress.sock"]
    assert all(SECRET not in repr(held) for held in proxy.proxy.sessions.values())
    closed = proxy.command({"op": "close", "session": session})
    assert SECRET not in json.dumps(closed) and "credential" not in json.dumps(closed)


@pytest.mark.invariant("INV-COD-30")
def test_a_session_and_a_credential_never_show_their_value(proxy):
    session_id = proxy.open(credentials=[entry("pypi.org")])
    session = proxy.proxy.sessions[session_id]
    assert session.credentials["pypi.org"].value == "Bearer " + SECRET
    assert SECRET not in repr(session) and SECRET not in repr(session.credentials)
    assert SECRET not in str(wire_rules.session_credential(entry("pypi.org")))


@pytest.mark.invariant("INV-COD-30")
@pytest.mark.parametrize(
    "entries",
    [
        "not a list",
        {"host": "pypi.org", "header": "authorization", "value": "Bearer x"},
        [entry("pypi.org")] * 2,  # twice for one host
        [entry("example.org")],  # a host that the session's list does not hold
        [
            entry("pypi.org"),
            entry("example.org"),
        ],  # one valid and one not: none is taken
        ["pypi.org"],  # not an entry
        [{"host": "pypi.org", "header": "authorization"}],  # no value
        [{"host": "pypi.org", "header": "authorization", "value": "x", "kind": "x"}],
        [{"host": "PyPI.org", "header": "authorization", "value": "Bearer x"}],
        [{"host": "pypi.org", "header": "host", "value": "evil.example"}],
        [{"host": "pypi.org", "header": "cookie", "value": "a=b"}],
        [{"host": "pypi.org", "header": "proxy-authorization", "value": "Basic eA=="}],
        [{"host": "pypi.org", "header": "content-length", "value": "0"}],
        [{"host": "pypi.org", "header": "transfer-encoding", "value": "chunked"}],
        [{"host": "pypi.org", "header": "if-match", "value": "x"}],
        [{"host": "pypi.org", "header": "sec-fetch-mode", "value": "x"}],
        [{"host": "pypi.org", "header": "x bad", "value": "x"}],
        [{"host": "pypi.org", "header": "x-token", "value": "a\r\nHost: evil.example"}],
        [{"host": "pypi.org", "header": "x-token", "value": "a\nb"}],
        [{"host": "pypi.org", "header": "x-token", "value": "a\x00b"}],
        [{"host": "pypi.org", "header": "x-token", "value": "caf\u00e9"}],
        [{"host": "pypi.org", "header": "x-token", "value": " leading"}],
        [{"host": "pypi.org", "header": "x-token", "value": "trailing "}],
        [{"host": "pypi.org", "header": "x-token", "value": ""}],
        [
            {
                "host": "pypi.org",
                "header": "x-token",
                "value": "a" * (wire_rules.MAX_WIRE + 1),
            }
        ],
        [{"host": "pypi.org", "header": "x-token", "value": 5}],
        [{"host": "pypi.org", "header": 5, "value": "x"}],
    ],
)
def test_the_proxy_checks_again_what_core_hands_it_and_opens_no_session_for_a_bad_one(
    proxy, entries
):
    before = proxy.command({"op": "status"})["sessions"]
    answer = proxy.ask_open(credentials=entries)
    assert answer == {"ok": False, "error": "credentials"}
    assert proxy.command({"op": "status"})["sessions"] == before


@pytest.mark.invariant("INV-COD-30")
def test_a_session_holds_at_most_eight_credentials_and_the_proxy_counts_them_again(
    proxy,
):
    hosts = [f"h{index}.example" for index in range(10)]
    eight = [entry(host) for host in hosts[:8]]
    assert proxy.ask_open(hosts=hosts, credentials=eight)["ok"] is True
    nine = [entry(host) for host in hosts[:9]]
    assert proxy.ask_open(hosts=hosts, credentials=nine) == {
        "ok": False,
        "error": "credentials",
    }


@pytest.mark.invariant("INV-COD-30")
def test_a_kept_session_takes_the_credentials_of_each_call_and_forget_drops_them(
    proxy, upstream
):
    key = attempt_key()

    def authorization() -> str | None:
        upstream.seen.clear()
        assert fetch(proxy, session, "pypi.org").status == 200
        return upstream.seen[0].headers.get("authorization")

    session = proxy.open(key=key, credentials=[entry("pypi.org")])
    assert authorization() == "Bearer " + SECRET
    # The same attempt and list: the socket is kept, and a replaced credential is in effect.
    kept = proxy.open(key=key, credentials=[entry("pypi.org", value=OTHER_SECRET)])
    assert kept == session and authorization() == "Bearer " + OTHER_SECRET
    # A call without one (deleted, or the setting is off): none.
    assert proxy.open(key=key) == session and authorization() is None
    assert proxy.open(key=key, credentials=[entry("pypi.org")]) == session
    assert authorization() == "Bearer " + SECRET
    # A forgotten host goes at once, for the owner's sessions only.
    two = proxy.open(
        key=attempt_key(),
        credentials=[entry("pypi.org"), entry("github.com", value=OTHER_SECRET)],
    )
    assert proxy.core({"op": "forget", "owner": OTHER_OWNER_HASH}) == {
        "ok": True,
        "dropped": 0,
    }
    assert authorization() == "Bearer " + SECRET
    assert proxy.core({"op": "forget", "owner": OWNER_HASH, "host": "github.com"}) == {
        "ok": True,
        "dropped": 1,
    }
    upstream.seen.clear()
    assert fetch(proxy, two, "github.com").status == 200
    assert fetch(proxy, two, "pypi.org").status == 200
    assert [s.headers.get("authorization") for s in upstream.seen] == [
        None,
        "Bearer " + SECRET,
    ]
    assert proxy.core({"op": "forget", "owner": OWNER_HASH}) == {
        "ok": True,
        "dropped": 2,
    }
    assert authorization() is None
    assert fetch(proxy, two, "pypi.org").status == 200
    assert upstream.seen[-1].headers.get("authorization") is None


@pytest.mark.invariant("INV-COD-30")
@pytest.mark.parametrize(
    "request_",
    [
        {"op": "forget"},
        {"op": "forget", "owner": "not-a-hash"},
        {"op": "forget", "owner": OWNER_HASH.upper()},
        {"op": "forget", "owner": 5},
        {"op": "forget", "owner": OWNER_HASH, "host": "Not A Host"},
        {"op": "forget", "owner": OWNER_HASH, "host": "1.1.1.1"},
        {"op": "forget", "owner": OWNER_HASH, "host": 5},
    ],
)
def test_a_forget_that_is_not_valid_changes_nothing(proxy, upstream, request_):
    session = proxy.open(credentials=[entry("pypi.org")])
    answer = proxy.core(request_)
    assert answer["ok"] is False
    assert fetch(proxy, session, "pypi.org").status == 200
    assert upstream.seen[0].headers["authorization"] == "Bearer " + SECRET


# =================================================================================================
# What a credential may hold: the rules that Core and the proxy both apply (INV-COD-29, INV-COD-30)
# =================================================================================================

REFUSED_HEADER_NAMES = (
    "Host",
    "Connection",
    "Keep-Alive",
    "TE",
    "Trailer",
    "Transfer-Encoding",
    "Upgrade",
    "Content-Length",
    "Expect",
    "Cookie",
    "Set-Cookie",
    "Range",
    "Accept-Encoding",
    "Via",
    "Forwarded",
    "Proxy-Authorization",
    "Proxy-Connection",
    "If-Match",
    "If-None-Match",
    "If-Modified-Since",
    "If-Range",
    "Sec-Fetch-Mode",
    "Sec-WebSocket-Key",
)


@pytest.mark.invariant("INV-COD-29", "INV-COD-30")
def test_a_credential_holds_a_bearer_token_basic_credentials_or_one_header_and_nothing_else():
    # The limits of contracts/network-credentials.md, as numbers.
    assert (
        wire_rules.MAX_VALUE,
        wire_rules.MAX_USERNAME,
        wire_rules.MAX_HEADER_NAME,
        wire_rules.MAX_DECLARED,
        wire_rules.MAX_STORED,
        wire_rules.MAX_WIRE,
    ) == (4096, 256, 64, 8, 50, 5810)
    longest = "a" * 4096
    valid = [
        ("bearer", None, None, SECRET),
        ("bearer", None, None, longest),
        ("bearer", None, None, "a"),
        ("bearer", None, None, "two words"),
        ("basic", USERNAME, None, SECRET),
        ("basic", "u" * 256, None, longest),
        ("basic", "name with space", None, "pass word"),
        ("header", None, "X-Index-Token", SECRET),
        ("header", None, "Authorization", "Token " + SECRET),
        ("header", None, "PRIVATE-TOKEN", SECRET),
        ("header", None, "x" * 64, SECRET),
    ]
    for case in valid:
        assert wire_rules.fields_valid(*case) is True, case
    invalid = [
        ("oauth", None, None, SECRET),
        (None, None, None, SECRET),
        ("BEARER", None, None, SECRET),
        ("bearer", None, None, ""),
        ("bearer", None, None, None),
        ("bearer", None, None, 5),
        ("bearer", None, None, ["a"]),
        ("bearer", None, None, "a" * 4097),
        ("bearer", None, None, "line\nbreak"),
        ("bearer", None, None, "carriage\rreturn"),
        ("bearer", None, None, "tab\there"),
        ("bearer", None, None, "nul\x00"),
        ("bearer", None, None, "del\x7f"),
        ("bearer", None, None, "caf\u00e9"),
        ("bearer", None, None, " leading"),
        ("bearer", None, None, "trailing "),
        ("bearer", None, None, "double  space"),
        ("bearer", USERNAME, None, SECRET),  # a field that its kind does not use
        ("bearer", None, "X-Token", SECRET),
        ("basic", None, None, SECRET),
        ("basic", "", None, SECRET),
        ("basic", "a:b", None, SECRET),
        ("basic", "u" * 257, None, SECRET),
        ("basic", "new\nline", None, SECRET),
        ("basic", "caf\u00e9", None, SECRET),
        ("basic", 5, None, SECRET),
        ("basic", USERNAME, "X-Token", SECRET),
        ("header", None, None, SECRET),
        ("header", USERNAME, "X-Token", SECRET),
        ("header", None, "", SECRET),
        ("header", None, "9-Token", SECRET),
        ("header", None, "X Token", SECRET),
        ("header", None, "X:Token", SECRET),
        ("header", None, "X-Token\r\nHost: x", SECRET),
        ("header", None, "X-T\u00f6ken", SECRET),
        ("header", None, "x" * 65, SECRET),
        ("header", None, 5, SECRET),
    ]
    for case in invalid:
        assert wire_rules.fields_valid(*case) is False, case
    # A header that frames, routes, tunnels or conditions a request is not one that a
    # credential may use, in any case.
    for name in REFUSED_HEADER_NAMES:
        for spelled in (name, name.lower(), name.upper()):
            assert wire_rules.header_name_valid(spelled) is False, spelled
            assert wire_rules.fields_valid("header", None, spelled, SECRET) is False
    for name in ("Authorization", "X-Api-Key", "Private-Token", "X-If-Match", "Etag"):
        assert wire_rules.header_name_valid(name) is True, name


@pytest.mark.invariant("INV-COD-29", "INV-COD-30")
def test_a_credential_becomes_exactly_one_header_and_the_proxy_takes_what_core_builds():
    assert wire_rules.wire("bearer", None, None, SECRET) == (
        "authorization",
        "Bearer " + SECRET,
    )
    assert wire_rules.wire("basic", USERNAME, None, SECRET) == (
        "authorization",
        basic(USERNAME, SECRET),
    )
    assert wire_rules.wire("header", None, "X-Index-Token", SECRET) == (
        "x-index-token",
        SECRET,
    )
    # The longest credential of each kind is one that the proxy takes again: the check there is
    # for the header as it will be sent, which is longer than the secret.
    longest = "a" * 4096
    for kind, username, header in (
        ("bearer", None, None),
        ("basic", "u" * 256, None),
        ("header", None, "X-Index-Token"),
    ):
        built = wire_rules.wire_entry("pypi.org", kind, username, header, longest)
        assert set(built) == {"host", "header", "value"}
        taken = wire_rules.session_credential(built)
        assert taken is not None and taken.host == "pypi.org", kind
        assert taken.value == built["value"] and taken.name == built["header"]
    # What is not exactly an entry of Core's is none.
    good = wire_rules.wire_entry("pypi.org", "bearer", None, None, SECRET)
    assert wire_rules.session_credential(good) is not None
    for bad in (
        None,
        "pypi.org",
        [good],
        {**good, "kind": "bearer"},
        {k: v for k, v in good.items() if k != "value"},
        {**good, "host": "PyPI.org"},
        {**good, "host": "1.1.1.1"},
        {**good, "header": "Host"},
        {**good, "value": "x\ny"},
        {**good, "value": "a" * 5811},
    ):
        assert wire_rules.session_credential(bad) is None, bad
    # The name is held in lower case, as the proxy compares header names.
    upper = wire_rules.session_credential({**good, "header": "X-Index-Token"})
    assert upper is not None and upper.name == "x-index-token"


# =================================================================================================
# INV-COD-29  Core: the setting, the declaration, the snapshot and the session's policy
# =================================================================================================


def config(**changes) -> egress_policy.EgressConfig:
    values = dict(
        enabled=True,
        owners=frozenset(),
        every_owner=True,
        denied_owners=frozenset(),
        default_hosts=egress_hosts.HostList.of(
            ["pypi.org", "github.com", "*.example.org", "denied.example.net"]
        ),
        denied_hosts=egress_hosts.HostList.of(["denied.example.net"]),
        max_owner_hosts=3,
        credentials=5,
    )
    values.update(changes)
    return egress_policy.EgressConfig(**values)


@pytest.mark.invariant("INV-COD-29")
@pytest.mark.parametrize(
    "raw,expected",
    [(None, 0), ("", 0), ("  ", 0), ("0", 0), ("1", 1), ("50", 50), (" 12 ", 12)],
)
def test_the_operators_count_of_credentials_is_zero_to_fifty_and_zero_is_off(
    raw, expected
):
    environ = {"CODING_EGRESS_ENABLED": "true", "CODING_EGRESS_OWNERS": "*"}
    if raw is not None:
        environ["CODING_EGRESS_CREDENTIALS"] = raw
    assert egress_policy.egress_config(environ).credentials == expected
    # Nothing else about the setting changes: the default is off, so a deployment that never
    # sets it is as it was.
    assert egress_policy.egress_config({}).credentials == 0
    assert egress_policy.OFF.credentials == 0


@pytest.mark.invariant("INV-COD-29")
@pytest.mark.parametrize(
    "raw", ["51", "-1", "abc", "1.5", "5 0", "1e1", "+3", "1000", "\u00b2"]
)
def test_a_count_that_is_not_valid_turns_network_off_for_everyone(raw):
    environ = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_CREDENTIALS": raw,
    }
    with pytest.raises(egress_policy.EgressConfigError) as refused:
        egress_policy.egress_config_from_env(environ)
    assert "CODING_EGRESS_CREDENTIALS" in str(refused.value)
    assert egress_policy.egress_config(environ) == egress_policy.OFF


@pytest.mark.invariant("INV-COD-01", "INV-COD-29")
def test_a_declaration_names_credentials_only_for_exact_hosts_of_its_own_session_list():
    on = config()

    def refusal(entry, settings=on, owner="owner_x"):
        return egress_policy.declaration_refusal(entry, owner_id=owner, config=settings)

    def allowlist(**fields):
        return {"network": "allowlist", **fields}

    for accepted in (
        allowlist(),
        allowlist(credentials=None),
        allowlist(credentials=[]),
        allowlist(credentials=["pypi.org"]),
        allowlist(credentials=["pypi.org", "pypi.org"]),  # twice is once
        allowlist(credentials=["pypi.org", "github.com"]),
        allowlist(credentials=["a.example.org"]),  # under the operator's wildcard
        allowlist(allowed_hosts=[REGISTRY], credentials=[REGISTRY, "pypi.org"]),
        {"network": "none"},
        {"network": "none", "credentials": []},
    ):
        assert refusal(accepted) is None, accepted
    refused = {
        # no network, no credential
        "none": (
            {"network": "none", "credentials": ["pypi.org"]},
            egress_policy.TEXT_NETWORK,
        ),
        "default": ({"credentials": ["pypi.org"]}, egress_policy.TEXT_NETWORK),
    }
    for name, (entry, text) in refused.items():
        assert refusal(entry) == text, name
    host_text = egress_policy.TEXT_CREDENTIAL_HOST
    for credentials in (
        "pypi.org",  # not a list
        {"pypi.org": 1},
        [5],
        [None],
        ["PyPI.org"],
        ["pypi.org:443"],
        ["*.example.org"],  # only an exact name
        ["1.1.1.1"],
        ["localhost"],
        ["user@pypi.org"],
        ["example.net"],  # not on the session's list
        [REGISTRY],  # the owner did not add it to the list
        ["denied.example.net"],  # on the operator's list but denied
        ["pypi.org", "example.net"],  # one that is not on it taints the others
    ):
        assert refusal(allowlist(credentials=credentials)) == host_text, credentials
    # The owner's additions are the list too, but not when they are denied.
    assert refusal(
        allowlist(
            allowed_hosts=["denied.example.net"], credentials=["denied.example.net"]
        )
    ) == (egress_policy.TEXT_HOST_DENIED)
    # A name under a wildcard of the operator's list is on a session's list, and one that the
    # deny list names is still refused (the list keeps the wildcard that the deny list names
    # only as an exact name).
    wild = config(
        default_hosts=egress_hosts.HostList.of(["*.example.org"]),
        denied_hosts=egress_hosts.HostList.of(["bad.example.org"]),
    )
    assert refusal(allowlist(credentials=["ok.example.org"]), wild) is None
    assert refusal(allowlist(credentials=["bad.example.org"]), wild) == host_text
    # The most that a session holds: eight distinct names, counted without the repeats.
    many = [f"h{index}.example.net" for index in range(9)]
    wide = config(max_owner_hosts=20)
    assert (
        refusal(allowlist(allowed_hosts=many[:8], credentials=many[:8]), wide) is None
    )
    assert (
        refusal(
            allowlist(allowed_hosts=many[:8], credentials=many[:8] + many[:8]), wide
        )
        is None
    )
    assert refusal(allowlist(allowed_hosts=many, credentials=many), wide) == (
        egress_policy.TEXT_CREDENTIAL_COUNT
    )
    # The operator's setting at 0 refuses a declaration that names one, and an empty list is
    # nothing to refuse; an owner whom the operator does not permit has no network at all.
    off = config(credentials=0)
    assert refusal(allowlist(credentials=["pypi.org"]), off) == (
        egress_policy.TEXT_CREDENTIALS_OFF
    )
    assert refusal(allowlist(credentials=[]), off) is None
    assert refusal(allowlist(credentials=["pypi.org"]), config(enabled=False)) == (
        egress_policy.TEXT_NETWORK
    )
    assert (
        refusal(
            allowlist(credentials=["pypi.org"]),
            config(denied_owners=frozenset({"owner_x"})),
        )
        == egress_policy.TEXT_NETWORK
    )
    # And the Assistant's routes read the same function, with the deployment's own settings.
    environ = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_CREDENTIALS": "2",
    }
    tools = [{"type": "coding", "mode": "build", **allowlist(credentials=["pypi.org"])}]
    assert (
        coding_tool.declaration_refusal(
            tools, agent_mode="autonomous", environ=environ, owner_id="owner_x"
        )
        is None
    )
    environ["CODING_EGRESS_CREDENTIALS"] = "0"
    assert (
        coding_tool.declaration_refusal(
            tools, agent_mode="autonomous", environ=environ, owner_id="owner_x"
        )
        == egress_policy.TEXT_CREDENTIALS_OFF
    )


@pytest.mark.invariant("INV-COD-01", "INV-COD-29")
def test_the_snapshot_carries_credentials_only_when_a_run_names_them_and_the_policy_checks_them_again():
    tools = [
        {
            "type": "coding",
            "mode": "build",
            "network": "allowlist",
            "allowed_hosts": [REGISTRY],
            "credentials": ["pypi.org", REGISTRY, "pypi.org", "Bad Host", 5],
        }
    ]
    snapshot = coding_tool.declaration(tools)
    assert snapshot == {
        "mode": "build",
        "environment": "standard",
        "network": "allowlist",
        "allowed_hosts": [REGISTRY],
        "credentials": ["pypi.org", REGISTRY],
    }
    # A declaration that names none is the snapshot that it was before there were credentials.
    plain = [{"type": "coding", "mode": "build", "network": "allowlist"}]
    assert coding_tool.declaration(plain) == {
        "mode": "build",
        "environment": "standard",
        "network": "allowlist",
        "allowed_hosts": [],
    }
    for none in (
        {"credentials": []},
        {"credentials": ["Bad Host"]},
        {"credentials": 5},
    ):
        assert "credentials" not in coding_tool.declaration([{**plain[0], **none}])
    # The Run's Assistant may not keep a field of its own: `credentials` is a field of the tool.
    assert "credentials" in coding_tool.DECLARATION_FIELDS

    # The session's policy: the hosts of the snapshot that the setting, the list and the deny
    # list still allow, as they are now.
    settings = config(
        default_hosts=egress_hosts.HostList.of(["pypi.org"]), max_owner_hosts=20
    )
    policy = egress_policy.session_policy(snapshot, owner_id="owner_x", config=settings)
    assert policy == {
        "network": "allowlist",
        "hosts": ["pypi.org", REGISTRY],
        "credentials": ["pypi.org", REGISTRY],
    }
    # Without credentials in the snapshot the policy is what it was.
    assert egress_policy.session_policy(
        coding_tool.declaration(plain), owner_id="owner_x", config=settings
    ) == {"network": "allowlist", "hosts": ["pypi.org"]}
    # The setting off, a host denied since, a host gone from the list: not named.
    assert "credentials" not in egress_policy.session_policy(
        snapshot, owner_id="owner_x", config=config(credentials=0)
    )
    denied = config(
        default_hosts=egress_hosts.HostList.of(["pypi.org"]),
        denied_hosts=egress_hosts.HostList.of(["pypi.org"]),
        max_owner_hosts=20,
    )
    assert egress_policy.session_policy(snapshot, owner_id="owner_x", config=denied)[
        "credentials"
    ] == [REGISTRY]
    gone = config(
        default_hosts=egress_hosts.HostList.of(["github.com"]), max_owner_hosts=0
    )
    assert "credentials" not in egress_policy.session_policy(
        snapshot, owner_id="owner_x", config=gone
    )
    # A denied name under a wildcard of the operator's list is still on the list (the deny list
    # names it as an exact name): a credential is never named for it.
    wild = config(
        default_hosts=egress_hosts.HostList.of(["*.example.org"]),
        denied_hosts=egress_hosts.HostList.of(["bad.example.org"]),
        max_owner_hosts=20,
    )
    under = {
        "network": "allowlist",
        "credentials": ["bad.example.org", "ok.example.org"],
    }
    assert egress_policy.session_policy(under, owner_id="owner_x", config=wild)[
        "credentials"
    ] == ["ok.example.org"]
    # The owner's names are the first of them that the operator's number allows: a name beyond
    # them is not on the list, so no credential is named for it.
    added = [f"a{index}.owner-example.net" for index in range(5)]
    beyond = {"network": "allowlist", "allowed_hosts": added, "credentials": added}
    capped = egress_policy.session_policy(
        beyond, owner_id="owner_x", config=config(max_owner_hosts=3)
    )
    assert capped["credentials"] == added[:3]
    assert [h for h in capped["hosts"] if h.endswith(".owner-example.net")] == added[:3]
    # A snapshot that somehow names more than eight is cut to eight.
    names = [f"h{index}.example.net" for index in range(12)]
    huge = {"network": "allowlist", "allowed_hosts": names, "credentials": names}
    cut = egress_policy.session_policy(
        huge, owner_id="owner_x", config=config(max_owner_hosts=20)
    )
    assert cut["credentials"] == sorted(names)[:8]


# =================================================================================================
# INV-COD-29  The owner's routes: stored encrypted, shown without the value, owner by owner
# =================================================================================================

BASE = "/v1/coding/network-credentials"
STAMPS = ("created_at", "updated_at")
#: The router's module: the package's own name for it is the router object.
ROUTER = importlib.import_module(
    "src.api.entities_api.routers.coding_credentials_router"
)
#: What a refusal of the routes says: the fixed texts of the service.
MISSING = coding_credentials.TEXT_MISSING


@pytest.fixture
def credential_key():
    return Fernet.generate_key().decode("ascii")


@pytest.fixture
def env(monkeypatch, credential_key, tmp_path):
    """The operator's settings with credentials on for every owner (at most three each), and
    no proxy; ``env(NAME=value)`` changes one (``None`` removes it)."""
    values = {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_DENIED_OWNERS": None,
        "CODING_EGRESS_DEFAULT_HOSTS": None,
        "CODING_EGRESS_DENIED_HOSTS": None,
        "CODING_EGRESS_MAX_OWNER_HOSTS": None,
        "CODING_EGRESS_PRIVATE_ORIGINS": None,
        "CODING_EGRESS_CREDENTIALS": "3",
        "CODING_EGRESS_CONTROL_DIR": str(tmp_path / "no-egress-proxy"),
        "PROJECT_DAVID_CREDENTIAL_KEY": credential_key,
    }

    def apply(**changes):
        for name, value in changes.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)

    apply(**values)
    return apply


class Control:
    """Stands in for the egress proxy's control socket: keeps what Core asks of it."""

    def __init__(self):
        self.asked: list[dict] = []

    def present(self) -> bool:
        return True

    def ask(self, request, timeout=None):
        self.asked.append(dict(request))
        return {"ok": True, "dropped": 0}

    def forgotten(self) -> list[tuple]:
        return [
            (ask["owner"], ask.get("host"))
            for ask in self.asked
            if ask.get("op") == "forget"
        ]


@pytest.fixture
def control(monkeypatch):
    fake = Control()
    monkeypatch.setattr(coding_egress, "_control", lambda environ=None: fake)
    return fake


def digest(user) -> str:
    """The owner as the proxy knows it (a user or an id)."""
    return hashlib.sha256(getattr(user, "id", user).encode()).hexdigest()


class Routes:
    """The owner's routes in an application of their own, with the key of whoever calls."""

    def __init__(self, session_factory):
        from src.api.entities_api.dependencies import get_api_key, get_db
        from src.api.entities_api.routers.coding_credentials_router import router

        self.caller = None
        app = FastAPI()
        app.include_router(router, prefix="/v1")

        def sessions():
            session = session_factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = sessions
        app.dependency_overrides[get_api_key] = lambda: principal(self.caller)
        self.http = TestClient(app, raise_server_exceptions=False)
        self.app = app

    def call(self, user, method, host=None, **kwargs):
        self.caller = user.id
        url = BASE + ("" if host is None else f"/{host}")
        return self.http.request(method, url, **kwargs)

    def put(self, user, host, **fields):
        return self.call(user, "PUT", host, json=fields)


@pytest.fixture
def routes(session_factory):
    return Routes(session_factory)


def bearer(value=SECRET):
    return {"kind": "bearer", "value": value}


def stored(db, owner) -> list:
    """The credential rows of a user (or of an id)."""
    db.expire_all()
    owner_id = getattr(owner, "id", owner)
    return db.query(Credential).filter(Credential.owner_id == owner_id).all()


@pytest.mark.invariant("INV-COD-29")
def test_a_credential_is_stored_encrypted_under_an_id_derived_from_its_owner_and_host(
    db, make, env, control, routes, credential_key, caplog
):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    made = routes.put(owner, "pypi.org", **bearer())
    assert made.status_code == 201, made.text
    (row,) = stored(db, owner)
    first = (row.id, row.created_at, row.encrypted_payload)
    digest_of = hashlib.sha256(f"{owner.id}\0pypi.org".encode()).hexdigest()
    assert row.id == "ncr_" + digest_of[:40] and len(row.id) <= 64
    assert (row.kind, row.owner_id, row.encryption_version) == ("network", owner.id, 1)
    # Ciphertext only: neither the secret nor the host nor a field's name is readable in it.
    for readable in (SECRET, "pypi.org", "bearer", "host"):
        assert readable not in row.encrypted_payload
    payload = json.loads(Fernet(credential_key).decrypt(row.encrypted_payload.encode()))
    assert payload == {"host": "pypi.org", "kind": "bearer", "value": SECRET}

    # The same owner and host again replaces it in place: one row, the same id and age.
    again = routes.put(
        owner, "pypi.org", kind="basic", username=USERNAME, value=OTHER_SECRET
    )
    assert again.status_code == 200, again.text
    (replaced,) = stored(db, owner)
    assert (replaced.id, replaced.created_at) == first[:2]
    assert replaced.encrypted_payload != first[2]
    assert json.loads(
        Fernet(credential_key).decrypt(replaced.encrypted_payload.encode())
    ) == {
        "host": "pypi.org",
        "kind": "basic",
        "username": USERNAME,
        "value": OTHER_SECRET,
    }
    # Another host is another row; another owner's row for the same host is another id.
    assert routes.put(owner, REGISTRY, **bearer()).status_code == 201
    other = make.user()
    assert routes.put(other, "pypi.org", **bearer()).status_code == 201
    (theirs,) = stored(db, other)
    assert theirs.id != first[0] and len(stored(db, owner)) == 2
    assert coding_credentials.credential_id(owner.id, "pypi.org") == first[0]
    # Nothing that was said, stored or looked at shows a secret in a log.
    for secret in (SECRET, OTHER_SECRET, credential_key):
        assert secret not in caplog.text


@pytest.mark.invariant("INV-COD-29")
def test_an_owner_is_shown_what_they_stored_and_never_its_value(
    db, make, env, control, routes, caplog
):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    fields = {
        "pypi.org": bearer(),
        REGISTRY: {"kind": "basic", "username": USERNAME, "value": OTHER_SECRET},
        "github.com": {"kind": "header", "header": "X-Index-Token", "value": SECRET},
    }
    made = {}
    for host, body in fields.items():
        reply = routes.put(owner, host, **body)
        assert reply.status_code == 201, reply.text
        made[host] = reply.json()
    shown = {
        "pypi.org": {"host": "pypi.org", "kind": "bearer"},
        REGISTRY: {"host": REGISTRY, "kind": "basic", "username": USERNAME},
        "github.com": {
            "host": "github.com",
            "kind": "header",
            "header": "X-Index-Token",
        },
    }
    for host, expected in shown.items():
        reply = routes.call(owner, "GET", host)
        assert reply.status_code == 200
        body = reply.json()
        assert {
            k: v for k, v in body.items() if k not in ("created_at", "updated_at")
        } == expected
        assert made[host] == body  # what the write said is what the read says
        for stamp in ("created_at", "updated_at"):
            datetime.datetime.strptime(body[stamp], "%Y-%m-%dT%H:%M:%SZ")
    # The list: all of them, oldest first, and a replacement keeps its place.
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    listed = routes.call(owner, "GET")
    assert listed.status_code == 200
    assert [item["host"] for item in listed.json()] == [
        "pypi.org",
        REGISTRY,
        "github.com",
    ]
    # The service's own answers, which the route's model would narrow, hold no value either.
    for host in fields:
        view = coding_credentials.read(db, owner.id, host)
        assert "value" not in view and SECRET not in str(view), host
        assert set(view) <= {"host", "kind", "username", "header", *STAMPS}
    assert all(
        "value" not in item for item in coding_credentials.list_all(db, owner.id)
    )
    shown_by_service, created = coding_credentials.put(
        db, owner.id, "pypi.org", kind="bearer", value=OTHER_SECRET
    )
    assert created is False and "value" not in shown_by_service
    assert OTHER_SECRET not in str(shown_by_service)
    # Nothing in any answer or log is a value, and the published schema has no field for one.
    everything = "".join(
        reply.text
        for reply in (
            routes.call(owner, "GET"),
            *(routes.call(owner, "GET", host) for host in fields),
        )
    )
    for secret in (SECRET, OTHER_SECRET):
        assert secret not in everything + caplog.text
    schema = routes.app.openapi()["components"]["schemas"]["NetworkCredential"]
    assert sorted(schema["properties"]) == [
        "created_at",
        "header",
        "host",
        "kind",
        "updated_at",
        "username",
    ]
    assert not any("value" in name or "secret" in name for name in schema["properties"])


@pytest.mark.invariant("INV-COD-29")
def test_another_owner_reads_lists_replaces_and_deletes_nothing_of_a_credential(
    db, make, env, control, routes
):
    owner, other = make.user(), make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    before = stored(db, owner)[0].encrypted_payload
    # A credential that is not the caller's is a credential that is not there, in the same words.
    missing = routes.call(other, "GET", "files.pythonhosted.org")
    assert (missing.status_code, missing.json()) == (404, {"detail": MISSING})
    for method in ("GET", "DELETE"):
        reply = routes.call(other, method, "pypi.org")
        assert (reply.status_code, reply.json()) == (404, {"detail": MISSING}), method
    assert routes.call(other, "GET").json() == []
    assert stored(db, owner)[0].encrypted_payload == before
    # Their own write for the same host is theirs: the owner's is not replaced or read.
    assert routes.put(other, "pypi.org", **bearer(OTHER_SECRET)).status_code == 201
    assert stored(db, owner)[0].encrypted_payload == before
    assert len(routes.call(owner, "GET").json()) == 1
    assert control.forgotten() == []  # nothing of the owner's was replaced or deleted


@pytest.mark.invariant("INV-COD-29")
def test_an_owner_stores_at_most_the_operators_count_and_a_replacement_or_a_delete_always_works(
    db, make, env, control, routes
):
    env(CODING_EGRESS_CREDENTIALS="2")
    owner, other = make.user(), make.user()
    # The owner's credentials of other kinds (a provider's key, an MCP server's login) are not
    # network credentials: they neither count against the number nor show in the list.
    db.add(
        Credential(
            id="cred_not_a_network_one",
            owner_id=owner.id,
            kind="provider_key",
            encrypted_payload="not readable",
            encryption_version=1,
        )
    )
    db.commit()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    assert routes.put(owner, REGISTRY, **bearer()).status_code == 201
    assert len(routes.call(owner, "GET").json()) == 2
    third = routes.put(owner, "github.com", **bearer())
    assert (third.status_code, third.json()) == (
        409,
        {"detail": coding_credentials.TEXT_LIMIT},
    )
    assert len(stored(db, owner)) == 3  # the two, and the one of another kind
    # At the limit a replacement is not one more, and another owner has a count of their own.
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    assert routes.put(other, "github.com", **bearer()).status_code == 201
    # A delete frees a place.
    assert routes.call(owner, "DELETE", REGISTRY).status_code == 204
    assert routes.put(owner, "github.com", **bearer()).status_code == 201
    # A lower setting than what is stored refuses another, and keeps, shows and removes the rest.
    env(CODING_EGRESS_CREDENTIALS="1")
    refused = routes.put(owner, REGISTRY, **bearer())
    assert refused.status_code == 409
    assert len(routes.call(owner, "GET").json()) == 2
    assert routes.put(owner, "github.com", **bearer(OTHER_SECRET)).status_code == 200
    assert routes.call(owner, "DELETE", "github.com").status_code == 204
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204
    assert routes.call(owner, "GET").json() == []


@pytest.mark.invariant("INV-COD-29")
@pytest.mark.parametrize(
    "setting",
    [
        {"CODING_EGRESS_CREDENTIALS": "0"},
        {"CODING_EGRESS_CREDENTIALS": None},
        {"CODING_EGRESS_CREDENTIALS": "99"},  # not valid: network is off for everyone
        {"CODING_EGRESS_ENABLED": "false"},
        {"CODING_EGRESS_OWNERS": "someone_else"},
        {"CODING_EGRESS_OWNERS": None},
    ],
)
def test_nothing_is_stored_unless_the_operator_allows_it_for_the_owner_but_it_can_always_be_removed(
    db, make, env, control, routes, setting
):
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    env(**setting)
    refused = routes.put(owner, REGISTRY, **bearer())
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": coding_credentials.TEXT_OFF},
    )
    refused = routes.put(owner, "pypi.org", **bearer(OTHER_SECRET))
    assert refused.status_code == 403
    # What was stored stays readable, and the owner can take it back whatever the setting says.
    assert [item["host"] for item in routes.call(owner, "GET").json()] == ["pypi.org"]
    assert routes.call(owner, "GET", "pypi.org").status_code == 200
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204
    assert stored(db, owner) == []


@pytest.mark.invariant("INV-COD-29")
def test_an_owner_whom_the_operator_denies_stores_nothing_and_a_denied_host_takes_none(
    db, make, env, control, routes
):
    owner = make.user()
    env(CODING_EGRESS_OWNERS=None, CODING_EGRESS_DENIED_OWNERS=owner.id)
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 403
    env(CODING_EGRESS_OWNERS="*", CODING_EGRESS_DENIED_OWNERS=owner.id)
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 403
    env(CODING_EGRESS_DENIED_OWNERS=None, CODING_EGRESS_DENIED_HOSTS="pypi.org")
    denied = routes.put(owner, "pypi.org", **bearer())
    assert (denied.status_code, denied.json()) == (
        422,
        {"detail": coding_credentials.TEXT_HOST},
    )
    assert routes.put(owner, REGISTRY, **bearer()).status_code == 201
    assert stored(db, owner)[0].id == coding_credentials.credential_id(
        owner.id, REGISTRY
    )


@pytest.mark.invariant("INV-COD-29")
@pytest.mark.parametrize(
    "host",
    [
        "PyPI.org",
        "pypi",
        "pypi.org.",
        "pypi.org:443",
        "10.0.0.1",
        "1.1.1.1",
        "localhost",
        "*.example.org",
        "user@pypi.org",
        "a_b.example.org",
        "-a.example.org",
        "x" * 64 + ".org",
    ],
)
def test_a_host_that_is_not_an_exact_name_is_refused_and_is_not_there_to_read_or_delete(
    db, make, env, control, routes, host
):
    owner = make.user()
    refused = routes.put(owner, host, **bearer())
    assert (refused.status_code, refused.json()) == (
        422,
        {"detail": coding_credentials.TEXT_HOST},
    )
    for method in ("GET", "DELETE"):
        reply = routes.call(owner, method, host)
        assert (reply.status_code, reply.json()) == (404, {"detail": MISSING}), method
    assert stored(db, owner) == [] and control.asked == []


def _bodies():
    """Every way that a body can be wrong, each with the secret in it somewhere."""
    big = "a" * (16 * 1024 + 1)
    return {
        "invalid json": b'{"kind": "bearer", "value": "' + SECRET.encode(),
        "an array": json.dumps([SECRET]).encode(),
        "a string": json.dumps(SECRET).encode(),
        "a number": b"5",
        "null": b"null",
        "empty": b"",
        "nested deeper than can be read": b'{"value": '
        + b"[" * 8000
        + b"]" * 8000
        + b"}",
        "an extra field": json.dumps({**bearer(), "note": SECRET}).encode(),
        "no kind": json.dumps({"value": SECRET}).encode(),
        "no value": json.dumps({"kind": "bearer", "username": SECRET}).encode(),
        "an unknown kind": json.dumps({"kind": SECRET, "value": SECRET}).encode(),
        "an empty value": json.dumps({"kind": "bearer", "value": ""}).encode(),
        "a value that is a list": json.dumps(
            {"kind": "bearer", "value": [SECRET]}
        ).encode(),
        "a value with a line break": json.dumps(
            {"kind": "bearer", "value": SECRET + "\nHost: evil.example"}
        ).encode(),
        "a value that is not ascii": json.dumps(
            {"kind": "bearer", "value": SECRET + "\u00e9"}
        ).encode(),
        "a value that is too long": json.dumps(
            {"kind": "bearer", "value": "a" * 4097}
        ).encode(),
        "bearer with a username": json.dumps(
            {**bearer(), "username": USERNAME}
        ).encode(),
        "bearer with a header": json.dumps({**bearer(), "header": "X-Token"}).encode(),
        "basic without a username": json.dumps(
            {"kind": "basic", "value": SECRET}
        ).encode(),
        "basic with a colon in the username": json.dumps(
            {"kind": "basic", "username": "a:b", "value": SECRET}
        ).encode(),
        "header without a name": json.dumps(
            {"kind": "header", "value": SECRET}
        ).encode(),
        "header with a refused name": json.dumps(
            {"kind": "header", "header": "Host", "value": SECRET}
        ).encode(),
        "header with a name that has a space": json.dumps(
            {"kind": "header", "header": "X Token", "value": SECRET}
        ).encode(),
        "header with a username": json.dumps(
            {
                "kind": "header",
                "header": "X-Token",
                "username": USERNAME,
                "value": SECRET,
            }
        ).encode(),
        "a body over the limit": json.dumps({"kind": "bearer", "value": big}).encode(),
    }


@pytest.mark.invariant("INV-COD-29")
@pytest.mark.parametrize("name", list(_bodies()))
def test_a_body_that_is_not_valid_is_refused_in_fixed_words_that_never_repeat_it(
    db, make, env, control, routes, caplog, name
):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    body = _bodies()[name]
    reply = routes.call(
        owner,
        "PUT",
        "pypi.org",
        content=body,
        headers={"content-type": "application/json"},
    )
    expected = (
        coding_credentials.TEXT_FIELDS
        if name != "a body over the limit"
        else coding_credentials.TEXT_FIELDS
    )
    assert (reply.status_code, reply.json()) == (422, {"detail": expected}), name
    # Not a part of what was sent comes back, nor reaches a log, and nothing is stored.
    assert SECRET not in reply.text + caplog.text and USERNAME not in reply.text
    assert stored(db, owner) == [] and control.asked == []


@pytest.mark.invariant("INV-COD-29")
def test_a_body_that_does_not_say_how_long_it_is_is_cut_at_the_same_limit(
    db, make, env, control, routes
):
    """A request without a length, as a chunked one is, is read to the limit and no further:
    spaces after a valid credential are no way to a body of any size."""
    owner = make.user()
    document = json.dumps(bearer()).encode()
    padded = document + b" " * (16 * 1024)

    def chunks(data):
        for start in range(0, len(data), 1024):
            yield data[start : start + 1024]

    headers = {"content-type": "application/json"}
    reply = routes.call(
        owner, "PUT", "pypi.org", content=chunks(padded), headers=headers
    )
    assert (reply.status_code, reply.json()) == (
        422,
        {"detail": coding_credentials.TEXT_FIELDS},
    )
    assert stored(db, owner) == []
    # The same credential without the padding, streamed the same way, is stored.
    reply = routes.call(
        owner, "PUT", "pypi.org", content=chunks(document), headers=headers
    )
    assert reply.status_code == 201, reply.text


@pytest.mark.invariant("INV-COD-29")
def test_a_credential_that_cannot_be_read_is_answered_as_missing_and_left_out(
    db, make, env, control, routes, caplog
):
    """The operator changed the deployment's credential key, or lost it: what was stored under
    the old one cannot be read, which is as good as nothing, and the owner can replace or delete it.
    """
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    env(PROJECT_DAVID_CREDENTIAL_KEY=Fernet.generate_key().decode("ascii"))
    reply = routes.call(owner, "GET", "pypi.org")
    assert (reply.status_code, reply.json()) == (404, {"detail": MISSING})
    assert routes.call(owner, "GET").json() == []
    assert coding_credentials.session_credentials(owner.id, ["pypi.org"]) == []
    assert SECRET not in caplog.text
    # The owner stores it again under the key that there is now, and it reads.
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    assert routes.call(owner, "GET", "pypi.org").status_code == 200
    assert coding_credentials.session_credentials(owner.id, ["pypi.org"]) == [
        {
            "host": "pypi.org",
            "header": "authorization",
            "value": "Bearer " + OTHER_SECRET,
        }
    ]
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204


@pytest.mark.invariant("INV-COD-29")
def test_the_routes_are_mounted_and_need_a_key_and_a_stored_value_needs_the_credential_key(
    db, make, env, control, monkeypatch, caplog
):
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    paths = {
        (method, route.path)
        for route in app_routes(app)
        for method in getattr(route, "methods", None) or ()
    }
    for method, path in (
        ("PUT", BASE + "/{host}"),
        ("GET", BASE + "/{host}"),
        ("DELETE", BASE + "/{host}"),
        ("GET", BASE),
    ):
        assert (method, path) in paths, (method, path)
    # The real authentication: no key, no answer; an ordinary key reaches its own.
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get(BASE).status_code == 401
    assert client.put(BASE + "/pypi.org", json=bearer()).status_code == 401
    assert client.delete(BASE + "/pypi.org").status_code == 401
    # Without the deployment's credential key nothing can be stored: a fixed 503 and no row.
    from src.api.entities_api.dependencies import get_api_key

    owner = make.user()
    app.dependency_overrides[get_api_key] = lambda: principal(owner.id)
    env(PROJECT_DAVID_CREDENTIAL_KEY=None)
    caplog.set_level(logging.DEBUG)
    reply = client.put(BASE + "/pypi.org", json=bearer())
    assert (reply.status_code, reply.json()) == (
        503,
        {"detail": coding_credentials.TEXT_UNAVAILABLE},
    )
    assert stored(db, owner) == [] and SECRET not in reply.text + caplog.text


# =================================================================================================
# INV-COD-29  What a session's admission reads, and what the proxy is told when a credential goes
# =================================================================================================


def put(db, owner, host, **fields):
    """Store a credential through the service, as the route does."""
    return coding_credentials.put(db, owner.id, host, **fields)


@pytest.mark.invariant("INV-COD-29")
def test_a_session_reads_the_owners_rows_that_its_snapshot_names_and_no_other(
    db, make, env, control, caplog, credential_key
):
    from src.api.entities_api.services.credential_service import CredentialService

    caplog.set_level(logging.DEBUG)
    env(CODING_EGRESS_CREDENTIALS="20")
    owner, other = make.user(), make.user()
    put(db, owner, "pypi.org", kind="bearer", value=SECRET)
    put(db, owner, REGISTRY, kind="basic", username=USERNAME, value=OTHER_SECRET)
    put(db, owner, "github.com", kind="header", header="X-Index-Token", value=SECRET)
    put(db, other, "pypi.org", kind="bearer", value="theirs-" + OTHER_SECRET)
    asked = ["pypi.org", REGISTRY, "files.pythonhosted.org"]
    assert coding_credentials.session_credentials(owner.id, asked) == [
        {"host": "pypi.org", "header": "authorization", "value": "Bearer " + SECRET},
        {
            "host": REGISTRY,
            "header": "authorization",
            "value": basic(USERNAME, OTHER_SECRET),
        },
    ]
    # Only the hosts that are asked for, and none when none is.
    assert coding_credentials.session_credentials(owner.id, ["github.com"]) == [
        {"host": "github.com", "header": "x-index-token", "value": SECRET}
    ]
    assert coding_credentials.session_credentials(owner.id, []) == []
    assert (
        coding_credentials.session_credentials(owner.id, ["Bad Host", "1.1.1.1"]) == []
    )
    assert coding_credentials.session_credentials(make.user().id, asked) == []
    # At most eight, whatever is asked.
    names = [f"h{index:02d}.example.net" for index in range(10)]
    for name in names:
        put(db, owner, name, kind="bearer", value=SECRET)
    held = coding_credentials.session_credentials(owner.id, names)
    assert [entry["host"] for entry in held] == names[:8]

    # A row that is not what its id says is not used: its payload names another host.
    service = CredentialService(key_provider=lambda: credential_key)
    wrong = coding_credentials.credential_id(owner.id, "crates.io")
    service.create_in_session(
        db=db,
        user_id=owner.id,
        kind="network",
        payload={"host": "github.com", "kind": "bearer", "value": OTHER_SECRET},
        credential_id=wrong,
    )
    db.commit()
    assert coding_credentials.session_credentials(owner.id, ["crates.io"]) == []
    # A row that holds what Core would never store is not used either (a header of the proxy's).
    bad = coding_credentials.credential_id(owner.id, "static.crates.io")
    service.create_in_session(
        db=db,
        user_id=owner.id,
        kind="network",
        payload={
            "host": "static.crates.io",
            "kind": "header",
            "header": "Host",
            "value": OTHER_SECRET,
        },
        credential_id=bad,
    )
    db.commit()
    assert coding_credentials.session_credentials(owner.id, ["static.crates.io"]) == []
    # What a row cannot be read for (the deployment's key changed) is no credential, and its
    # warning says nothing of it.
    env(PROJECT_DAVID_CREDENTIAL_KEY=Fernet.generate_key().decode())
    assert coding_credentials.session_credentials(owner.id, asked) == []
    assert routes_missing(db, owner, "pypi.org")
    env(PROJECT_DAVID_CREDENTIAL_KEY=None)
    assert coding_credentials.session_credentials(owner.id, asked) == []
    for secret in (SECRET, OTHER_SECRET, USERNAME, credential_key):
        assert secret not in caplog.text


def routes_missing(db, owner, host) -> bool:
    try:
        coding_credentials.read(db, owner.id, host)
    except coding_credentials.CredentialFailure as failure:
        return (failure.status_code, failure.text) == (404, MISSING)
    return False


@pytest.mark.invariant("INV-COD-29")
def test_which_hosts_have_a_credential_is_read_from_the_rows_alone(
    db, make, env, control
):
    owner, other = make.user(), make.user()
    put(db, owner, "pypi.org", kind="bearer", value=SECRET)
    put(db, owner, REGISTRY, kind="bearer", value=SECRET)
    put(db, other, "github.com", kind="bearer", value=SECRET)
    asked = ["github.com", REGISTRY, "pypi.org", "pypi.org", "crates.io"]
    assert coding_credentials.present_hosts(db, owner.id, asked) == [
        "pypi.org",
        REGISTRY,
    ]
    assert coding_credentials.present_hosts(db, other.id, asked) == ["github.com"]
    assert coding_credentials.present_hosts(db, owner.id, []) == []
    for nobody in (None, "", 5):
        assert coding_credentials.present_hosts(db, nobody, asked) == []
    # No key, and still the hosts: nothing is decrypted to tell.
    env(PROJECT_DAVID_CREDENTIAL_KEY=None)
    assert coding_credentials.present_hosts(db, owner.id, asked) == [
        "pypi.org",
        REGISTRY,
    ]


@pytest.mark.invariant("INV-COD-29")
def test_the_proxy_is_told_when_a_credential_is_replaced_or_deleted(
    db, make, env, control, routes
):
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    assert routes.put(owner, REGISTRY, **bearer()).status_code == 201
    assert control.asked == []  # a new credential has nothing to drop
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    assert control.asked == [
        {"op": "forget", "owner": digest(owner), "host": "pypi.org"}
    ]
    assert routes.call(owner, "DELETE", REGISTRY).status_code == 204
    assert control.asked[-1] == {
        "op": "forget",
        "owner": digest(owner),
        "host": REGISTRY,
    }
    # A delete of what is not there drops nothing, and a write that is refused changes nothing:
    # the proxy is asked about neither.
    asked = len(control.asked)
    assert routes.call(owner, "DELETE", REGISTRY).status_code == 404
    assert (
        routes.put(owner, "pypi.org", kind="bearer", value="a b\nc").status_code == 422
    )
    assert len(control.asked) == asked
    # What the proxy is asked names the owner as the proxy knows it, never the owner's id.
    assert owner.id not in json.dumps(control.asked)


class FlakyControl(Control):
    """A control socket whose proxy answers nothing the first ``silent`` times it is asked
    (restarting, busy), or refuses every request it is asked."""

    def __init__(self, silent: int = 0, refuses: bool = False):
        super().__init__()
        self.silent = silent
        self.refuses = refuses
        self.timeouts: list = []

    def ask(self, request, timeout=None):
        self.timeouts.append(timeout)
        self.asked.append(dict(request))
        if self.refuses:
            return {"ok": False, "error": "owner"}
        if self.silent > 0:
            self.silent -= 1
            return None
        return {"ok": True, "dropped": 1}


@pytest.fixture
def pauses(monkeypatch):
    """The pauses between a removal's tries, recorded instead of waited."""
    slept: list = []
    monkeypatch.setattr(coding_egress, "_sleep", slept.append)
    return slept


def _flaky(monkeypatch, **kind) -> FlakyControl:
    fake = FlakyControl(**kind)
    monkeypatch.setattr(coding_egress, "_control", lambda environ=None: fake)
    return fake


@pytest.mark.invariant("INV-COD-29")
def test_a_removal_that_the_proxy_did_not_answer_is_tried_again_and_then_said(
    monkeypatch, caplog, pauses
):
    caplog.set_level(logging.DEBUG, logger=coding_egress.log.name)
    owner_id, host = "user_forget_flaky", "pypi.org"
    request = {"op": "forget", "owner": digest(owner_id), "host": host}
    # No answer twice, then one: the removal reached the proxy, after two short pauses, with
    # the same request each time and a wait of a few seconds for each answer.
    fake = _flaky(monkeypatch, silent=2)
    assert coding_egress.forget(owner_id, host) is True
    assert fake.asked == [request] * 3
    assert pauses == list(coding_egress.FORGET_PAUSES) and len(pauses) == 2
    assert fake.timeouts == [coding_egress.FORGET_TRY_SECONDS] * 3
    assert 0 < coding_egress.FORGET_TRY_SECONDS < coding_egress.CONTROL_SECONDS
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    # The first answer ends it: one ask, no pause.
    fake, slept = _flaky(monkeypatch), len(pauses)
    assert coding_egress.forget(owner_id) is True
    assert fake.asked == [{"op": "forget", "owner": digest(owner_id)}]
    assert len(pauses) == slept
    # No answer at all: three tries and no more, then False and one fixed line that names
    # neither the owner nor the host.
    caplog.clear()
    pauses.clear()
    fake = _flaky(monkeypatch, silent=99)
    assert coding_egress.forget(owner_id, host) is False
    assert fake.asked == [request] * coding_egress.FORGET_TRIES == [request] * 3
    assert pauses == list(coding_egress.FORGET_PAUSES)
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warned == [coding_egress.TEXT_FORGET_FAILED]
    assert owner_id not in warned[0] and host not in warned[0]
    # An answer that refuses the request is final: asked once, not again, and said.
    caplog.clear()
    pauses.clear()
    fake = _flaky(monkeypatch, refuses=True)
    assert coding_egress.forget(owner_id, host) is False
    assert fake.asked == [request] and pauses == []
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warned == [coding_egress.TEXT_FORGET_FAILED]


@pytest.mark.invariant("INV-COD-29")
def test_a_removal_the_proxy_cannot_take_never_fails_the_owners_call(
    db, make, env, routes, monkeypatch, pauses
):
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    fake = _flaky(monkeypatch, silent=99)
    # The owner replaces and deletes a credential while the proxy answers nothing: the call
    # succeeds and the row is changed, and the proxy is asked as many times as it may be.
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204
    host = {"host": "pypi.org"}
    request = {"op": "forget", "owner": digest(owner)} | host
    assert fake.asked == [request] * (2 * coding_egress.FORGET_TRIES)
    assert stored(db, owner) == []


@pytest.mark.invariant("INV-COD-29")
def test_a_call_to_the_routes_does_not_need_a_proxy_to_be_there(db, make, env, routes):
    # `env` points the control socket at a directory with none.
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 200
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204
    # With no proxy there is no session that holds a credential: nothing to drop.
    assert coding_egress.forget(owner.id, "pypi.org") is True
    assert coding_egress.forget("", "pypi.org") is True


@pytest.mark.invariant("INV-COD-29")
def test_an_erased_account_loses_its_rows_and_the_proxy_forgets_its_credentials(
    db, make, env, control, routes, erase
):
    owner, other = make.user(), make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    assert routes.put(owner, REGISTRY, **bearer()).status_code == 201
    assert routes.put(other, "pypi.org", **bearer()).status_code == 201
    owner_id = owner.id
    assert erase(owner_id) == (204, None)
    # The proxy is told in the background, once, for the owner and not for a host.
    deadline = time.monotonic() + 10
    while not control.asked and time.monotonic() < deadline:
        time.sleep(0.01)
    assert control.asked == [{"op": "forget", "owner": digest(owner_id)}]
    assert stored(db, owner_id) == []
    assert len(stored(db, other)) == 1
    # Direct quarantine (begin_erasure) also notifies the proxy in the background.
    control.asked.clear()
    other_id = other.id
    assert erase.module.begin_erasure(other_id) == "pending"
    deadline = time.monotonic() + 10
    while not control.asked and time.monotonic() < deadline:
        time.sleep(0.01)
    assert control.asked == [{"op": "forget", "owner": digest(other_id)}]


@pytest.mark.invariant("INV-COD-29")
def test_an_account_that_is_being_erased_stores_nothing_more(
    db, make, env, control, routes
):
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    make.receipt(owner, "pending")
    refused = routes.put(owner, REGISTRY, **bearer())
    assert refused.status_code == 409
    assert len(stored(db, owner)) == 1
    # A pending erasure refuses the write whether or not a row is replaced.
    assert routes.put(owner, "pypi.org", **bearer(OTHER_SECRET)).status_code == 409


# =================================================================================================
# INV-COD-29, INV-COD-30  From the owner's row to the proxy's request, through a call's admission
# =================================================================================================


def _credential_run(db, make, owner, **declared):
    """A coding Run in progress under its attempt, with one open call, whose snapshot declares
    network and the credentials in ``declared``."""
    from projectdavid_common import ValidationInterface
    from projectdavid_orm.enums import StatusEnum
    from src.api.entities_api.harness.session import open_session
    from src.api.entities_api.services.actions_service import ActionService

    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, agent_mode="autonomous")
    run.tools = [
        {"type": "coding", "mode": "build", "network": "allowlist", **declared}
    ]
    db.commit()
    opened = asyncio.run(open_session(run.id, budget=200))
    db.expire_all()
    stored_run = db.get(Run, run.id)
    stored_run.status = StatusEnum.in_progress
    db.commit()
    action = ActionService().create_action(
        ValidationInterface().ActionCreate(
            tool_name="terminal",
            run_id=run.id,
            tool_call_id="call_credentials",
            function_args={"operation": "command"},
        ),
        harness_epoch_id=opened.session.epoch_id,
    )
    ids = dict(run_id=run.id, attempt=opened.session.epoch_id, action_id=action.id)
    db.rollback()
    return SimpleNamespaceLike(**ids)


def _admit(bundle):
    from src.api.entities_api.routers.sandbox_auth_router import _admit_coding_call

    return _admit_coding_call(
        {
            "sub": f"run_{bundle.run_id}",
            "type": "coding",
            "scopes": ["coding"],
            "attempt_id": bundle.attempt,
            "action_id": bundle.action_id,
        }
    )


class SimpleNamespaceLike:
    def __init__(self, **values):
        self.__dict__.update(values)


@pytest.mark.invariant("INV-COD-29", "INV-COD-30")
def test_admission_hands_the_proxy_the_credentials_that_the_snapshot_names_and_the_sandbox_none(
    db, make, env, routes, proxy, upstream, caplog
):
    caplog.set_level(logging.DEBUG)
    env(CODING_EGRESS_CONTROL_DIR=str(proxy.control_dir))
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    registry = {"kind": "basic", "username": USERNAME, "value": OTHER_SECRET}
    assert routes.put(owner, REGISTRY, **registry).status_code == 201
    unnamed = {
        "kind": "header",
        "header": "X-Index-Token",
        "value": "unnamed-" + SECRET,
    }
    assert routes.put(owner, "github.com", **unnamed).status_code == 201
    bundle = _credential_run(
        db,
        make,
        owner,
        allowed_hosts=[REGISTRY],
        credentials=["pypi.org", REGISTRY],
    )

    admitted = _admit(bundle)
    egress = admitted["egress"]
    assert egress["network"] == "allowlist" and REGISTRY in egress["hosts"]
    assert set(egress) == {"network", "hosts", "socket"}
    # What the sandbox service is told names no credential, no value and no host that has one.
    told = json.dumps(admitted)
    for secret in (SECRET, OTHER_SECRET, USERNAME, "unnamed-"):
        assert secret not in told
    assert "credential" not in told and "authorization" not in told.lower()
    # The proxy holds the two that the snapshot names, for the owner whom it knows by a hash.
    session = proxy.proxy.sessions[egress["socket"]]
    assert session.owner == digest(owner) and sorted(session.credentials) == [
        "pypi.org",
        REGISTRY,
    ]
    # And its requests carry them: the right one to each host, none to the other hosts.
    for host in ("pypi.org", REGISTRY, "github.com", "files.pythonhosted.org"):
        assert fetch(proxy, egress["socket"], host).status == 200
    assert upstream.of("pypi.org")[0].headers["authorization"] == "Bearer " + SECRET
    assert upstream.of(REGISTRY)[0].headers["authorization"] == basic(
        USERNAME, OTHER_SECRET
    )
    for host in ("github.com", "files.pythonhosted.org"):
        assert not {"authorization", "x-index-token"} & set(
            upstream.of(host)[0].headers
        )

    # The next call of the attempt hands over what the rows hold then: the socket is kept, a
    # replaced credential is in effect, a deleted one is gone.
    assert routes.put(owner, "pypi.org", **bearer("new-" + SECRET)).status_code == 200
    assert session.credentials.keys() == {REGISTRY}  # dropped at once, before any call
    assert _admit(bundle)["egress"]["socket"] == egress["socket"]
    assert session.credentials["pypi.org"].value == "Bearer new-" + SECRET
    assert routes.call(owner, "DELETE", REGISTRY).status_code == 204
    assert sorted(session.credentials) == ["pypi.org"]
    assert _admit(bundle)["egress"]["socket"] == egress["socket"]
    assert sorted(session.credentials) == ["pypi.org"]
    # With the operator's count at 0 the policy names none: nothing is handed over, and the
    # session that held one holds none after its next call.
    env(CODING_EGRESS_CREDENTIALS="0")
    assert _admit(bundle)["egress"]["socket"] == egress["socket"]
    assert session.credentials == {}
    for secret in (SECRET, OTHER_SECRET, USERNAME):
        assert secret not in caplog.text


@pytest.mark.invariant("INV-COD-29")
def test_a_run_that_names_no_credential_is_handed_none_and_asks_for_none(
    db, make, env, routes, proxy, upstream, monkeypatch
):
    env(CODING_EGRESS_CONTROL_DIR=str(proxy.control_dir))
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    asked = []
    monkeypatch.setattr(
        coding_credentials,
        "session_credentials",
        lambda *args: asked.append(args) or [],
    )
    # The owner has a credential for the host, and the Run does not name it.
    bundle = _credential_run(db, make, owner)
    socket_name = _admit(bundle)["egress"]["socket"]
    assert asked == []
    assert proxy.proxy.sessions[socket_name].credentials == {}
    assert fetch(proxy, socket_name, "pypi.org").status == 200
    assert "authorization" not in upstream.seen[0].headers


@pytest.mark.invariant("INV-COD-29")
def test_the_instruction_block_names_the_hosts_that_carry_the_owners_credential_and_never_a_value(
    db, make, env, routes
):
    owner = make.user()
    assert routes.put(owner, "pypi.org", **bearer()).status_code == 201
    assert routes.put(owner, REGISTRY, **bearer(OTHER_SECRET)).status_code == 201
    # The owner has one for a host of the list that the Run does not name: not said to carry it.
    assert routes.put(owner, "files.pythonhosted.org", **bearer()).status_code == 201
    bundle = _credential_run(
        db,
        make,
        owner,
        allowed_hosts=[REGISTRY],
        credentials=["pypi.org", REGISTRY, "github.com"],
    )
    loaded = coding_tool.load_run_declaration(bundle.run_id)
    # `github.com` is named, and the owner has no credential for it: it is not said to have one.
    assert loaded["credential_hosts"] == ["pypi.org", REGISTRY]
    line = coding_tool.network_line(loaded)
    assert (
        "adds the owner's own credential to requests for pypi.org, " + REGISTRY in line
    )
    assert "put one in a URL" in line
    assert SECRET not in line and OTHER_SECRET not in line
    # With the operator's setting at 0, or no row, the line says nothing of a credential.
    assert routes.call(owner, "DELETE", "pypi.org").status_code == 204
    assert routes.call(owner, "DELETE", REGISTRY).status_code == 204
    again = coding_tool.load_run_declaration(bundle.run_id)
    assert again["credential_hosts"] == []
    assert "credential" not in coding_tool.network_line(again).replace(
        "no credential can be sent", ""
    )
    env(CODING_EGRESS_CREDENTIALS="0")
    off = coding_tool.load_run_declaration(bundle.run_id)
    assert "credential_hosts" not in off
    assert coding_tool.network_line(off).count("credential") == 1
    # A Run that names none is as it was.
    plain = coding_tool.load_run_declaration(_credential_run(db, make, owner).run_id)
    assert "credential_hosts" not in plain


class AdmissionControl:
    """The proxy's control socket for ``session_egress``: keeps the requests and answers with
    a socket name, or with nothing."""

    def __init__(self, answer=None):
        self.answer = {"ok": True, "session": "a" * 32} if answer is None else answer
        self.asked: list[dict] = []

    def present(self) -> bool:
        return True

    def ask(self, request):
        self.asked.append(json.loads(json.dumps(request)))
        return self.answer or None


@pytest.mark.invariant("INV-COD-29")
def test_session_egress_hands_over_credentials_only_for_hosts_that_the_policy_names(
    monkeypatch,
):
    control = AdmissionControl()
    monkeypatch.setattr(coding_egress, "_control", lambda environ=None: control)
    entries = [{"host": "pypi.org", "header": "authorization", "value": "Bearer x"}]
    reads: list[tuple] = []

    def read(owner_id, hosts):
        reads.append((owner_id, list(hosts)))
        return entries

    def admit(policy, **options):
        control.asked.clear()
        return coding_egress.session_egress(
            policy, owner_id="owner_x", run_id="run_1", attempt_id="ep_1", **options
        )

    hosts = ["pypi.org", "github.com"]
    named = {"network": "allowlist", "hosts": hosts, "credentials": ["pypi.org"]}
    answer = admit(named, credentials=read)
    assert answer == {"network": "allowlist", "hosts": hosts, "socket": "a" * 32}
    (asked,) = control.asked
    assert asked["credentials"] == entries and asked["hosts"] == hosts
    assert reads == [("owner_x", ["pypi.org"])]
    assert "credentials" not in json.dumps(answer) and "Bearer" not in json.dumps(
        answer
    )
    # A policy that names none asks for none and hands over none.
    reads.clear()
    for policy in (
        {"network": "allowlist", "hosts": hosts},
        {"network": "allowlist", "hosts": hosts, "credentials": []},
    ):
        admit(policy, credentials=read)
        assert "credentials" not in control.asked[0] and reads == []
    # Without a reader, or for a policy of no network, nothing is handed over.
    admit(named)
    assert "credentials" not in control.asked[0]
    assert admit({"network": "none"}, credentials=read) == {"network": "none"}
    assert reads == []
    # A proxy that gives no socket leaves the session without network, and says nothing more.
    control.answer = {"ok": False, "error": "credentials"}
    unavailable = admit(named, credentials=read)
    assert unavailable == {"network": "unavailable"}
    assert "Bearer" not in json.dumps(unavailable)
