"""Coding agent context, the egress proxy's cache of anonymous downloads (specs/016-coding-agent,
task T083): INV-COD-31.

With a cache of the operator's size, a download that a session made anonymously and whose host
made it fit to keep is kept in the proxy's memory and answered, while it is fresh, to the same
owner's later sessions (contracts/egress-and-abuse.md, section 9). Two kinds of proof, each over
production code:

* The pure rules of ``src.api.entities_api.egress.cache``: the key of a request, how long an
  answer may be kept, what it costs and who loses room first, with a clock that the test moves.
* The egress proxy itself, in this process on a scratch run directory exactly as
  ``test_coding_egress.py`` runs it (its fixtures are repeated here: a test module imports
  nothing of another). A client in the test speaks to a session's socket as the guest's relay
  does, and an HTTPS server on loopback stands in for the internet: it answers each request in
  the way that its query asks for, and counts every request that reaches it, which is how a test
  sees that an answer came from the cache and not from the host.
"""

from __future__ import annotations

import ast
import asyncio
import datetime
import hashlib
import http.client
import http.server
import json
import logging
import secrets
import shutil
import socket
import ssl
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from src.api.entities_api.egress import __main__ as egress_main
from src.api.entities_api.egress import cache as egress_cache
from src.api.entities_api.egress import credentials as wire_rules
from src.api.entities_api.egress import rules
from src.api.entities_api.egress.ca import EgressCA, create_ca
from src.api.entities_api.egress.cache import EgressCache
from src.api.entities_api.egress.policy import EgressConfigError
from src.api.entities_api.egress.proxy import EgressProxy
from src.api.entities_api.egress.settings import (
    EgressBounds,
    ProxySettings,
    proxy_settings_from_env,
)
from src.api.entities_api.outbound.private import parse_private_origins

MIB = 1024 * 1024
OWNER = "owner_cache_a"
OWNER_HASH = hashlib.sha256(OWNER.encode()).hexdigest()
OTHER_OWNER_HASH = hashlib.sha256(b"owner_cache_b").hexdigest()
#: An owner's own registry: an exact name that the owner adds to a session's list.
REGISTRY = "registry.owner-example.net"
LISTED = (
    "pypi.org",
    "files.pythonhosted.org",
    "registry.npmjs.org",
    "github.com",
    "private.example",
    REGISTRY,
)
#: A host of the operator's private origins (T058), as the operator's setting lists it.
PRIVATE_NAME = "pypi.internal.example"
PRIVATE_SETTING = json.dumps({f"https://{PRIVATE_NAME}": ["10.20.0.0/24"]})
#: Strings that a request carries in its path, query, headers and body; no log line holds one.
PATH_CANARY = "canary-cache-path-3d1f"
QUERY_CANARY = "canary-cache-query-8a2e"
HEADER_CANARY = "canary-cache-header-61b0"
TEXT = {code: text for code, (_status, text) in rules.ANSWERS.items()}
#: A cache that holds sixteen megabytes: an owner's share is four, and one body at most that
#: less its overhead.
CACHE = 16 * MIB
ONE_OWNER = CACHE // 4
OBJECT = ONE_OWNER - egress_cache.OVERHEAD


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
    directory = tmp_path_factory.mktemp("cache-pki")
    public_root = create_ca("Invariant suite public root")
    certificate, key = _issue(public_root, list(LISTED) + [PRIVATE_NAME])
    (directory / "upstream.pem").write_bytes(certificate + key)
    (directory / "public-root.pem").write_bytes(public_root[0])
    return _Namespace(
        directory=directory,
        egress=create_ca(),
        upstream_chain=directory / "upstream.pem",
        public_root=directory / "public-root.pem",
    )


# --- the upstream: an HTTPS server on loopback that answers as each request's query asks ------


@dataclass
class Seen:
    method: str
    path: str
    headers: dict


class Upstream:
    """``GET /file/<name>?<options>``: a 200 whose body names how many times this exact path
    was asked (``v3:/file/x``), so that a test tells a new answer from one that it has read
    before, with ``public, max-age=300`` unless an option says otherwise.

    Options: ``cc`` (the whole Cache-Control, empty for none), ``vary``, ``cookie``, ``age``,
    ``enc`` (a Content-Encoding), ``status``, ``size`` (that many more bytes of body),
    ``chunked``, ``eof`` (a body that the connection's end delimits), ``cut`` (a body that ends
    before its length). The count is of the requests for that name, method and path."""

    def __init__(self, chain: Path):
        self.seen: list[Seen] = []
        self.serial: dict[str, int] = {}
        #: Called with the path of a request that arrived, before it is answered.
        self.before_answer = lambda path: None
        upstream = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return None

            def do_GET(self):  # noqa: N802 - the server's own name
                headers = {name.lower(): value for name, value in self.headers.items()}
                upstream.seen.append(Seen(self.command, self.path, headers))
                split = urllib.parse.urlsplit(self.path)
                options = {
                    name: values[0]
                    for name, values in urllib.parse.parse_qs(
                        split.query, keep_blank_values=True
                    ).items()
                }
                counted = (headers.get("host"), self.command, self.path)
                count = upstream.serial[counted] = upstream.serial.get(counted, 0) + 1
                upstream.before_answer(self.path)
                body = f"v{count}:{split.path}".encode() + b"." * int(
                    options.get("size", "0")
                )
                self.send_response(int(options.get("status", "200")))
                cache_control = options.get("cc", "public, max-age=300")
                if cache_control:
                    self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("ETag", '"e1"')
                self.send_header("X-Hidden", "from-the-host")
                for option, name in (
                    ("vary", "Vary"),
                    ("age", "Age"),
                    ("enc", "Content-Encoding"),
                ):
                    if option in options:
                        self.send_header(name, options[option])
                if "cookie" in options:
                    self.send_header("Set-Cookie", "session=1")
                if "chunked" in options:
                    self.send_header("Transfer-Encoding", "chunked")
                elif "eof" in options:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                else:
                    length = len(body) + (1000 if "cut" in options else 0)
                    self.send_header("Content-Length", str(length))
                self.end_headers()
                if self.command == "HEAD":
                    return
                if "chunked" in options:
                    for start in range(0, len(body), 7):
                        piece = body[start : start + 7]
                        self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                    self.wfile.write(b"0\r\n\r\n")
                    return
                self.wfile.write(body)
                if "cut" in options:
                    self.wfile.flush()
                    self.close_connection = True
                    self.connection.close()

            do_HEAD = do_GET

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(chain))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def asked(self, path: str | None = None, host: str | None = None) -> int:
        """How many requests reached the host (for one path, and one name, if given)."""
        return len(
            [
                seen
                for seen in self.seen
                if (path is None or seen.path == path)
                and (host is None or seen.headers.get("host") == host)
            ]
        )


@pytest.fixture
def upstream(pki):
    server = Upstream(pki.upstream_chain)
    try:
        yield server
    finally:
        server.close()


# --- DNS and principle VI, scripted and counted ------------------------------------------------


class Resolver:
    """Answers loopback for every name, and counts every ask."""

    def __init__(self):
        self.asked: list[str] = []

    async def __call__(self, host: str) -> str:
        self.asked.append(host)
        return "127.0.0.1"


class PrivateResolver:
    """Stands in for DNS and principle VI's check of an operator's private origin (T058)."""

    async def __call__(self, host: str, networks) -> str:
        return "127.0.0.1"


@pytest.fixture
def resolver():
    return Resolver()


class Clock:
    """A clock that only the test moves: the cache's lifetimes are read from it."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def move(self, seconds: float) -> None:
        self.now += seconds


# --- the proxy in its own loop, and a guest that speaks to a session's socket -------------------


def attempt_key() -> str:
    """A key of Core's for an attempt's socket: a digest of the Run, then of the attempt."""
    return secrets.token_hex(16) + ":" + secrets.token_hex(16)


class Proxy:
    def __init__(
        self, pki, upstream: Upstream, bounds: EgressBounds, resolve, **options
    ):
        self.run_dir = Path(tempfile.mkdtemp(prefix="cache-run-"))
        self.control_dir = Path(tempfile.mkdtemp(prefix="cache-control-"))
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

    def core(self, request: dict) -> dict:
        """A request of Core, on its own control socket."""
        return self.run(self.proxy.core_command(request))

    def open(
        self, hosts=LISTED, owner=OWNER_HASH, key=None, private=None, credentials=None
    ) -> str:
        """A session's socket, as Core opens it for an attempt: a new one each time, like a
        new Run's."""
        request = {
            "op": "open",
            "key": key or attempt_key(),
            "owner": owner,
            "hosts": list(hosts),
        }
        if private is not None:
            request["private"] = list(private)
        if credentials is not None:
            request["credentials"] = credentials
        answer = self.core(request)
        assert answer.get("ok") is True and answer.get("session"), answer
        return answer["session"]

    def directory(self, session: str) -> Path:
        return self.run_dir / "sessions" / session

    def totals(self, session: str) -> dict:
        return self.proxy.sessions[session].totals()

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

    def start(
        bounds: EgressBounds = EgressBounds(), cache="default", **options
    ) -> Proxy:
        if cache == "default":
            cache = EgressCache(CACHE)
        proxy = Proxy(pki, upstream, bounds, resolver, cache=cache, **options)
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
        path: str = "/file/a",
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


def fetch(proxy: Proxy, session: str, host: str = "github.com", **request) -> Answer:
    """One request in a tunnel of its own."""
    tunnel = Tunnel(proxy, session, f"{host}:443")
    try:
        if tunnel.tls is None:
            return tunnel.connect
        return tunnel.request(**request)
    finally:
        tunnel.close()


def settled(cache: EgressCache, path: str, host: str = "github.com", owner: str = OWNER_HASH):
    """Waits until the proxy has kept the answer for ``path``: it keeps it a moment after the
    guest has read the last of it, and a test that moves the clock or reads the cache waits."""
    key = (owner, host, path, "", "")
    deadline = time.monotonic() + 10
    while key not in cache.entries and time.monotonic() < deadline:
        time.sleep(0.005)
    assert key in cache.entries, "the answer was not kept"


def asking(host: str, *extra: tuple[str, str]) -> list[tuple[str, str]]:
    """The headers of a plain request for ``host``, and the extra ones."""
    return [("Host", host), *extra]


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


# =================================================================================================
# INV-COD-31  A kept answer is one owner's, fit to keep, bounded, and answers after every check
# =================================================================================================


@pytest.mark.invariant("INV-COD-31")
def test_a_download_is_kept_and_given_again_to_the_same_owners_later_sessions(
    proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    first = proxy.open()
    answer = fetch(proxy, first, "github.com", path="/file/a", headers=asking("github.com"))
    assert answer.status == 200 and answer.text.startswith("v1:/file/a")
    assert upstream.asked() == 1
    second = proxy.open()
    again = fetch(proxy, second, "github.com", path="/file/a", headers=asking("github.com"))
    assert again.status == 200 and again.body == answer.body
    assert upstream.asked() == 1  # the host was not asked again
    assert int(again.headers["age"]) >= 0
    assert again.headers["content-length"] == str(len(again.body))
    assert again.headers["etag"] == '"e1"'
    assert again.headers["content-type"] == "application/octet-stream"
    assert again.headers["cache-control"] == "public, max-age=300"
    assert "x-hidden" not in again.headers and "server" not in again.headers
    lines = request_lines(caplog, at_least=2)
    assert [line["outcome"] for line in lines] == ["forwarded", "cached"]
    assert lines[1]["status"] == 200 and lines[1]["host"] == "github.com"


# --- the pure rules: what a request's key is, and how long an answer may be kept ----------------


def _pairs(headers):
    return [(name, value) for name, value in headers]


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize(
    ("headers", "kept"),
    [
        # What an answer names, read as a shared cache reads it.
        ([("cache-control", "max-age=60")], (60, 0)),
        ([("cache-control", "public, max-age=60")], (60, 0)),
        ([("cache-control", "MAX-AGE=60")], (60, 0)),
        ([("cache-control", 'max-age="60"')], (60, 0)),
        ([("cache-control", "max-age = 60")], (60, 0)),
        ([("cache-control", "max-age=60, s-maxage=120")], (120, 0)),
        ([("cache-control", "s-maxage=30, max-age=600")], (30, 0)),
        ([("cache-control", "public"), ("cache-control", "max-age=60")], (60, 0)),
        ([("cache-control", "max-age=60"), ("expires", "Thu, 01 Dec 2030 00:00:00 GMT")], (60, 0)),
        # Less the age that its host (or a cache before this one) already gave it.
        ([("cache-control", "max-age=60"), ("age", "10")], (50, 10)),
        ([("cache-control", "max-age=60"), ("age", "59")], (1, 59)),
        ([("cache-control", "s-maxage=60, max-age=600"), ("age", "10")], (50, 10)),
        # Never for longer than an hour, whatever it says (and a number of any size is a number).
        ([("cache-control", "max-age=3600")], (3600, 0)),
        ([("cache-control", "max-age=3601")], (3600, 0)),
        ([("cache-control", "max-age=365000000, immutable, public")], (3600, 0)),
        ([("cache-control", "max-age=99999999999")], (3600, 0)),
        ([("cache-control", "max-age=7200"), ("age", "3700")], (3500, 3700)),
        # It may vary by what the key holds and by Authorization (no request that is served or kept
        # has one), and by nothing else.
        ([("cache-control", "max-age=60"), ("vary", "Accept")], (60, 0)),
        ([("cache-control", "max-age=60"), ("vary", "accept-encoding, Accept")], (60, 0)),
        ([("cache-control", "max-age=60"), ("vary", "")], (60, 0)),
        ([("cache-control", "max-age=60"), ("vary", "Accept"), ("vary", "Accept-Encoding")], (60, 0)),
        ([("cache-control", "max-age=300"), ("vary", "Authorization,Accept-Encoding")], (300, 0)),
        ([("cache-control", "max-age=60"), ("vary", "AUTHORIZATION")], (60, 0)),
        # A cookie that it sets is not handed on (the proxy gives a guest none and asks without the
        # guest's), so it makes no difference: npm's registry and Maven Central set one on every answer.
        ([("cache-control", "public, max-age=300"), ("set-cookie", "__cf_bm=a; HttpOnly")], (300, 0)),
        ([("cache-control", "max-age=60"), ("set-cookie2", "a=b")], (60, 0)),
    ],
)
def test_an_answer_is_kept_for_the_lifetime_its_host_named_and_never_over_an_hour(
    headers, kept
):
    assert egress_cache.lifetime(200, headers) == kept


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize(
    ("status", "headers"),
    [
        # Only a 200 is kept, whatever else it says.
        (201, [("cache-control", "max-age=60")]),
        (203, [("cache-control", "max-age=60")]),
        (204, [("cache-control", "max-age=60")]),
        (206, [("cache-control", "max-age=60")]),
        (301, [("cache-control", "max-age=60")]),
        (302, [("cache-control", "max-age=60")]),
        (304, [("cache-control", "max-age=60")]),
        (404, [("cache-control", "max-age=60")]),
        (500, [("cache-control", "max-age=60")]),
        # A lifetime that was not named is not guessed.
        (200, []),
        (200, [("cache-control", "public")]),
        (200, [("cache-control", "immutable")]),
        (200, [("expires", "Thu, 01 Dec 2030 00:00:00 GMT")]),
        (200, [("last-modified", "Wed, 21 Oct 2015 07:28:00 GMT")]),
        (200, [("cache-control", "max-age=0")]),
        (200, [("cache-control", "s-maxage=0, max-age=60")]),
        (200, [("cache-control", "max-age=60"), ("age", "60")]),
        (200, [("cache-control", "max-age=60"), ("age", "61")]),
        (200, [("cache-control", "max-age=60"), ("age", "-1")]),
        (200, [("cache-control", "max-age=60"), ("age", "soon")]),
        (200, [("cache-control", "max-age=60"), ("age", "")]),
        # A lifetime that is not a number is none, and the first word of the other is not read.
        (200, [("cache-control", "max-age=-5")]),
        (200, [("cache-control", "max-age=1.5")]),
        (200, [("cache-control", "max-age=")]),
        (200, [("cache-control", "max-age")]),
        (200, [("cache-control", "max-age=sixty")]),
        (200, [("cache-control", "max-age=\u0661\u0662")]),
        (200, [("cache-control", "s-maxage=abc, max-age=60")]),
        # Said twice: not read.
        (200, [("cache-control", "max-age=60, max-age=90")]),
        (200, [("cache-control", "max-age=60"), ("cache-control", "max-age=60")]),
        # What must not be stored, or is for one client.
        (200, [("cache-control", "no-store, max-age=60")]),
        (200, [("cache-control", "no-cache, max-age=60")]),
        (200, [("cache-control", "private, max-age=60")]),
        (200, [("cache-control", "max-age=60, PRIVATE")]),
        (200, [("cache-control", 'no-cache="set-cookie", max-age=60')]),
        (200, [("cache-control", "max-age=60"), ("cache-control", "no-store")]),
        # It varies by something that the key does not hold, or by anything.
        (200, [("cache-control", "max-age=60"), ("vary", "*")]),
        (200, [("cache-control", "max-age=60"), ("vary", "User-Agent")]),
        (200, [("cache-control", "max-age=60"), ("vary", "Cookie")]),
        (200, [("cache-control", "max-age=60"), ("vary", "Accept, Cookie")]),
        (200, [("cache-control", "max-age=60"), ("vary", "Accept"), ("vary", "Origin")]),
    ],
)
def test_an_answer_that_is_not_fit_to_keep_has_no_lifetime(status, headers):
    assert egress_cache.lifetime(status, headers) is None


@pytest.mark.invariant("INV-COD-31")
def test_the_bounds_of_the_cache_are_the_ones_the_contract_names():
    assert egress_cache.MAX_CACHE_MB == 4096
    assert egress_cache.MAX_OBJECT == 64 * MIB
    assert egress_cache.MAX_LIFETIME == 3600
    assert egress_cache.OWNER_PARTS == 4
    assert egress_cache.SWEEP_SECONDS == 60
    assert egress_cache.MAX_TARGET == 2048 and egress_cache.MAX_FIELD == 256
    assert egress_cache.OVERHEAD == 1024
    assert egress_cache.VARIED == {"accept", "accept-encoding"}
    assert egress_cache.ANSWER_VARIES == {"accept", "accept-encoding", "authorization"}
    assert egress_cache.KEPT_HEADERS == {
        "cache-control",
        "content-disposition",
        "content-encoding",
        "content-language",
        "content-type",
        "date",
        "etag",
        "expires",
        "last-modified",
        "vary",
    }
    assert egress_cache.UNCACHED_REQUEST == {
        "authorization",
        "cache-control",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "pragma",
        "proxy-authorization",
        "range",
    }
    small = EgressCache(4 * MIB)
    assert small.owner_limit == MIB and small.object_limit == MIB - 1024
    huge = EgressCache(4096 * MIB)
    assert huge.owner_limit == 1024 * MIB and huge.object_limit == 64 * MIB


def _key(method="GET", target="/a", headers=(), owner="o", host="github.com"):
    return egress_cache.request_key(owner, host, method, target, _pairs(headers))


@pytest.mark.invariant("INV-COD-31")
def test_the_key_of_a_request_is_its_owner_host_target_and_the_two_headers_an_answer_varies_by():
    assert _key() == ("o", "github.com", "/a", "", "")
    assert _key(headers=[("accept", "text/html")]) == ("o", "github.com", "/a", "text/html", "")
    assert _key(headers=[("accept-encoding", "gzip")]) == ("o", "github.com", "/a", "", "gzip")
    assert _key(
        headers=[("accept", " text/html "), ("accept-encoding", " gzip, br ")]
    ) == ("o", "github.com", "/a", "text/html", "gzip, br")
    # What changes the key: each part of it.
    base = _key()
    assert len({base, _key(owner="p"), _key(host="files.pythonhosted.org"), _key(target="/b"),
                _key(target="/a?x=1"), _key(headers=[("accept", "x")]),
                _key(headers=[("accept-encoding", "x")])}) == 7
    # What does not: the other headers of a request.
    assert _key(headers=[("user-agent", "pip/24"), ("x-any", "1"), ("host", "github.com"),
                         ("connection", "keep-alive"), ("cookie", "a=b")]) == base
    # The headers that name the key may be written once each, in a sane length.
    assert _key(headers=[("accept", "a"), ("accept", "b")]) is None
    assert _key(headers=[("accept-encoding", "a"), ("accept-encoding", "b")]) is None
    assert _key(headers=[("accept", "a" * 256)]) is not None
    assert _key(headers=[("accept", "a" * 257)]) is None
    assert _key(headers=[("accept-encoding", "a" * 256)]) is not None
    assert _key(headers=[("accept-encoding", "a" * 257)]) is None
    assert _key(target="/" + "a" * 2047) is not None
    assert _key(target="/" + "a" * 2048) is None


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize("method", ["HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "CONNECT", "get"])
def test_only_a_get_has_a_key(method):
    assert _key(method=method) is None


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize(
    "header",
    [
        "authorization",
        "proxy-authorization",
        "cache-control",
        "pragma",
        "range",
        "if-match",
        "if-none-match",
        "if-modified-since",
        "if-unmodified-since",
        "if-range",
    ],
)
def test_a_request_that_asks_something_of_a_cache_has_no_key(header):
    assert _key(headers=[(header, "x")]) is None
    assert _key(headers=[("accept", "a"), (header, "x")]) is None


# --- what is kept, for whom, and how much: the cache without a proxy --------------------------------


def head(max_age=60, length=None, **more):
    """The head of an answer as the proxy's HTTP library hands it over (bytes)."""
    pairs = [(b"cache-control", f"max-age={max_age}".encode()), (b"content-type", b"text/plain")]
    if length is not None:
        pairs.append((b"content-length", str(length).encode()))
    pairs += [(name.encode(), value.encode()) for name, value in more.items()]
    return pairs


def keep(cache, key, body=b"payload", max_age=60, status=200, declared=True, **more):
    """An answer arriving through a capture, as the proxy does it; whether it was kept."""
    capture = cache.begin(key)
    capture.response(
        status, head(max_age, len(body) if declared else None, **more)
    )
    for start in range(0, len(body), 4096):
        capture.add(body[start : start + 4096])
    kept = capture.finish()
    capture.close()
    return kept


def entry_key(owner="a", name="x", host="github.com"):
    return (owner, host, f"/{name}", "", "")


@pytest.mark.invariant("INV-COD-31")
def test_a_kept_answer_is_given_back_with_its_age_while_it_is_fresh_and_not_after():
    clock = Clock()
    cache = EgressCache(4 * MIB, clock=clock)
    assert cache.get(entry_key()) is None
    kept = {
        "ETag": '"e"',
        "Content-Language": "en",
        "Content-Disposition": "inline",
        "Content-Encoding": "gzip",
        "Last-Modified": "Wed, 21 Oct 2015 07:28:00 GMT",
        "Expires": "Thu, 22 Oct 2015 07:28:00 GMT",
        "Date": "Thu, 22 Oct 2015 07:00:00 GMT",
        "Vary": "Accept-Encoding",
    }
    given = {"X-Other": "no", "Server": "no", "Set-Cookie-Not": "no", "Content-Length": "5"}
    assert keep(cache, entry_key(), b"hello", max_age=60, **kept, **given)
    clock.move(10)
    hit = cache.get(entry_key())
    assert hit.body == b"hello"
    assert dict(hit.headers) == {
        "cache-control": "max-age=60",
        "content-type": "text/plain",
        **{name.lower(): value for name, value in kept.items()},
        "age": "10",
    }
    assert hit.headers[-1] == ("age", "10")
    clock.move(49)
    assert dict(cache.get(entry_key()).headers)["age"] == "59"
    assert len(cache) == 1
    clock.move(1)  # sixty seconds: the lifetime is over
    assert cache.get(entry_key()) is None
    assert len(cache) == 0 and cache.used == 0 and cache.owned == {}


@pytest.mark.invariant("INV-COD-31")
def test_the_age_that_its_host_gave_an_answer_is_kept_and_grows():
    clock = Clock()
    cache = EgressCache(4 * MIB, clock=clock)
    assert keep(cache, entry_key(), b"hello", max_age=60, Age="25")
    clock.move(5)
    assert dict(cache.get(entry_key()).headers)["age"] == "30"
    clock.move(29)
    assert cache.get(entry_key()) is not None  # 35 seconds of the 60 are left from 25
    clock.move(1)
    assert cache.get(entry_key()) is None


@pytest.mark.invariant("INV-COD-31")
def test_an_answer_is_kept_only_when_it_arrived_whole_within_one_objects_limit():
    cache = EgressCache(4 * MIB)
    limit = cache.object_limit
    assert keep(cache, entry_key(name="at"), b"x" * limit)
    assert not keep(cache, entry_key(name="over"), b"x" * (limit + 1))
    assert cache.get(entry_key(name="over")) is None
    # Its length said first: nothing is held for an answer that cannot be kept.
    capture = cache.begin(entry_key(name="declared"))
    capture.response(200, head(60, limit + 1))
    capture.add(b"x" * 10)
    assert cache.pending == 0 and capture.finish() is False
    # A body that is not as long as it said is not kept.
    capture = cache.begin(entry_key(name="short"))
    capture.response(200, head(60, 10))
    capture.add(b"x" * 9)
    assert capture.finish() is False and cache.pending == 0
    capture = cache.begin(entry_key(name="long"))
    capture.response(200, head(60, 10))
    capture.add(b"x" * 11)
    assert capture.finish() is False
    # Without a length it must be chunked: an answer that the connection's end delimits cannot
    # be told from one that was cut.
    assert not keep(cache, entry_key(name="eof"), b"abc", declared=False)
    assert keep(cache, entry_key(name="chunks"), b"abc", declared=False, **{"Transfer-Encoding": "chunked"})
    assert cache.get(entry_key(name="chunks")).body == b"abc"
    assert keep(cache, entry_key(name="cased"), b"abc", declared=False, **{"Transfer-Encoding": "Chunked"})
    assert not keep(cache, entry_key(name="gz"), b"abc", declared=False, **{"Transfer-Encoding": "gzip"})
    # A length that is not a number is none.
    capture = cache.begin(entry_key(name="odd"))
    capture.response(200, head(60) + [(b"content-length", b"abc")])
    assert capture.active is False


@pytest.mark.invariant("INV-COD-31")
def test_a_capture_holds_nothing_unless_its_head_made_the_answer_fit_to_keep():
    cache = EgressCache(4 * MIB)
    capture = cache.begin(entry_key())
    capture.add(b"before any head")
    assert cache.pending == 0 and capture.finish() is False
    capture.response(404, head(60, 3))
    capture.add(b"abc")
    assert cache.pending == 0 and not capture.active and capture.finish() is False
    capture.response(200, head(60, 3))
    capture.add(b"abc")
    assert cache.pending == 3 and capture.active
    # A second head starts the capture over.
    capture.response(200, head(60, 2))
    assert cache.pending == 0 and capture.size == 0 and capture.chunks == []
    capture.add(b"ab")
    assert capture.finish() is True and cache.pending == 0
    assert cache.get(entry_key()).body == b"ab"
    # Closed before its end, it leaves nothing, and closing twice is no harm.
    capture = cache.begin(entry_key(name="cut"))
    capture.response(200, head(60, 100))
    capture.add(b"x" * 40)
    assert cache.pending == 40
    capture.close()
    capture.close()
    assert cache.pending == 0 and cache.get(entry_key(name="cut")) is None
    assert capture.finish() is False
    # A chunked answer has no length to tell a cut from a whole one: once it is let go, whether it
    # was closed or grew past what an object may hold, it takes no more pieces and keeps nothing.
    chunked = {"Transfer-Encoding": "chunked"}
    capture = cache.begin(entry_key(name="closed"))
    capture.response(200, head(60, None, **chunked))
    capture.add(b"abc")
    capture.close()
    capture.add(b"def")
    assert not capture.active and capture.size == 0 and cache.pending == 0
    assert capture.finish() is False and cache.get(entry_key(name="closed")) is None
    capture = cache.begin(entry_key(name="grown"))
    capture.response(200, head(60, None, **chunked))
    capture.add(b"x" * cache.object_limit)
    assert capture.active and cache.pending == cache.object_limit
    capture.add(b"y")
    assert not capture.active and cache.pending == 0
    capture.add(b"the tail")
    assert capture.size == 0 and cache.pending == 0 and capture.chunks == []
    assert capture.finish() is False and cache.get(entry_key(name="grown")) is None


@pytest.mark.invariant("INV-COD-31")
def test_answers_still_arriving_hold_at_most_the_size_of_the_cache():
    cache = EgressCache(4 * MIB)
    captures = []
    for number in range(5):
        capture = cache.begin(entry_key(name=f"slow{number}"))
        capture.response(200, head(60, 900_000))
        captures.append(capture)
    for capture in captures:
        capture.add(b"x" * 900_000)  # the fifth would take the held bytes past 4 MiB
    assert [capture.active for capture in captures] == [True, True, True, True, False]
    assert cache.pending == 4 * 900_000
    assert captures[4].finish() is False
    for capture in captures[:4]:
        capture.close()
    assert cache.pending == 0 and len(cache) == 0


@pytest.mark.invariant("INV-COD-31")
def test_an_owners_oldest_answers_go_first_when_the_owners_share_is_full():
    cache = EgressCache(4 * MIB)  # an owner's share is 1 MiB
    body = b"x" * 300_000  # 301,024 with its overhead
    assert keep(cache, entry_key("b", "other"), body)  # the oldest of all, and not a's
    for name in ("one", "two", "three"):
        assert keep(cache, entry_key("a", name), body)
    assert cache.get(entry_key("a", "one")) is not None  # used last: "two" is now the oldest
    assert keep(cache, entry_key("a", "four"), body)
    assert cache.get(entry_key("a", "two")) is None
    assert all(cache.get(entry_key("a", name)) for name in ("one", "three", "four"))
    assert cache.get(entry_key("b", "other")) is not None  # another owner's answer stays
    assert cache.owned == {"a": 3 * 301_024, "b": 301_024}
    assert cache.used == 4 * 301_024


@pytest.mark.invariant("INV-COD-31")
def test_the_least_recently_used_answer_goes_when_the_whole_cache_is_full():
    cache = EgressCache(4 * MIB)
    body = b"x" * 900_000  # 901,024 with its overhead: an owner's share holds one
    for owner in ("a", "b", "c", "d"):
        assert keep(cache, entry_key(owner), body)
    assert cache.used == 4 * 901_024
    assert cache.get(entry_key("a")) is not None  # "b" is now the least recently used
    assert keep(cache, entry_key("e"), body)  # 4 * 901,024 + 901,024 > 4 MiB
    assert cache.get(entry_key("b")) is None
    assert all(cache.get(entry_key(owner)) for owner in ("a", "c", "d", "e"))
    assert cache.used <= cache.capacity
    # A new answer for an owner who has one for the same key replaces it.
    assert keep(cache, entry_key("a"), b"y" * 10)
    assert cache.get(entry_key("a")).body == b"y" * 10
    assert cache.owned["a"] == 10 + 1024


@pytest.mark.invariant("INV-COD-31")
def test_an_answer_that_cannot_fit_an_owners_share_is_not_put():
    cache = EgressCache(4 * MIB)
    assert cache.put(entry_key(), (), b"x" * MIB, 60, 0) is False
    assert cache.put(entry_key(), (), b"x" * (MIB - 1024), 60, 0) is True
    assert len(cache) == 1 and cache.used == MIB
    # Four owners fill the cache exactly, and none of them is asked to make room.
    for owner in ("b", "c", "d"):
        assert cache.put(entry_key(owner), (), b"x" * (MIB - 1024), 60, 0) is True
    assert len(cache) == 4 and cache.used == cache.capacity
    assert all(cache.get(entry_key(owner)) for owner in ("a", "b", "c", "d"))


@pytest.mark.invariant("INV-COD-31")
def test_answers_that_expired_are_swept_out_of_memory_a_minute_after_the_last_sweep():
    clock = Clock()
    cache = EgressCache(4 * MIB, clock=clock)
    assert keep(cache, entry_key("a", "short"), b"x", max_age=60)
    assert keep(cache, entry_key("a", "long"), b"x", max_age=600)
    clock.move(59)
    assert keep(cache, entry_key("b", "new"), b"x", max_age=600)
    assert len(cache) == 3  # the sweep is a minute after the last, which was at the start
    clock.move(1)  # the first answer's lifetime ends just as the sweep comes due
    assert keep(cache, entry_key("b", "newer"), b"x", max_age=30)
    assert sorted(key[2] for key in cache.entries) == ["/long", "/new", "/newer"]
    assert cache.owned == {"a": 1025, "b": 2050} and cache.used == 3075
    # The next sweep is a minute after this one: an answer that expires before it stays in
    # memory until then (and is never given, whoever asks).
    clock.move(40)
    assert keep(cache, entry_key("b", "later"), b"x", max_age=600)
    assert len(cache) == 4 and cache.get(entry_key("b", "newer")) is None
    assert len(cache) == 3


@pytest.mark.invariant("INV-COD-31")
def test_an_owners_answers_go_at_once_and_no_other_owners():
    cache = EgressCache(4 * MIB)
    for owner in ("a", "b"):
        for name in ("one", "two"):
            assert keep(cache, entry_key(owner, name), b"x" * 100)
    assert cache.forget("a") == 2
    assert cache.forget("a") == 0
    assert cache.get(entry_key("a", "one")) is None and cache.get(entry_key("a", "two")) is None
    assert cache.get(entry_key("b", "one")) is not None
    assert cache.owned == {"b": 2 * 1124} and cache.used == 2 * 1124


# --- the proxy: what a session is given, and what reaches the host ----------------------------------


def target(name: str, **options: str) -> str:
    query = urllib.parse.urlencode(options)
    return f"/file/{name}" + (f"?{query}" if query else "")


def download(proxy, session, path, host="github.com", *extra, method="GET") -> Answer:
    return fetch(proxy, session, host, method=method, path=path, headers=asking(host, *extra))


@pytest.mark.invariant("INV-COD-31")
def test_one_tunnel_carries_a_kept_answer_between_two_that_come_from_the_host(proxy, upstream):
    tunnel = Tunnel(proxy, proxy.open(), "github.com:443")
    try:
        first = tunnel.request(path="/file/a")
        second = tunnel.request(path="/file/a")
        third = tunnel.request(path="/file/b")
        fourth = tunnel.request(path="/file/a")
        fifth = tunnel.request(path="/file/b")
    finally:
        tunnel.close()
    assert [a.status for a in (first, second, third, fourth, fifth)] == [200] * 5
    assert first.body == second.body == fourth.body and first.text.startswith("v1:/file/a")
    assert third.body == fifth.body and third.text.startswith("v1:/file/b")
    assert "age" not in first.headers and "age" in second.headers
    assert upstream.asked() == 2


@pytest.mark.invariant("INV-COD-31")
def test_an_owner_is_never_given_what_another_owners_session_downloaded(proxy, upstream):
    mine = proxy.open(owner=OWNER_HASH)
    other = proxy.open(owner=OTHER_OWNER_HASH)
    first = download(proxy, mine, target("a"))
    assert first.text.startswith("v1:")
    theirs = download(proxy, other, target("a"))
    assert theirs.text.startswith("v2:") and upstream.asked() == 2
    # Each owner is given their own, and nobody's session reads the other's.
    again = download(proxy, proxy.open(owner=OWNER_HASH), target("a"))
    assert again.body == first.body and "age" in again.headers
    again = download(proxy, proxy.open(owner=OTHER_OWNER_HASH), target("a"))
    assert again.body == theirs.body and "age" in again.headers
    assert upstream.asked() == 2
    # A host that only one owner may reach is no one else's to learn of.
    only_mine = proxy.open(hosts=LISTED, owner=OWNER_HASH)
    download(proxy, only_mine, target("owner-only"), REGISTRY)
    stranger = proxy.open(hosts=("github.com",), owner=OTHER_OWNER_HASH)
    refused = download(proxy, stranger, target("owner-only"), REGISTRY)
    assert refused.status == 403 and refused.text == TEXT[rules.NOT_LISTED]
    assert upstream.asked(target("owner-only")) == 1


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.invariant("INV-COD-16")
def test_a_kept_answer_is_given_only_to_a_request_that_passes_every_check(
    start_proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    proxy = start_proxy(EgressBounds(requests_per_minute=6))
    session = proxy.open()
    assert download(proxy, session, target("a")).status == 200
    assert upstream.asked() == 1
    # The host of a tunnel is checked against the session's list before anything else.
    off = proxy.open(hosts=("files.pythonhosted.org",))
    refused = download(proxy, off, target("a"))
    assert refused.status == 403 and refused.text == TEXT[rules.NOT_LISTED]
    # So are the rules of a request inside it: a credential of the guest's, a Host that is not
    # the tunnel's, and any method but a download.
    other = proxy.open()
    refused = download(proxy, other, target("a"), "github.com", ("Authorization", "Bearer x"))
    assert refused.status == 403 and refused.text == TEXT[rules.CREDENTIAL]
    refused = fetch(proxy, proxy.open(), "github.com", path=target("a"), headers=asking("files.pythonhosted.org"))
    assert refused.status == 403 and refused.text == TEXT[rules.NOT_ALLOWED]
    refused = fetch(proxy, proxy.open(), "github.com", method="POST", path=target("a"), headers=asking("github.com"), body=b"x")
    assert refused.status == 403 and refused.text == TEXT[rules.NOT_DOWNLOAD]
    assert upstream.asked() == 1
    lines = request_lines(caplog, at_least=5)
    assert [line["outcome"] for line in lines[1:]] == [
        "not_listed",
        "credential",
        "not_allowed",
        "not_download",
    ]
    # And the session's own bound on requests: a tunnel's request that is over it is refused
    # although the answer is there.
    tunnel = Tunnel(proxy, proxy.open(), "github.com:443")
    try:
        answers = [tunnel.request(path=target("a")) for _ in range(6)]
    finally:
        tunnel.close()
    assert [a.status for a in answers] == [200] * 5 + [429]  # the tunnel's own CONNECT counts
    assert answers[5].text == TEXT[rules.TOO_MANY]
    assert upstream.asked() == 1


@pytest.mark.invariant("INV-COD-31")
def test_a_kept_answer_counts_against_the_sessions_bytes_and_is_refused_once_they_are_spent(
    start_proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    proxy = start_proxy(EgressBounds(bytes_in=5000))
    path = target("a", size="3000")
    assert download(proxy, proxy.open(), path).status == 200
    session = proxy.open()
    first = download(proxy, session, path)
    assert first.status == 200 and len(first.body) > 3000
    counted = proxy.totals(session)["bytes_in"]
    assert 3000 < counted < 3000 + 2048  # the head and the body, as the host's answer counts
    second = download(proxy, session, path)  # another 3,000 would pass the 5,000
    assert second.status == 403 and second.text == TEXT[rules.BUDGET]
    assert proxy.totals(session)["bytes_in"] == counted
    assert upstream.asked() == 1
    lines = [line for line in request_lines(caplog, at_least=3) if line["session"] == session]
    assert [(line["outcome"], line["bytes_in"]) for line in lines] == [
        ("cached", counted),
        ("budget", 0),
    ]
    assert lines[0]["bytes_out"] == 0 and lines[0]["status"] == 200


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.invariant("INV-COD-17")
def test_a_kept_answer_is_one_log_line_without_a_path_a_query_a_header_or_a_body(
    proxy, upstream, caplog
):
    caplog.set_level(logging.DEBUG, logger="coding.egress")
    path = f"/file/{PATH_CANARY}?q={QUERY_CANARY}"
    extra = ("X-Canary", HEADER_CANARY)
    download(proxy, proxy.open(), path, "github.com", extra)
    session = proxy.open()
    answer = download(proxy, session, path, "github.com", extra)
    assert PATH_CANARY in answer.text  # the body of the answer holds the path
    lines = request_lines(caplog, at_least=2)
    assert len(lines) == 2
    forwarded, cached = lines
    assert set(forwarded) == set(cached)
    assert cached["session"] == session and cached["owner"] == OWNER_HASH
    assert cached["host"] == "github.com" and cached["method"] == "GET"
    assert isinstance(cached["duration_ms"], int)
    text = caplog.text
    assert not any(c in text for c in (PATH_CANARY, QUERY_CANARY, HEADER_CANARY, "v1:", "from-the-host"))


EXACT = OBJECT - len("v1:/file/big")
#: Answers that their host made fit to keep, and ones that it did not: the options that the
#: stand-in upstream takes, and whether the second session is given the first one's answer.
KEPT = [
    pytest.param({}, id="a lifetime named"),
    pytest.param({"cc": "public, max-age=60"}, id="public"),
    pytest.param({"cc": "s-maxage=60"}, id="s-maxage"),
    pytest.param({"cc": "max-age=60", "vary": "Accept-Encoding"}, id="varies by encoding"),
    pytest.param({"cc": "max-age=60", "vary": "Accept, Accept-Encoding"}, id="varies by both"),
    pytest.param({"cc": "max-age=60", "vary": "Authorization, Accept-Encoding"}, id="varies by authorization"),
    pytest.param({"cookie": "1"}, id="sets a cookie that is not handed on"),
    pytest.param({"cc": "max-age=60", "age": "10"}, id="aged"),
    pytest.param({"chunked": "1"}, id="chunked"),
    pytest.param({"enc": "gzip"}, id="encoded"),
    pytest.param({"size": str(EXACT)}, id="exactly one object"),
]
NOT_KEPT = [
    pytest.param({"cc": "no-store, max-age=60"}, id="no-store"),
    pytest.param({"cc": "no-cache, max-age=60"}, id="no-cache"),
    pytest.param({"cc": "private, max-age=60"}, id="private"),
    pytest.param({"cc": "public"}, id="no lifetime"),
    pytest.param({"cc": ""}, id="no cache-control"),
    pytest.param({"cc": "max-age=0"}, id="no time"),
    pytest.param({"cc": "max-age=60", "age": "60"}, id="as old as it may be"),
    pytest.param({"vary": "User-Agent"}, id="varies by agent"),
    pytest.param({"vary": "Cookie"}, id="varies by cookie"),
    pytest.param({"vary": "*"}, id="varies by anything"),
    pytest.param({"status": "404"}, id="not found"),
    pytest.param({"status": "302"}, id="a redirect"),
    pytest.param({"eof": "1"}, id="ends with the connection"),
    pytest.param({"cut": "1"}, id="cut short"),
    pytest.param({"size": str(EXACT + 1)}, id="one byte over an object"),
]


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize("options", KEPT)
def test_what_a_host_makes_fit_to_keep_is_given_again_exactly_as_it_was(proxy, upstream, options):
    name = "big" if "size" in options else "x"
    path = target(name, **options)
    first = download(proxy, proxy.open(), path)
    assert first.status == 200
    second = download(proxy, proxy.open(), path)
    assert upstream.asked(path) == 1
    assert second.status == 200 and second.body == first.body
    assert "age" in second.headers and second.headers["content-length"] == str(len(second.body))
    for name_ in ("content-type", "etag", "cache-control", "content-encoding", "vary", "date"):
        assert second.headers.get(name_) == first.headers.get(name_), name_
    assert "x-hidden" not in second.headers and "transfer-encoding" not in second.headers
    assert "set-cookie" not in first.headers and "set-cookie" not in second.headers


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize("options", NOT_KEPT)
def test_what_a_host_does_not_make_fit_to_keep_is_asked_for_again(proxy, upstream, options):
    name = "big" if "size" in options else "x"
    path = target(name, **options)
    download(proxy, proxy.open(), path)
    second = download(proxy, proxy.open(), path)
    assert upstream.asked(path) == 2
    if "cut" not in options:
        assert second.text.startswith("v2:")


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.parametrize(
    "extra",
    [
        ("Cache-Control", "no-cache"),
        ("Cache-Control", "max-age=0"),
        ("Pragma", "no-cache"),
        ("Range", "bytes=0-3"),
        ("If-None-Match", '"e1"'),
        ("If-Match", '"e1"'),
        ("If-Modified-Since", "Wed, 21 Oct 2015 07:28:00 GMT"),
        ("If-Unmodified-Since", "Wed, 21 Oct 2015 07:28:00 GMT"),
        ("If-Range", '"e1"'),
    ],
)
def test_a_request_that_asks_something_of_a_cache_is_neither_answered_from_it_nor_kept(
    proxy, upstream, extra
):
    kept, fresh = target("kept"), target("fresh")
    assert download(proxy, proxy.open(), kept).text.startswith("v1:")
    # The answer is there, and this request does not take it ...
    asked = download(proxy, proxy.open(), kept, "github.com", extra)
    assert asked.text.startswith("v2:") and "age" not in asked.headers
    # ... nor does it replace it ...
    assert download(proxy, proxy.open(), kept).text.startswith("v1:")
    # ... and where nothing is kept, it keeps nothing.
    assert download(proxy, proxy.open(), fresh, "github.com", extra).status == 200
    assert download(proxy, proxy.open(), fresh).text.startswith("v2:")
    assert download(proxy, proxy.open(), fresh).text.startswith("v2:")
    assert upstream.asked(kept) == 2 and upstream.asked(fresh) == 2


@pytest.mark.invariant("INV-COD-31")
def test_a_head_request_is_never_answered_from_the_cache_and_keeps_nothing(proxy, upstream):
    path = target("a")
    assert download(proxy, proxy.open(), path).status == 200
    head_answer = download(proxy, proxy.open(), path, method="HEAD")
    assert head_answer.status == 200 and head_answer.body == b""
    assert [seen.method for seen in upstream.seen] == ["GET", "HEAD"]
    other = target("b")
    download(proxy, proxy.open(), other, method="HEAD")
    assert download(proxy, proxy.open(), other).text.startswith("v1:")
    assert download(proxy, proxy.open(), other).text.startswith("v1:")
    assert [seen.method for seen in upstream.seen] == ["GET", "HEAD", "HEAD", "GET"]
    # What a HEAD would have been given is not what a GET is given: it never was kept.
    assert download(proxy, proxy.open(), path).text.startswith("v1:")  # from the cache
    assert upstream.asked(path) == 2


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.invariant("INV-COD-16")
def test_what_a_repository_has_is_asked_of_its_host_before_every_fetch(proxy, upstream):
    """git's question before a fetch is about this moment, and its answer lets a fetch through: it
    is neither given from the cache nor kept, whatever lifetime its host names."""
    question = "/octocat/Hello-World.git/info/refs?service=git-upload-pack"
    assert download(proxy, proxy.open(), question).text.startswith("v1:")
    assert download(proxy, proxy.open(), question).text.startswith("v2:")
    # A target that is not git's question is a download like any other.
    other = question + "&a=1"
    assert download(proxy, proxy.open(), other).text.startswith("v1:")
    assert download(proxy, proxy.open(), other).text.startswith("v1:")
    assert (upstream.asked(question), upstream.asked(other)) == (2, 1)


@pytest.mark.invariant("INV-COD-31")
def test_an_answer_is_kept_for_the_request_that_asked_in_that_way_and_no_other(proxy, upstream):
    def ask(path, host="github.com", *extra):
        return download(proxy, proxy.open(), path, host, *extra)

    base = ask(target("a"))
    assert base.text.startswith("v1:")
    # A different target, query, host, Accept or Accept-Encoding is another answer ...
    assert ask(target("b")).text.startswith("v1:/file/b")
    assert ask(target("a", n="1")).text.startswith("v1:/file/a")
    assert ask(target("a"), "files.pythonhosted.org").text.startswith("v1:/file/a")
    assert ask(target("a"), "github.com", ("Accept", "text/html")).text.startswith("v2:")
    assert ask(target("a"), "github.com", ("Accept", "application/json")).text.startswith("v3:")
    assert ask(target("a"), "github.com", ("Accept-Encoding", "gzip")).text.startswith("v4:")
    assert upstream.asked(target("a"), "github.com") == 4
    assert upstream.asked(target("a"), "files.pythonhosted.org") == 1
    # ... each of which is given again to a request that asks the same ...
    before = upstream.asked()
    assert ask(target("a")).body == base.body
    assert ask(target("a"), "github.com", ("Accept", "text/html")).text.startswith("v2:")
    assert ask(target("a"), "github.com", ("Accept-Encoding", "gzip")).text.startswith("v4:")
    # ... whatever else it says, and for a host that the owner added, like any other.
    assert ask(target("a"), "github.com", ("User-Agent", "pip/24"), ("X-Any", "1")).body == base.body
    assert ask(target("r"), REGISTRY).text.startswith("v1:")
    assert ask(target("r"), REGISTRY).text.startswith("v1:")
    assert upstream.asked() == before + 1
    # A request whose key is not one is not kept: two Accept headers, a target too long.
    twice = ("Accept", "a"), ("Accept", "b")
    assert ask(target("c"), "github.com", *twice).text.startswith("v1:")
    assert ask(target("c"), "github.com", *twice).text.startswith("v2:")
    long_path = "/file/" + "n" * 2043
    assert ask(long_path).text.startswith("v1:")
    assert ask(long_path).text.startswith("v2:")


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.invariant("INV-COD-30")
def test_a_host_that_carries_the_owners_credential_is_neither_given_from_the_cache_nor_kept(
    proxy, upstream, caplog
):
    caplog.set_level(logging.INFO, logger="coding.egress")
    secret = "tok-" + secrets.token_urlsafe(16)
    entry = wire_rules.wire_entry("github.com", "bearer", None, None, secret)
    path, other = target("c"), target("c", o="1")
    # An anonymous session keeps what it downloads from the host.
    assert download(proxy, proxy.open(), path).text.startswith("v1:")
    assert upstream.asked(path) == 1
    # A session that carries the owner's credential for that host asks the host, with it ...
    session = proxy.open(credentials=[entry])
    first = download(proxy, session, path)
    assert first.text.startswith("v2:") and "age" not in first.headers
    again = download(proxy, session, path)
    assert again.text.startswith("v3:") and "age" not in again.headers
    assert upstream.asked(path) == 3
    assert [s.headers.get("authorization") for s in upstream.seen] == [
        None,
        f"Bearer {secret}",
        f"Bearer {secret}",
    ]
    # ... and keeps nothing: what it was given is not what an anonymous session is given.
    assert download(proxy, proxy.open(), path).text.startswith("v1:")
    assert upstream.asked(path) == 3
    assert download(proxy, session, other).status == 200
    assert download(proxy, proxy.open(), other).text.startswith("v2:")
    # Another host of that session carries none, so its downloads are kept like any other.
    assert download(proxy, session, path, "files.pythonhosted.org").text.startswith("v1:")
    assert download(proxy, session, path, "files.pythonhosted.org").text.startswith("v1:")
    assert upstream.asked(path, "files.pythonhosted.org") == 1
    assert upstream.asked(path, "github.com") == 3
    assert secret not in caplog.text


@pytest.mark.invariant("INV-COD-31")
@pytest.mark.invariant("INV-COD-30")
def test_a_download_whose_credential_came_while_it_began_is_not_kept(
    proxy, upstream, monkeypatch
):
    """Core brings a session's credentials with each call that it admits, also while the session
    downloads: a request that was anonymous when it came may carry one when it leaves."""
    secret = "tok-" + secrets.token_urlsafe(16)
    entry = wire_rules.wire_entry("github.com", "bearer", None, None, secret)
    key, path = attempt_key(), target("late")
    session = proxy.open(key=key)

    async def the_next_call_brings_it(host):
        request = {"op": "open", "key": key, "owner": OWNER_HASH, "hosts": list(LISTED)}
        kept = await proxy.proxy.core_command({**request, "credentials": [entry]})
        assert kept == {"ok": True, "session": session}
        return "127.0.0.1"

    with monkeypatch.context() as while_the_name_is_resolved:
        while_the_name_is_resolved.setattr(
            proxy.proxy, "resolve", the_next_call_brings_it
        )
        assert download(proxy, session, path).text.startswith("v1:")
    assert upstream.seen[-1].headers["authorization"] == f"Bearer {secret}"
    # An anonymous session is not given what the credential was given.
    assert download(proxy, proxy.open(), path).text.startswith("v2:")
    assert "authorization" not in upstream.seen[-1].headers


@pytest.mark.invariant("INV-COD-31")
def test_an_operators_private_origin_is_neither_given_from_the_cache_nor_kept(
    start_proxy, upstream
):
    proxy = start_proxy(
        private=parse_private_origins(PRIVATE_SETTING),
        resolve_private=PrivateResolver(),
    )
    hosts = LISTED + (PRIVATE_NAME,)
    path = target("p")
    for _ in range(2):
        session = proxy.open(hosts=hosts, private=[PRIVATE_NAME])
        assert download(proxy, session, path, PRIVATE_NAME).status == 200
    assert upstream.asked(path) == 2
    # Where Core marked nothing, the same name is an ordinary host and is kept like one.
    for _ in range(2):
        assert download(proxy, proxy.open(hosts=hosts), path, PRIVATE_NAME).status == 200
    assert upstream.asked(path) == 3


@pytest.mark.invariant("INV-COD-31")
def test_an_answer_is_given_while_it_is_fresh_and_never_for_longer_than_an_hour(
    start_proxy, upstream
):
    clock = Clock()
    cache = EgressCache(CACHE, clock=clock)
    proxy = start_proxy(cache=cache)
    short = target("short", cc="max-age=60")
    download(proxy, proxy.open(), short)
    settled(cache, short)
    clock.move(59)
    hit = download(proxy, proxy.open(), short)
    assert hit.text.startswith("v1:") and hit.headers["age"] == "59"
    clock.move(1)
    renewed = download(proxy, proxy.open(), short)
    assert renewed.text.startswith("v2:") and "age" not in renewed.headers
    assert download(proxy, proxy.open(), short).headers["age"] == "0"
    assert upstream.asked(short) == 2
    # A host that says longer than an hour is believed for an hour.
    long_ = target("long", cc="max-age=999999")
    download(proxy, proxy.open(), long_)
    settled(cache, long_)
    clock.move(3599)
    assert download(proxy, proxy.open(), long_).text.startswith("v1:")
    clock.move(1)
    assert download(proxy, proxy.open(), long_).text.startswith("v2:")
    # And one that says how old its answer already is gives less.
    aged = target("aged", cc="max-age=60", age="30")
    download(proxy, proxy.open(), aged)
    settled(cache, aged)
    clock.move(10)
    assert download(proxy, proxy.open(), aged).headers["age"] == "40"
    clock.move(20)
    assert download(proxy, proxy.open(), aged).text.startswith("v2:")


@pytest.mark.invariant("INV-COD-31")
def test_the_cache_never_holds_more_than_its_size_and_an_owner_no_more_than_a_quarter(
    start_proxy, upstream
):
    cache = EgressCache(4 * MIB)
    proxy = start_proxy(cache=cache)
    body = str(300_000 - len("v1:/file/n0"))
    for number in range(4):
        path = target(f"n{number}", size=body)
        download(proxy, proxy.open(), path)
        settled(cache, path)
    assert cache.owned[OWNER_HASH] <= cache.owner_limit == MIB
    assert len(cache) == 3  # the owner's oldest went to make room
    assert download(proxy, proxy.open(), target("n0", size=body)).text.startswith("v2:")
    assert download(proxy, proxy.open(), target("n3", size=body)).text.startswith("v1:")
    # Another owner is given room, and the first owner's answers stay within the share.
    other = proxy.open(owner=OTHER_OWNER_HASH)
    download(proxy, other, target("m0", size=body))
    settled(cache, target("m0", size=body), owner=OTHER_OWNER_HASH)
    assert cache.owned[OTHER_OWNER_HASH] == 301_024
    assert cache.used == sum(cache.owned.values()) <= cache.capacity


@pytest.mark.invariant("INV-COD-31")
def test_an_answer_that_ends_before_its_end_leaves_nothing_held_and_nothing_kept(
    start_proxy, upstream
):
    cache = EgressCache(CACHE)
    proxy = start_proxy(EgressBounds(bytes_in=200_000), cache=cache)
    cut = target("cut", cut="1", size="50000")
    assert download(proxy, proxy.open(), cut).status == 0
    # A download that passes the session's bytes while it arrives is cut by the proxy.
    over = target("over", size="300000")
    assert download(proxy, proxy.open(), over).status == 0
    deadline = time.monotonic() + 10
    while (upstream.asked(cut) < 1 or upstream.asked(over) < 1 or cache.pending) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cache.pending == 0 and len(cache) == 0
    assert download(proxy, proxy.open(), cut).status == 0
    assert upstream.asked(cut) == 2


@pytest.mark.invariant("INV-COD-31")
def test_a_forget_of_an_owner_drops_the_answers_kept_for_that_owner_and_one_for_a_host_none(
    proxy, upstream
):
    mine, theirs = target("mine"), target("theirs")
    download(proxy, proxy.open(owner=OWNER_HASH), mine)
    download(proxy, proxy.open(owner=OTHER_OWNER_HASH), theirs)
    assert upstream.asked() == 2
    # A credential that was deleted or replaced leaves the answers that no credential made.
    assert proxy.core({"op": "forget", "owner": OWNER_HASH, "host": "github.com"})["ok"]
    assert download(proxy, proxy.open(owner=OWNER_HASH), mine).headers.get("age") is not None
    # A request that is not valid changes nothing.
    assert proxy.core({"op": "forget", "owner": "not-a-hash"}) == {"ok": False, "error": "owner"}
    assert proxy.core({"op": "forget", "owner": OWNER_HASH, "host": "1.2.3.4"}) == {"ok": False, "error": "host"}
    assert download(proxy, proxy.open(owner=OWNER_HASH), mine).headers.get("age") is not None
    assert upstream.asked() == 2
    # An owner who is erased leaves no answer behind, and the others keep theirs.
    assert proxy.core({"op": "forget", "owner": OWNER_HASH})["ok"]
    assert download(proxy, proxy.open(owner=OWNER_HASH), mine).text.startswith("v2:")
    assert download(proxy, proxy.open(owner=OTHER_OWNER_HASH), theirs).headers.get("age") is not None
    assert upstream.asked() == 3


@pytest.mark.invariant("INV-COD-31")
def test_an_erased_owners_sessions_keep_no_download_that_ends_or_begins_after_the_forget(
    start_proxy, upstream
):
    """Core forgets an erased owner first and cancels the owner's Runs next: until their sockets
    close, a download may still end, or begin."""
    cache = EgressCache(CACHE)
    proxy = start_proxy(cache=cache)
    arriving, later = target("arriving"), target("later")
    session = proxy.open(owner=OWNER_HASH)
    other = proxy.open(owner=OTHER_OWNER_HASH)

    def erase(path):
        if path == arriving:
            assert proxy.core({"op": "forget", "owner": OWNER_HASH})["ok"]

    upstream.before_answer = erase
    # The guest is served as before; what it downloads is only not kept.
    assert download(proxy, session, arriving).text.startswith("v1:")
    assert download(proxy, session, later).text.startswith("v1:")
    assert download(proxy, session, later).text.startswith("v2:")
    # A credential that is forgotten for one host stops no session's downloads being kept.
    assert proxy.core({"op": "forget", "owner": OTHER_OWNER_HASH, "host": "github.com"})["ok"]
    download(proxy, other, later)
    settled(cache, later, owner=OTHER_OWNER_HASH)
    assert {key[0] for key in cache.entries} == {OTHER_OWNER_HASH}
    assert cache.pending == 0


@pytest.mark.invariant("INV-COD-31")
def test_a_proxy_without_a_cache_asks_the_host_every_time_and_forgets_without_one(
    start_proxy, upstream
):
    proxy = start_proxy(cache=None)
    path = target("a")
    for number in (1, 2, 3):
        answer = download(proxy, proxy.open(), path)
        assert answer.text.startswith(f"v{number}:") and "age" not in answer.headers
    assert proxy.core({"op": "forget", "owner": OWNER_HASH})["ok"]
    assert upstream.asked() == 3


@pytest.mark.invariant("INV-COD-31")
def test_nothing_of_the_cache_is_written_to_a_file_or_leaves_the_process(proxy, upstream):
    source = Path(egress_cache.__file__).read_text("utf-8")
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")])
    }
    assert imported == {"__future__", "collections", "dataclasses", "re", "time", "typing"}
    called = {
        node.func.id
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not called & {"open", "print", "exec", "eval", "__import__"}
    session = proxy.open()
    download(proxy, session, target("a", size="2000"))
    names = {path.name for path in proxy.run_dir.rglob("*")} | {
        path.name for path in proxy.control_dir.rglob("*")
    }
    assert names <= {"sessions", session, "egress.sock", "ca.pem", "control.sock"} | {
        path.name for path in (proxy.run_dir / "sessions").iterdir()
    }


# --- the operator's setting -------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-31")
def test_the_cache_is_off_unless_the_operator_sets_whole_megabytes_up_to_4096():
    def of(value):
        environ = {"CODING_EGRESS_ENABLED": "true"}
        if value is not None:
            environ["CODING_EGRESS_CACHE_MB"] = value
        return proxy_settings_from_env(environ).cache_bytes

    assert ProxySettings().cache_bytes == 0
    assert of(None) == 0 and of("") == 0 and of("   ") == 0 and of("0") == 0
    assert of("1") == MIB and of(" 256 ") == 256 * MIB and of("4096") == 4096 * MIB
    for bad in ("4097", "-1", "1.5", "1e3", "abc", "0x10", "1 2", "\u00b2", "9" * 5000, "100000"):
        with pytest.raises(EgressConfigError) as error:
            of(bad)
        assert str(error.value) == "CODING_EGRESS_CACHE_MB must be a whole number from 0 to 4096."
        assert bad not in str(error.value)


@pytest.mark.invariant("INV-COD-31")
def test_the_proxy_starts_with_a_cache_only_when_the_operator_set_one(monkeypatch):
    made = []

    class Recording:
        def __init__(self, **options):
            made.append(options)

        async def start(self):
            return None

        async def stop(self):
            return None

    async def at_once():
        return None

    monkeypatch.setattr(egress_main, "EgressProxy", Recording)
    monkeypatch.setattr(egress_main, "_wait_for_stop", at_once)
    asyncio.run(egress_main.serve(ProxySettings(), object()))
    asyncio.run(egress_main.serve(ProxySettings(cache_bytes=8 * MIB), object()))
    assert made[0]["cache"] is None
    assert isinstance(made[1]["cache"], EgressCache) and made[1]["cache"].capacity == 8 * MIB
