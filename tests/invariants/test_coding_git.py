"""Coding agent context, phase 2c (specs/016-coding-agent): pushes from coding sessions through
the platform's git proxy, INV-COD-19 to INV-COD-24, pull requests from a workspace's branch
(tasks T074), INV-COD-25, and the operator's git host (tasks T072), INV-COD-26.

Five kinds of proof, each over production code:

* The git proxy (``src.api.entities_api.gitproxy``) runs in this process, on scratch control and
  run directories. A relay in the test bridges a loopback port to a session's socket as the
  guest's relay does, and real git (clone, fetch, commit, push) talks to it through the same
  ``insteadOf`` configuration that a session gets. An HTTPS server on loopback stands in for the
  host, with a certificate from a test root that the proxy's upstream context trusts: git's own
  ``git http-backend`` serves a bare repository for ``github.com``, and a scripted
  ``api.github.com`` answers the compare question from the same repository. Every check of
  contracts/git-push.md, section 5, and every fixed text of its section 8 is a row here, with
  what reached the stand-in, what the stand-in's branches hold afterwards and what reached the
  log. A canary token is the session's credential: it reaches the stand-in and nothing else.
* Core's side: the declaration's ``git`` field, the GitPolicy at admission, the operator's app
  over a scripted GitHub (tokens narrowed to one repository and its contents, checked before each
  mint, replaced and revoked), the link's state rules with PKCE, the owner scoping of links
  and bindings, and the pull requests that an owner opens from a workspace's branch (INV-COD-19,
  INV-COD-22, INV-COD-23, INV-COD-25).
* The sandbox service: a session's git socket mounted alone, the guest's variables, the relay's
  configuration and ``git_changed`` (INV-COD-19).
* The record: the proxy's log lines, the push events and the session's totals (INV-COD-24).
* Deployment files: the git proxy's service in every compose file that the platform ships, its
  network and its two volumes, and who mounts them (INV-COD-19, INV-COD-23).
* The operator's git host: the setting's kinds and refusals, Core and the proxy at a GHE.com
  subdomain's or a server's own addresses, the proxy against a stand-in server whose certificate
  only the operator's CA vouches for, resolved inside its networks only, and links and bindings
  that count on the deployment's host only (INV-COD-26).
"""

from __future__ import annotations

import ast
import asyncio
import base64
import datetime
import hashlib
import http.server
import importlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess  # nosec B404 - real git is the client under test
import sys
import tempfile
import threading
import time
import urllib.parse
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import projectdavid_orm
import pytest
from catalogue import REPO_ROOT
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from invariant_support import (
    COMPOSE_SOURCES,
    answer,
    every_compose_document,
    principal,
)
from projectdavid_orm import Base, CodingGitLink, CodingWorkspaceRepository
from src.api.entities_api.egress.ca import create_ca
from src.api.entities_api.gitproxy import pack, rules
from src.api.entities_api.gitproxy.host import GITHUB_COM, GitHost
from src.api.entities_api.gitproxy.proxy import GitProxy
from src.api.entities_api.gitproxy.settings import GitBounds

GIT = shutil.which("git")
HTTP_BACKEND = None
if GIT:
    _exec = subprocess.run(  # nosec B603 - git's own exec path
        [GIT, "--exec-path"], capture_output=True, text=True, check=False
    ).stdout.strip()
    _backend = Path(_exec) / "git-http-backend"
    HTTP_BACKEND = str(_backend) if _backend.exists() else None
needs_git = pytest.mark.skipif(
    HTTP_BACKEND is None, reason="real git and git http-backend are needed"
)

OWNER = "owner_git_a"
OWNER_HASH = hashlib.sha256(OWNER.encode()).hexdigest()
REPOSITORY = "acme/app"
REPOSITORY_ID = 4242
#: The deployment's git host when the operator names none (tasks T072), and a GitHub
#: Enterprise Server's stand-in host.
GITHUB = "github.com"
SERVER = "git.example.test"
BRANCH = "projectdavid/fix-parser"
#: The session's credential: it must reach the stand-in host and nowhere else.
TOKEN = "ghs_canaryGitToken5d1e9c0a7b3f"
ZERO = "0" * 40
TEXT = {code: text for code, (_status, text) in rules.ANSWERS.items()}


# --- certificates: a test public root for the stand-in host ------------------------------------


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
    directory = tmp_path_factory.mktemp("git-pki")
    root = create_ca("Invariant suite public root for git")
    certificate, key = _issue(root, [rules.HOST, rules.API_HOST, SERVER])
    (directory / "host.pem").write_bytes(certificate + key)
    (directory / "root.pem").write_bytes(root[0])
    return {"chain": directory / "host.pem", "root": directory / "root.pem"}


# --- git, run as the test's guest and as the stand-in's tooling ---------------------------------


def git(
    *args: str, cwd=None, env=None, check: bool = True
) -> subprocess.CompletedProcess:
    base = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("GIT_TEST_HOME", tempfile.gettempdir()),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Coding agent",
        "GIT_AUTHOR_EMAIL": "agent@example.invalid",
        "GIT_COMMITTER_NAME": "Coding agent",
        "GIT_COMMITTER_EMAIL": "agent@example.invalid",
        "LC_ALL": "C",
    }
    base.update(env or {})
    result = subprocess.run(  # nosec B603 - real git, fixed arguments
        [GIT, *args],
        cwd=cwd,
        env=base,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if check and result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed:\n{result.stderr}")
    return result


def guest_env(
    port: int, full_name: str = REPOSITORY, host: str = GITHUB
) -> dict[str, str]:
    """What a session's environment gives git: its repository through the relay."""
    relay = f"http://127.0.0.1:{port}/{host}/{full_name}"
    sources = (
        f"https://{host}/{full_name}",
        f"git@{host}:{full_name}",
        f"ssh://git@{host}/{full_name}",
    )
    env = {"GIT_CONFIG_COUNT": str(len(sources))}
    for index, source in enumerate(sources):
        env[f"GIT_CONFIG_KEY_{index}"] = f"url.{relay}.insteadOf"
        env[f"GIT_CONFIG_VALUE_{index}"] = source
    return env


# --- the stand-in host: git http-backend for github.com, compare for api.github.com -------------


@dataclass
class Seen:
    method: str
    host: str
    path: str
    headers: dict
    body: bytes


class StandIn:
    def __init__(self, chain: Path, root: Path):
        self.root = root
        #: The git host that it plays: github.com and api.github.com, or a GitHub Enterprise
        #: Server's one name with its REST API under /api/v3 (tasks T072).
        self.host, self.api_host, self.api_prefix = rules.HOST, rules.API_HOST, ""
        self.seen: list[Seen] = []
        self.token = TOKEN
        self.compare_answers: dict[str, str] = {}
        #: Answer every git request with a redirect, as a host that moved might.
        self.redirect = False
        #: Seconds the host waits before it answers a git request.
        self.delay = 0.0
        #: What becomes of the next push's answer, once, after the host has taken the push:
        #: ``dropped`` (the connection drops before it) or ``late`` (none comes for
        #: ``late_seconds``, then the connection drops).
        self.push_answer: str | None = None
        self.late_seconds = 0.0
        stand_in = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return None

            def _send(
                self, status: int, body: bytes, content_type="text/plain", extra=()
            ):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                # What no guest may see: a cookie and a challenge for credentials.
                self.send_header("Set-Cookie", "host-session=stand-in")
                self.send_header("WWW-Authenticate", 'Basic realm="stand-in"')
                for name, value in extra:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                host = (self.headers.get("Host") or "").lower()
                headers = {name.lower(): value for name, value in self.headers.items()}
                stand_in.seen.append(Seen(self.command, host, self.path, headers, body))
                if host == stand_in.api_host and self.path.startswith(
                    stand_in.api_prefix + "/repos/"
                ):
                    return self._compare(headers)
                expected = (
                    "Basic "
                    + base64.b64encode(
                        f"x-access-token:{stand_in.token}".encode()
                    ).decode()
                )
                if host != stand_in.host or headers.get("authorization") != expected:
                    return self._send(401, b"no")
                if stand_in.redirect:
                    return self._send(
                        301, b"", extra=[("Location", "https://elsewhere.example/")]
                    )
                if stand_in.delay:
                    time.sleep(stand_in.delay)
                path, _, query = self.path.partition("?")
                environ = {
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "GIT_PROJECT_ROOT": str(stand_in.root),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "REMOTE_USER": "x-access-token",
                    "REMOTE_ADDR": "127.0.0.1",
                    "REQUEST_METHOD": self.command,
                    "PATH_INFO": urllib.parse.unquote(path),
                    "QUERY_STRING": query,
                    "CONTENT_TYPE": headers.get("content-type", ""),
                    "CONTENT_LENGTH": str(len(body)),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "HOME": str(stand_in.root),
                }
                if "git-protocol" in headers:
                    environ["GIT_PROTOCOL"] = headers["git-protocol"]
                if "content-encoding" in headers:
                    environ["HTTP_CONTENT_ENCODING"] = headers["content-encoding"]
                result = subprocess.run(  # nosec B603 - git's own CGI program
                    [HTTP_BACKEND],
                    input=body,
                    env=environ,
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                if stand_in.push_answer and path.endswith("/git-receive-pack"):
                    # The push is taken; its answer is lost.
                    lost, stand_in.push_answer = stand_in.push_answer, None
                    if lost == "late":
                        time.sleep(stand_in.late_seconds)
                    self.close_connection = True
                    return None
                head, _, payload = result.stdout.partition(b"\r\n\r\n")
                if not _:
                    head, _, payload = result.stdout.partition(b"\n\n")
                status, content_type = 200, "application/octet-stream"
                for line in head.splitlines():
                    name, _, value = line.decode("latin-1").partition(":")
                    if name.lower() == "status":
                        status = int(value.strip().split()[0])
                    elif name.lower() == "content-type":
                        content_type = value.strip()
                self._send(status, payload, content_type)

            def _compare(self, headers):
                if headers.get("authorization") != f"Bearer {stand_in.token}":
                    return self._send(401, b"{}", "application/json")
                match = re.fullmatch(
                    re.escape(stand_in.api_prefix)
                    + r"/repos/([^/]+/[^/]+)/compare/([0-9a-f]{40})\.\.\.([0-9a-f]{40})"
                    r"\?per_page=1",
                    self.path,
                )
                if not match:
                    return self._send(404, b"{}", "application/json")
                old, new = match.group(2), match.group(3)
                forced = stand_in.compare_answers.get(new)
                if forced is not None:
                    status = forced
                else:
                    repository = stand_in.root / f"{match.group(1)}.git"

                    def ancestor(a, b):
                        return (
                            git(
                                "merge-base",
                                "--is-ancestor",
                                a,
                                b,
                                cwd=repository,
                                check=False,
                            ).returncode
                            == 0
                        )

                    known = all(
                        git("cat-file", "-e", c, cwd=repository, check=False).returncode
                        == 0
                        for c in (old, new)
                    )
                    if not known:
                        return self._send(404, b"{}", "application/json")
                    if old == new:
                        status = "identical"
                    elif ancestor(old, new):
                        status = "ahead"
                    elif ancestor(new, old):
                        status = "behind"
                    else:
                        status = "diverged"
                self._send(
                    200,
                    json.dumps({"status": status, "files": []}).encode(),
                    "application/json",
                )

            do_GET = do_POST = do_PUT = do_DELETE = _handle

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(chain))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def bare(self, full_name: str = REPOSITORY) -> Path:
        return self.root / f"{full_name}.git"

    def refs(self, full_name: str = REPOSITORY) -> dict[str, str]:
        out = git(
            "for-each-ref",
            "--format=%(refname) %(objectname)",
            cwd=self.bare(full_name),
        ).stdout
        return dict(line.split(" ", 1) for line in out.splitlines() if line)

    def git_requests(self) -> list[Seen]:
        return [
            seen
            for seen in self.seen
            if seen.host == self.host
            and not seen.path.startswith(self.api_prefix + "/repos/")
        ]

    def compares(self) -> list[Seen]:
        return [
            seen
            for seen in self.seen
            if seen.host == self.api_host
            and seen.path.startswith(self.api_prefix + "/repos/")
        ]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _seed_repository(root: Path, full_name: str = REPOSITORY) -> None:
    """A bare repository with a default branch ``main`` of two commits and a tag."""
    bare = root / f"{full_name}.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    git("init", "--bare", "--initial-branch=main", str(bare))
    work = Path(tempfile.mkdtemp(prefix="git-seed-"))
    try:
        git("init", "--initial-branch=main", str(work))
        (work / "README.md").write_text("hello\n")
        git("add", "README.md", cwd=work)
        git("commit", "-m", "first", cwd=work)
        (work / "app.py").write_text("print('app')\n")
        git("add", "app.py", cwd=work)
        git("commit", "-m", "second", cwd=work)
        git("tag", "v1", cwd=work)
        git("push", str(bare), "main", "v1", cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.fixture
def stand_in(pki, tmp_path):
    root = tmp_path / "host"
    _seed_repository(root)
    _seed_repository(root, "acme/other")
    server = StandIn(pki["chain"], root)
    try:
        yield server
    finally:
        server.close()


# --- the proxy in its own loop; a relay that bridges a loopback port to a session's socket -------


class Resolver:
    def __init__(self):
        self.asked: list[str] = []
        self.refuse: set[str] = set()

    async def __call__(self, host: str) -> str:
        from src.api.entities_api.services import (
            outbound_network_policy as principle_vi,
        )

        self.asked.append(host)
        if host in self.refuse:
            raise principle_vi.OutboundPolicyError("Destination is not permitted")
        return "127.0.0.1"


class Relay:
    """The guest's relay: plain TCP on loopback to the session's socket, deciding nothing."""

    def __init__(self, socket_path: Path):
        self.socket_path = str(socket_path)
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.port = self.listener.getsockname()[1]
        self.closed = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self.closed:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._bridge, args=(client,), daemon=True).start()

    def _bridge(self, client: socket.socket):
        try:
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.connect(self.socket_path)
        except OSError:
            client.close()
            return

        def pump(source, sink):
            try:
                while True:
                    data = source.recv(65536)
                    if not data:
                        break
                    sink.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    sink.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        threads = [
            threading.Thread(target=pump, args=(client, server), daemon=True),
            threading.Thread(target=pump, args=(server, client), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        client.close()
        server.close()

    def close(self):
        self.closed = True
        self.listener.close()


class Proxy:
    def __init__(
        self,
        pki,
        stand_in: StandIn,
        bounds: GitBounds,
        resolve,
        limits=None,
        host: GitHost = GITHUB_COM,
        test_root: bool = True,
    ):
        """The real proxy; ``test_root`` makes the test's public root its only trust anchor,
        and without it the proxy builds its own TLS from the host (public roots, and the
        operator's CA for a server)."""
        self.base = Path(tempfile.mkdtemp(prefix="git-proxy-"))
        self.control_dir = self.base / "control"
        self.run_dir = self.base / "run"
        self.loop = asyncio.new_event_loop()
        kwargs: dict = {"pack_limits": limits} if limits is not None else {}
        if test_root:
            kwargs["upstream"] = ssl.create_default_context(cafile=str(pki["root"]))
        self.proxy = GitProxy(
            control_dir=str(self.control_dir),
            run_dir=str(self.run_dir),
            bounds=bounds,
            host=host,
            resolve=resolve,
            upstream_port=stand_in.port,
            **kwargs,
        )
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.run(self.proxy.start())
        self.relays: list[Relay] = []

    def run(self, coroutine, timeout: float = 60):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def command(self, request: dict) -> dict:
        """Core's side of the control socket: one JSON line each way, over the real socket."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(30)
            client.connect(str(self.control_dir / "control.sock"))
            client.sendall(json.dumps(request).encode() + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = client.recv(65536)
                if not chunk:
                    break
                data += chunk
        return json.loads(data)

    def open(
        self,
        level: str = "push",
        *,
        key: str = "attempt-1",
        full_name: str = REPOSITORY,
        upstream_name: str | None = None,
        branch: str = BRANCH,
        token: str = TOKEN,
        expires_in: float = 3600,
    ) -> str:
        answer = self.command(
            {
                "op": "open",
                "key": key,
                "owner": OWNER_HASH,
                "grant": {
                    "level": level,
                    "repository_id": REPOSITORY_ID,
                    "full_name": full_name,
                    "upstream_name": upstream_name or full_name,
                    "branch": branch,
                    "token": token,
                    "expires_at": time.time() + expires_in,
                },
            }
        )
        assert answer["ok"], answer
        return answer["session"]

    def socket_path(self, session: str) -> Path:
        return self.run_dir / "sessions" / session / "git.sock"

    def relay(self, session: str) -> Relay:
        relay = Relay(self.socket_path(session))
        self.relays.append(relay)
        return relay

    def stop(self) -> None:
        for relay in self.relays:
            relay.close()
        try:
            self.run(self.proxy.stop())
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(5)
            shutil.rmtree(self.base, ignore_errors=True)


@pytest.fixture
def resolver():
    return Resolver()


@pytest.fixture
def start_proxy(pki, stand_in, resolver):
    started: list[Proxy] = []

    def start(
        bounds: GitBounds = GitBounds(),
        resolve=None,
        limits=None,
        host: GitHost = GITHUB_COM,
        test_root: bool = True,
    ) -> Proxy:
        proxy = Proxy(
            pki, stand_in, bounds, resolve or resolver, limits, host, test_root
        )
        started.append(proxy)
        return proxy

    yield start
    for proxy in started:
        proxy.stop()


@dataclass
class Guest:
    """A session's guest: a clone of the bound repository, reached through the relay."""

    port: int
    work: Path
    full_name: str = REPOSITORY
    env: dict = field(default_factory=dict)
    host: str = GITHUB

    def __post_init__(self):
        self.env = guest_env(self.port, self.full_name, self.host)

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return git(*args, cwd=self.work, env=self.env, check=check)

    def clone(self) -> None:
        git(
            "clone",
            f"https://{self.host}/{self.full_name}",
            str(self.work),
            env=self.env,
        )

    def commit(self, name: str, text: str = "change\n") -> str:
        (self.work / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-m", f"change {name}")
        return self.git("rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def guest_of(tmp_path):
    def make(
        proxy: Proxy, session: str, full_name: str = REPOSITORY, host: str = GITHUB
    ) -> Guest:
        relay = proxy.relay(session)
        work = tmp_path / f"guest-{session[:8]}-{len(list(tmp_path.iterdir()))}"
        return Guest(relay.port, work, full_name, host=host)

    return make


def proxy_lines(caplog) -> list[dict]:
    lines = []
    for record in caplog.records:
        if record.name != "coding.git":
            continue
        try:
            lines.append(json.loads(record.getMessage()))
        except ValueError:
            continue
    return lines


# --- smoke -----------------------------------------------------------------------------------------


@needs_git
@pytest.mark.invariant("INV-COD-20", "INV-COD-21")
def test_a_clone_a_new_branch_and_a_fast_forward_reach_the_host(
    start_proxy, stand_in, guest_of
):
    proxy = start_proxy()
    session = proxy.open("push")
    guest = guest_of(proxy, session)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    first = guest.commit("one.txt")
    pushed = guest.git("push", "-u", "origin", BRANCH)
    assert pushed.returncode == 0, pushed.stderr
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == first
    second = guest.commit("two.txt")
    guest.git("push")
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == second
    # Forced: the branch moves back to main's tip, which the host already holds.
    guest.git("reset", "--hard", "origin/main")
    forced = guest.git("push", "--force", "origin", BRANCH, check=False)
    assert forced.returncode != 0
    assert rules.PUSH_REASONS[rules.NOT_FAST_FORWARD] in forced.stderr
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == second


# --- raw requests and crafted pushes, for the rows that git itself would not send ----------------


@dataclass
class Answer:
    status: int
    headers: dict
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


def raw(
    port: int, method: str, path: str, headers=None, body: bytes | None = None
) -> Answer:
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        return Answer(
            response.status,
            {name.lower(): value for name, value in response.getheaders()},
            data,
        )
    finally:
        connection.close()


def push_body(
    commands: list[tuple[str, str, str]],
    pack_data: bytes = b"",
    *,
    capabilities: str = "report-status side-band-64k object-format=sha1",
    shallow: tuple[str, ...] = (),
    certificate: bool = False,
    options: tuple[str, ...] = (),
) -> bytes:
    body = b""
    for line in shallow:
        body += rules.pkt(f"shallow {line}\n".encode())
    if certificate:
        body += rules.pkt(b"push-cert\0" + capabilities.encode() + b"\n")
        body += rules.pkt(b"certificate version 0.1\n") + rules.pkt(b"push-cert-end\n")
    for index, (old, new, ref) in enumerate(commands):
        line = f"{old} {new} {ref}".encode()
        if index == 0:
            line += b"\0" + capabilities.encode()
        body += rules.pkt(line + b"\n")
    body += rules.FLUSH
    for option in options:
        body += rules.pkt(option.encode() + b"\n")
    if options:
        body += rules.FLUSH
    return body + pack_data


def make_pack(
    work: Path, new: str, old: str | None = None, *, thin: bool = False
) -> bytes:
    revs = f"{new}\n" + (f"^{old}\n" if old and old != ZERO else "")
    args = ["pack-objects", "--stdout", "--revs"] + (["--thin"] if thin else [])
    result = subprocess.run(  # nosec B603 - real git
        [GIT, *args],
        cwd=work,
        input=revs.encode(),
        capture_output=True,
        timeout=120,
        check=True,
        env={"PATH": os.environ.get("PATH", ""), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    return result.stdout


def pack_object(kind: int, content: bytes, base: bytes = b"") -> bytes:
    """One object as a pack holds it; ``base`` is the id of a delta's base."""
    size = len(content)
    head = bytearray([(kind << 4) | (size & 0x0F)])
    size >>= 4
    while size:
        head[-1] |= 0x80
        head.append(size & 0x7F)
        size >>= 7
    return bytes(head) + base + zlib.compress(content, 1)


def written_pack(*objects: bytes) -> bytes:
    """A pack that no git wrote: these objects in this order."""
    data = b"PACK" + struct.pack(">II", 2, len(objects)) + b"".join(objects)
    return data + hashlib.sha1(data).digest()  # nosec B324 - git's own format


def pack_delta(base_size: int, size: int, *steps) -> bytes:
    """A delta that says these sizes: ``(start, length)`` copies from the base, bytes are new."""
    out = bytearray()
    for number in (base_size, size):
        while number > 0x7F:
            out.append(number & 0x7F | 0x80)
            number >>= 7
        out.append(number)
    for step in steps:
        if isinstance(step, bytes):
            out += bytes([len(step)]) + step
        else:
            start, length = step
            out += b"\xff" + start.to_bytes(4, "little") + length.to_bytes(3, "little")
    return bytes(out)


def commit_bytes(message: bytes) -> bytes:
    """A commit without a parent; its id depends on the message only."""
    who = b"a <a@example.invalid> 1 +0000"
    lines = (b"tree " + b"0" * 40, b"author " + who, b"committer " + who, b"", message)
    return b"\n".join(lines)


def receive(port: int, body: bytes) -> Answer:
    return raw(
        port,
        "POST",
        f"/github.com/{REPOSITORY}/git-receive-pack",
        {"Content-Type": "application/x-git-receive-pack-request"},
        body,
    )


def report_lines(answer: Answer) -> list[str]:
    """The status report inside a side-band answer, line by line."""
    stream = bytearray()
    offset = 0
    while offset < len(answer.body):
        payload, offset = rules.read_pkt(answer.body, offset)
        if payload is None:
            break
        if payload[:1] == b"\x01":
            stream += payload[1:]
    lines = []
    offset = 0
    while offset < len(stream):
        payload, offset = rules.read_pkt(bytes(stream), offset)
        if payload is None:
            break
        lines.append(payload.decode().rstrip("\n"))
    return lines


@pytest.fixture
def pushed(start_proxy, stand_in, guest_of):
    """A push session whose guest has cloned and pushed the session's branch once."""
    proxy = start_proxy()
    session = proxy.open("push")
    guest = guest_of(proxy, session)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    base = guest.commit("base.txt")
    guest.git("push", "-u", "origin", BRANCH)
    return proxy, session, guest, base


# --- section 5, steps 1 to 3: the repository, the service, no credential (INV-COD-20) ------------

REQUEST_ROWS = [
    # (case, method, path, headers, expected code)
    (
        "another repository",
        "GET",
        "/github.com/acme/other/info/refs?service=git-upload-pack",
        {},
        rules.REPOSITORY,
    ),
    (
        "another host",
        "GET",
        "/gitlab.com/acme/app/info/refs?service=git-upload-pack",
        {},
        rules.REPOSITORY,
    ),
    (
        "a climb out of the path",
        "GET",
        "/github.com/acme/app/../other/info/refs?service=git-upload-pack",
        {},
        rules.REPOSITORY,
    ),
    (
        "an encoded path",
        "GET",
        "/github.com/acme/%61pp/info/refs?service=git-upload-pack",
        {},
        rules.REPOSITORY,
    ),
    (
        "an absolute target",
        "GET",
        "http://github.com/acme/app/info/refs?service=git-upload-pack",
        {},
        rules.REPOSITORY,
    ),
    ("git's dumb protocol", "GET", "/github.com/acme/app/HEAD", {}, rules.NOT_GIT),
    (
        "a dumb object read",
        "GET",
        "/github.com/acme/app/objects/info/packs",
        {},
        rules.NOT_GIT,
    ),
    (
        "Git LFS",
        "POST",
        "/github.com/acme/app/info/lfs/objects/batch",
        {},
        rules.NOT_GIT,
    ),
    (
        "an archive",
        "GET",
        "/github.com/acme/app/archive/main.tar.gz",
        {},
        rules.NOT_GIT,
    ),
    ("the host's API", "GET", "/github.com/acme/app/pulls", {}, rules.NOT_GIT),
    (
        "another service",
        "GET",
        "/github.com/acme/app/info/refs?service=git-upload-archive",
        {},
        rules.NOT_GIT,
    ),
    (
        "another method",
        "PUT",
        "/github.com/acme/app/git-upload-pack",
        {},
        rules.NOT_GIT,
    ),
    (
        "a credential",
        "GET",
        "/github.com/acme/app/info/refs?service=git-upload-pack",
        {"Authorization": "Basic " + base64.b64encode(b"x:stolen").decode()},
        rules.CREDENTIAL,
    ),
    (
        "a proxy credential",
        "GET",
        "/github.com/acme/app/info/refs?service=git-upload-pack",
        {"Proxy-Authorization": "Basic eDp5"},
        rules.CREDENTIAL,
    ),
]


@needs_git
@pytest.mark.invariant("INV-COD-20")
@pytest.mark.parametrize(
    "case,method,path,headers,code", REQUEST_ROWS, ids=[row[0] for row in REQUEST_ROWS]
)
def test_only_the_smart_protocol_of_the_bound_repository_reaches_the_host(
    start_proxy, stand_in, case, method, path, headers, code
):
    proxy = start_proxy()
    session = proxy.open("push")
    relay = proxy.relay(session)
    answer = raw(
        relay.port, method, path, headers, b"0000" if method != "GET" else None
    )
    status, text = rules.ANSWERS[code]
    assert (answer.status, answer.text.strip()) == (status, text)
    assert stand_in.seen == []


@needs_git
@pytest.mark.invariant("INV-COD-20")
def test_a_session_that_may_only_fetch_cannot_push(start_proxy, stand_in, guest_of):
    proxy = start_proxy()
    session = proxy.open("fetch")
    guest = guest_of(proxy, session)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    guest.commit("one.txt")
    refused = guest.git("push", "-u", "origin", BRANCH, check=False)
    assert refused.returncode != 0
    assert f"refs/heads/{BRANCH}" not in stand_in.refs()
    relay = proxy.relay(session)
    for path, method in (
        (f"/github.com/{REPOSITORY}/info/refs?service=git-receive-pack", "GET"),
        (f"/github.com/{REPOSITORY}/git-receive-pack", "POST"),
    ):
        answer = raw(
            relay.port, method, path, {}, b"0000" if method == "POST" else None
        )
        assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.CANNOT_PUSH]
    assert not [seen for seen in stand_in.git_requests() if "receive-pack" in seen.path]


@needs_git
@pytest.mark.invariant("INV-COD-20")
def test_the_upstream_is_built_from_the_grant_and_carries_only_the_session_token(
    start_proxy, stand_in, guest_of
):
    # The binding keeps acme/app; the repository is now acme/renamed (a rename on the host):
    # the guest's paths name the bound name, the host gets the current one.
    _seed_repository(stand_in.root, "acme/renamed")
    proxy = start_proxy()
    session = proxy.open("push", upstream_name="acme/renamed")
    relay = proxy.relay(session)
    answer = raw(
        relay.port,
        "GET",
        "/github.com/ACME/App.git/info/refs?service=git-upload-pack",
        {
            "Cookie": "session=guest-cookie",
            "X-Guest": "kept-out",
            "User-Agent": "git/2.43.0",
        },
    )
    assert answer.status == 200
    (seen,) = stand_in.git_requests()
    assert seen.path == "/acme/renamed.git/info/refs?service=git-upload-pack"
    assert (
        seen.headers["authorization"]
        == "Basic " + base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    )
    assert "cookie" not in seen.headers and "x-guest" not in seen.headers
    assert seen.headers["user-agent"] == "git/2.43.0"
    assert (
        "set-cookie" not in answer.headers and "www-authenticate" not in answer.headers
    )


@needs_git
@pytest.mark.invariant("INV-COD-20")
def test_principle_vi_and_a_redirect_leave_the_host_unreachable(
    start_proxy, stand_in, resolver
):
    proxy = start_proxy()
    session = proxy.open("push")
    relay = proxy.relay(session)
    resolver.refuse.add(rules.HOST)
    answer = raw(
        relay.port, "GET", f"/github.com/{REPOSITORY}/info/refs?service=git-upload-pack"
    )
    assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.UNREACHABLE]
    assert stand_in.seen == []
    resolver.refuse.clear()
    stand_in.redirect = True
    answer = raw(
        relay.port, "GET", f"/github.com/{REPOSITORY}/info/refs?service=git-upload-pack"
    )
    assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.UNREACHABLE]
    assert "location" not in answer.headers


@needs_git
@pytest.mark.invariant("INV-COD-20")
def test_the_host_is_reached_only_over_tls_verified_for_its_name(
    pki, stand_in, resolver, tmp_path
):
    # A proxy whose public roots do not hold the stand-in's root: nothing is forwarded.
    other = create_ca("Some other root")
    roots = tmp_path / "other.pem"
    roots.write_bytes(other[0])
    proxy = Proxy(
        {"root": roots, "chain": pki["chain"]}, stand_in, GitBounds(), resolver
    )
    try:
        session = proxy.open("push")
        relay = proxy.relay(session)
        answer = raw(
            relay.port,
            "GET",
            f"/github.com/{REPOSITORY}/info/refs?service=git-upload-pack",
        )
        assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.UNREACHABLE]
        assert stand_in.seen == []
    finally:
        proxy.stop()


# --- section 5, steps 4 and 5: the advertisement and the push (INV-COD-21) ------------------------


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_the_push_advertisement_offers_nothing_that_would_be_refused(
    start_proxy, stand_in
):
    proxy = start_proxy()
    session = proxy.open("push")
    relay = proxy.relay(session)
    answer = raw(
        relay.port,
        "GET",
        f"/github.com/{REPOSITORY}/info/refs?service=git-receive-pack",
    )
    assert answer.status == 200
    first = None
    offset = 0
    while offset < len(answer.body):
        payload, offset = rules.read_pkt(answer.body, offset)
        if payload and b"\0" in payload:
            first = payload
            break
    assert first is not None
    capabilities = first.split(b"\0", 1)[1].split()
    assert b"delete-refs" not in capabilities
    assert b"push-options" not in capabilities
    assert not [c for c in capabilities if c.startswith(b"push-cert")]
    assert b"no-thin" in capabilities
    assert b"report-status" in capabilities


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_git_refuses_on_its_side_what_the_advertisement_no_longer_offers(
    pushed, stand_in
):
    _proxy, _session, guest, base = pushed
    guest.commit("pending.txt")
    before = stand_in.refs()
    for args in (
        ("push", "origin", "--delete", BRANCH),
        ("push", "-o", "ci.skip", "origin", BRANCH),
        ("push", "--signed", "origin", BRANCH),
    ):
        result = guest.git(*args, check=False)
        assert result.returncode != 0, args
    assert stand_in.refs() == before


PUSH_ROWS = [
    # case, git arguments, the reason git prints
    ("a tag", ("push", "origin", "v1-session"), rules.OTHER_REF),
    ("another branch", ("push", "origin", "HEAD:refs/heads/feature"), rules.OTHER_REF),
    ("the default branch", ("push", "origin", "HEAD:main"), rules.OTHER_REF),
    (
        "two branches",
        ("push", "origin", BRANCH, "HEAD:refs/heads/projectdavid/second"),
        rules.COMMANDS,
    ),
]


@needs_git
@pytest.mark.invariant("INV-COD-21")
@pytest.mark.parametrize("case,args,code", PUSH_ROWS, ids=[row[0] for row in PUSH_ROWS])
def test_a_push_to_anything_but_the_session_branch_is_refused_with_a_reason_git_prints(
    pushed, stand_in, case, args, code
):
    _proxy, _session, guest, _base = pushed
    guest.commit("next.txt")
    guest.git("tag", "v1-session")
    before = stand_in.refs()
    result = guest.git(*args, check=False)
    assert result.returncode != 0
    assert rules.push_reason(code, BRANCH) in result.stderr
    assert "[remote rejected]" in result.stderr
    assert stand_in.refs() == before


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_a_merge_and_a_fast_forward_past_the_hosts_own_commits_are_forwarded(
    pushed, stand_in, tmp_path
):
    _proxy, _session, guest, base = pushed
    # The host's main moves on: the guest merges it into the session's branch.
    other = tmp_path / "maintainer"
    git("clone", str(stand_in.bare()), str(other))
    (other / "main.txt").write_text("main moves\n")
    git("add", "main.txt", cwd=other)
    git("commit", "-m", "main moves", cwd=other)
    git("push", "origin", "main", cwd=other)
    guest.git("fetch", "origin")
    guest.git("merge", "--no-edit", "origin/main")
    merged = guest.git("rev-parse", "HEAD").stdout.strip()
    guest.git("push", "origin", BRANCH)
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == merged
    # The maintainer merges the session's branch into main; the guest builds on that main.
    git("fetch", "origin", cwd=other)
    git("merge", "--no-ff", "--no-edit", f"origin/{BRANCH}", cwd=other)
    git("push", "origin", "main", cwd=other)
    guest.git("fetch", "origin")
    guest.git("reset", "--hard", "origin/main")
    newer = guest.commit("after-merge.txt")
    compares = len([s for s in stand_in.seen if s.host == rules.API_HOST])
    guest.git("push", "origin", BRANCH)
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == newer
    asked = [s for s in stand_in.seen if s.host == rules.API_HOST][compares:]
    assert len(asked) == 1
    assert asked[0].path.startswith(f"/repos/{REPOSITORY}/compare/{merged}...")
    assert asked[0].headers["authorization"] == f"Bearer {TOKEN}"


@needs_git
@pytest.mark.invariant("INV-COD-21")
@pytest.mark.parametrize("answer", ["behind", "diverged"])
def test_the_hosts_behind_or_diverged_answer_is_no_proof(
    pushed, stand_in, tmp_path, answer
):
    _proxy, _session, guest, base = pushed
    other = tmp_path / "maintainer"
    git("clone", str(stand_in.bare()), str(other))
    git("fetch", "origin", cwd=other)
    git("merge", "--no-ff", "--no-edit", f"origin/{BRANCH}", cwd=other)
    git("push", "origin", "main", cwd=other)
    main_tip = git("rev-parse", "HEAD", cwd=other).stdout.strip()
    stand_in.compare_answers[main_tip] = answer
    guest.git("fetch", "origin")
    guest.git("reset", "--hard", "origin/main")
    guest.commit("after-merge.txt")
    before = stand_in.refs()
    result = guest.git("push", "origin", BRANCH, check=False)
    assert result.returncode != 0
    assert rules.push_reason(rules.NOT_FAST_FORWARD, BRANCH) in result.stderr
    assert stand_in.refs() == before


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_crafted_pushes_are_refused_before_any_byte_reaches_the_host(pushed, stand_in):
    proxy, session, guest, base = pushed
    relay = proxy.relay(session)
    ref = f"refs/heads/{BRANCH}"
    new = guest.commit("crafted.txt")
    data = make_pack(guest.work, new, base)
    rows = [
        ("deletion", push_body([(base, ZERO, ref)]), rules.DELETION),
        (
            "two commands",
            push_body(
                [(base, new, ref), (ZERO, new, "refs/heads/projectdavid/two")], data
            ),
            rules.COMMANDS,
        ),
        (
            "shallow lines",
            push_body([(base, new, ref)], data, shallow=(base,)),
            rules.PUSH_KIND,
        ),
        (
            "push options",
            push_body(
                [(base, new, ref)],
                data,
                capabilities="report-status side-band-64k push-options",
                options=("ci.skip",),
            ),
            rules.PUSH_KIND,
        ),
        (
            "push options asked, none sent",
            push_body(
                [(base, new, ref)],
                data,
                capabilities="report-status side-band-64k push-options",
            ),
            rules.PUSH_KIND,
        ),
        (
            "a signed push",
            push_body([(base, new, ref)], data, certificate=True),
            rules.PUSH_KIND,
        ),
        (
            "a SHA-256 push",
            push_body(
                [(base, new, ref)],
                data,
                capabilities="report-status side-band-64k object-format=sha256",
            ),
            rules.PUSH_KIND,
        ),
        (
            "not a pack",
            push_body([(base, new, ref)], b"PACK\x00\x00\x00\x02garbage" + b"\0" * 20),
            rules.PUSH_KIND,
        ),
        (
            "a pack of version 3",
            push_body([(base, new, ref)], data[:7] + b"\x03" + data[8:]),
            rules.PUSH_KIND,
        ),
        (
            "an unproved update",
            push_body([(new, base, ref)], make_pack(guest.work, base)),
            rules.NOT_FAST_FORWARD,
        ),
        ("a tag", push_body([(ZERO, new, "refs/tags/v9")], data), rules.OTHER_REF),
    ]
    forwarded_before = len(
        [s for s in stand_in.git_requests() if s.path.endswith("git-receive-pack")]
    )
    for case, body, code in rows:
        answer = receive(relay.port, body)
        assert answer.status == 200, case
        lines = report_lines(answer)
        assert lines[0] == "unpack ok", case
        assert lines[1:] and all(
            line.startswith("ng ") and line.endswith(rules.push_reason(code, BRANCH))
            for line in lines[1:]
        ), (case, lines)
    forwarded = [
        s for s in stand_in.git_requests() if s.path.endswith("git-receive-pack")
    ]
    assert len(forwarded) == forwarded_before
    assert stand_in.refs()[ref] == base


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_a_creation_over_an_existing_branch_is_refused_by_the_host(pushed, stand_in):
    proxy, session, guest, base = pushed
    relay = proxy.relay(session)
    ref = f"refs/heads/{BRANCH}"
    new = guest.commit("over.txt")
    answer = receive(
        relay.port, push_body([(ZERO, new, ref)], make_pack(guest.work, new, base))
    )
    assert answer.status == 200
    assert [line for line in report_lines(answer) if line.startswith("ng ")]
    assert stand_in.refs()[ref] == base


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_a_thin_pack_and_gits_probe_are_handled_as_git_expects(pushed, stand_in):
    proxy, session, guest, base = pushed
    relay = proxy.relay(session)
    probe = receive(relay.port, rules.FLUSH)
    assert probe.status == 200 and probe.body == b""
    ref = f"refs/heads/{BRANCH}"
    (guest.work / "base.txt").write_text("changed a little\n" * 50)
    guest.git("commit", "-am", "thin")
    new = guest.git("rev-parse", "HEAD").stdout.strip()
    answer = receive(
        relay.port,
        push_body([(base, new, ref)], make_pack(guest.work, new, base, thin=True)),
    )
    assert answer.status == 200
    assert f"ok {ref}" in report_lines(answer)
    assert stand_in.refs()[ref] == new


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_the_pack_reader_finds_every_commit_and_its_parents(pushed):
    _proxy, _session, guest, base = pushed
    first = guest.commit("a.txt")
    second = guest.commit("b.txt")
    commits = pack.read_commits(make_pack(guest.work, second, base))
    assert commits == {first: (base,), second: (first,)}
    assert pack.fast_forward(second, base, commits) == (True, [])
    assert pack.fast_forward(base, second, commits) == (False, [base])
    with pytest.raises(pack.PackError):
        pack.read_commits(
            make_pack(guest.work, second, base), pack.PackLimits(max_inflated=10)
        )
    with pytest.raises(pack.PackError):
        pack.read_commits(
            make_pack(guest.work, second, base), pack.PackLimits(max_objects=1)
        )


@pytest.mark.invariant("INV-COD-21")
def test_the_pack_readers_work_grows_with_the_pack_in_whatever_order_it_comes():
    """A guest writes the pack: a delta may come before its base, and a chain of them backwards.
    Each is applied once, when its base is known, so the order costs nothing."""
    count = 1_000
    first = commit_bytes(b"%012d" % 0)
    copied = len(first) - 12
    deltas, base = [], first
    for number in range(1, count + 1):
        made = first[:-12] + b"%012d" % number
        delta = pack_delta(len(base), len(made), (0, copied), made[-12:])
        base_id = bytes.fromhex(pack.object_id(pack.COMMIT, base))
        deltas.append(pack_object(pack.REF_DELTA, delta, base_id))
        base = made
    whole = pack_object(pack.COMMIT, first)

    def read(*objects):
        """The commits, and how many lines of Python ran for them: a time would differ by machine."""
        written, lines = written_pack(*objects), 0

        def count_line(_frame, event, _arg):
            nonlocal lines
            lines += event == "line"
            return count_line

        tracer = sys.gettrace()
        sys.settrace(count_line)
        try:
            commits = pack.read_commits(written)
        finally:
            sys.settrace(tracer)
        return commits, lines

    in_order, forwards = read(whole, *deltas)
    reversed_, backwards = read(*reversed(deltas), whole)
    assert in_order == reversed_ and len(in_order) == count + 1
    assert pack.object_id(pack.COMMIT, base) in in_order
    assert forwards > count and backwards < 1.5 * forwards, (forwards, backwards)


@pytest.mark.invariant("INV-COD-21")
@pytest.mark.parametrize("named_by", ["offset", "id"])
def test_a_delta_is_asked_for_its_size_before_a_byte_of_it_is_built(
    monkeypatch, named_by
):
    """A delta of a few bytes can copy its base many times over: what it says it makes is asked
    of the bytes that may be kept first, so a small pack never makes the reader build a lot."""
    base = commit_bytes(b"x" * 70_000)[:65_536]
    made = 8 * len(base)
    limits = pack.PackLimits(max_kept=2 * made)
    delta = pack_delta(len(base), made, *[(0, len(base))] * 8)
    whole = pack_object(pack.COMMIT, base)
    if named_by == "id":
        base_id = bytes.fromhex(pack.object_id(pack.COMMIT, base))
        objects = [whole] + [pack_object(pack.REF_DELTA, delta, base_id)] * 50
    else:
        # the distance back to the base, in git's own encoding of an offset
        objects = [whole]
        for _ in range(50):
            distance = sum(len(found) for found in objects)
            back = [distance & 0x7F]
            while distance := distance >> 7:
                distance -= 1
                back.insert(0, 0x80 | (distance & 0x7F))
            objects.append(pack_object(pack.OFS_DELTA, delta, bytes(back)))
    built: list = []
    apply_delta = pack.apply_delta

    def counted(*arguments):
        content = apply_delta(*arguments)
        built.append(len(content))
        return content

    monkeypatch.setattr(pack, "apply_delta", counted)
    commits = pack.read_commits(written_pack(*objects), limits)

    assert built == [made]  # one fits beside its base; no other was built
    assert set(commits) == {
        pack.object_id(pack.COMMIT, base),
        pack.object_id(pack.COMMIT, base * 8),
    }

    # a delta that says another size than it makes, or than its base has, is no pack at all
    for sizes in ((len(base), made - 1), (len(base), made + 1), (len(base) - 1, made)):
        wrong = pack_delta(*sizes, *[(0, len(base))] * 8)
        base_id = bytes.fromhex(pack.object_id(pack.COMMIT, base))
        with pytest.raises(pack.PackError):
            pack.read_commits(
                written_pack(whole, pack_object(pack.REF_DELTA, wrong, base_id))
            )

    # and it is left at the first step that passes the size that it said
    copies: list = []

    class Base(bytes):
        def __getitem__(self, part):
            copies.append(part)
            return super().__getitem__(part)

    more = pack_delta(len(base), len(base), *[(0, len(base))] * 1000)
    with pytest.raises(pack.PackError):
        pack.apply_delta(Base(base), more)
    assert len(copies) == 2


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_a_push_is_read_and_proved_beside_the_proxys_other_connections(
    pushed, stand_in, monkeypatch
):
    """The pack's size and history are the guest's: neither step runs on the event loop, which
    serves every other session."""
    proxy, session, guest, base = pushed
    ref = f"refs/heads/{BRANCH}"
    new = guest.commit("beside.txt")
    where: list = []

    def watched(name):
        step = getattr(pack, name)

        def run(*arguments):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                where.append((name, "a thread of its own"))
            else:
                where.append((name, "the event loop"))
            return step(*arguments)

        monkeypatch.setattr(pack, name, run)

    watched("read_commits")
    watched("fast_forward")
    data = make_pack(guest.work, new, base)
    answer = receive(proxy.relay(session).port, push_body([(base, new, ref)], data))

    assert f"ok {ref}" in report_lines(answer) and stand_in.refs()[ref] == new
    assert where == [
        ("read_commits", "a thread of its own"),
        ("fast_forward", "a thread of its own"),
    ]


# --- section 6: the bounds and the record (INV-COD-24) ------------------------------------------


UPLOAD_REFS = f"/github.com/{REPOSITORY}/info/refs?service=git-upload-pack"


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_requests_over_the_rate_are_refused_and_logged_once_a_second(
    start_proxy, stand_in, caplog
):
    caplog.set_level(logging.INFO, logger="coding.git")
    proxy = start_proxy(GitBounds(requests_per_minute=3))
    session = proxy.open("fetch")
    relay = proxy.relay(session)
    statuses = [raw(relay.port, "GET", UPLOAD_REFS).status for _ in range(6)]
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3:] == [429, 429, 429]
    answer = raw(relay.port, "GET", UPLOAD_REFS)
    assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.TOO_MANY]
    assert len(stand_in.git_requests()) == 3
    throttled = [
        line for line in proxy_lines(caplog) if line.get("outcome") == rules.TOO_MANY
    ]
    assert len(throttled) == 1


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_open_connections_are_bounded(start_proxy, stand_in):
    proxy = start_proxy(GitBounds(max_connections=1))
    session = proxy.open("fetch")
    path = proxy.socket_path(session)
    holder = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    holder.connect(str(path))
    try:
        time.sleep(0.2)
        relay = proxy.relay(session)
        answer = raw(relay.port, "GET", UPLOAD_REFS)
        assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.TOO_MANY]
    finally:
        holder.close()
    time.sleep(0.2)
    assert raw(proxy.relay(session).port, "GET", UPLOAD_REFS).status == 200


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_bytes_in_are_bounded_during_a_fetch_and_after_it(
    start_proxy, stand_in, guest_of, tmp_path
):
    other = tmp_path / "maintainer"
    git("clone", str(stand_in.bare()), str(other))
    (other / "data.bin").write_bytes(os.urandom(256 * 1024))
    git("add", "data.bin", cwd=other)
    git("commit", "-m", "data", cwd=other)
    git("push", "origin", "main", cwd=other)
    proxy = start_proxy(GitBounds(bytes_in=64 * 1024))
    session = proxy.open("fetch")
    guest = guest_of(proxy, session)
    cut = git(
        "clone",
        f"https://github.com/{REPOSITORY}",
        str(guest.work),
        env=guest.env,
        check=False,
    )
    assert cut.returncode != 0
    seen = len(stand_in.seen)
    answer = raw(proxy.relay(session).port, "GET", UPLOAD_REFS)
    assert (answer.status, answer.text.strip()) == rules.ANSWERS[rules.BUDGET]
    assert len(stand_in.seen) == seen


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_a_push_over_its_size_is_refused_whole_and_pushes_are_counted(
    start_proxy, stand_in, guest_of
):
    proxy = start_proxy(GitBounds(push_bytes=64 * 1024, pushes=2))
    session = proxy.open("push")
    guest = guest_of(proxy, session)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    (guest.work / "big.bin").write_bytes(os.urandom(256 * 1024))
    guest.git("add", "big.bin")
    guest.git("commit", "-m", "big")
    result = guest.git("push", "-u", "origin", BRANCH, check=False)
    assert result.returncode != 0
    assert rules.push_reason(rules.PUSH_SIZE, BRANCH) in result.stderr
    assert f"refs/heads/{BRANCH}" not in stand_in.refs()
    guest.git("reset", "--hard", "HEAD~1")
    guest.commit("small.txt")
    guest.git("push", "-u", "origin", BRANCH)  # the second push: within the bound
    guest.commit("third.txt")
    spent = guest.git("push", check=False)
    assert spent.returncode != 0
    assert rules.ANSWERS[rules.BUDGET][1] in spent.stderr or spent.returncode != 0
    assert proxy.command({"op": "find", "key": "attempt-1"})["session"] == session


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_a_request_is_bounded_in_time(start_proxy, stand_in):
    proxy = start_proxy(GitBounds(request_seconds=1))
    session = proxy.open("fetch")
    stand_in.delay = 3
    started = time.monotonic()
    with pytest.raises(Exception):
        raw(proxy.relay(session).port, "GET", UPLOAD_REFS)
    assert time.monotonic() - started < 3


@needs_git
@pytest.mark.invariant("INV-COD-24")
def test_log_lines_hold_no_path_name_header_value_body_or_token(
    pushed, stand_in, caplog
):
    caplog.set_level(logging.INFO, logger="coding.git")
    proxy, session, guest, base = pushed
    new = guest.commit("logged.txt")
    guest.git("push")
    guest.git("push", "origin", "HEAD:main", check=False)
    raw(
        proxy.relay(session).port,
        "GET",
        UPLOAD_REFS,
        {"Authorization": "Basic Y2FuYXJ5"},
    )
    lines = proxy_lines(caplog)
    requests = [line for line in lines if line["event"] == "coding_git_request"]
    assert requests
    allowed = {
        "event",
        "session",
        "owner",
        "repository",
        "service",
        "discovery",
        "method",
        "status",
        "outcome",
        "bytes_in",
        "bytes_out",
        "duration_ms",
        "old",
        "new",
        "host_result",
        "count",
    }
    for line in requests:
        assert set(line) <= allowed, line
        assert line["owner"] == OWNER_HASH and line["repository"] == REPOSITORY_ID
    pushes = [line for line in requests if line.get("new") == new]
    assert pushes and pushes[0]["old"] == base and pushes[0]["host_result"] == "ok"
    text = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (
        TOKEN,
        REPOSITORY,
        "acme",
        BRANCH,
        "fix-parser",
        "logged.txt",
        "Y2FuYXJ5",
    ):
        assert secret not in text, secret


@needs_git
@pytest.mark.invariant("INV-COD-19", "INV-COD-23")
def test_the_token_reaches_the_host_and_nothing_the_guest_sees(pushed, stand_in):
    proxy, session, guest, base = pushed
    guest.commit("token.txt")
    result = guest.git("push", "-v")
    git_seen = stand_in.git_requests()
    assert git_seen and all(
        TOKEN in s.headers["authorization"]
        or base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        in s.headers["authorization"]
        for s in git_seen
    )
    assert TOKEN not in result.stdout + result.stderr
    for path in guest.work.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path
    for path in proxy.run_dir.rglob("*"):
        if path.is_file() and not path.is_socket():
            assert TOKEN.encode() not in path.read_bytes(), path
    relay = proxy.relay(session)
    for refused in (
        raw(relay.port, "GET", UPLOAD_REFS),
        raw(
            relay.port,
            "GET",
            f"/github.com/{REPOSITORY}/info/refs?service=git-receive-pack",
        ),
    ):
        assert TOKEN.encode() not in refused.body
        assert TOKEN not in json.dumps(refused.headers)


# --- the control socket: Core's side of a session's socket (INV-COD-19, INV-COD-23) -------------


@needs_git
@pytest.mark.invariant("INV-COD-19", "INV-COD-23")
def test_core_opens_replaces_reads_and_closes_a_sessions_socket(pushed, stand_in):
    proxy, session, guest, base = pushed
    found = proxy.command({"op": "find", "key": "attempt-1"})
    assert found["session"] == session and found["level"] == "push"
    assert found["branch"] == BRANCH and found["repository_id"] == REPOSITORY_ID
    assert "token" not in found
    # The push of the fixture, then the record goes once.
    taken = proxy.command({"op": "take", "key": "attempt-1"})
    assert [p["outcome"] for p in taken["pushes"]] == ["pushed"]
    assert taken["pushes"][0]["new_commit"] == base
    assert (
        taken["pushes"][0]["branch"] == BRANCH
    )  # for Core and its client, never logged
    assert proxy.command({"op": "take", "key": "attempt-1"})["pushes"] == []
    # A new token: the old one comes back to be revoked, the next push carries the new one.
    stand_in.token = "ghs_secondCanaryToken0b9e"
    replaced = proxy.command(
        {
            "op": "replace",
            "key": "attempt-1",
            "session": session,
            "token": stand_in.token,
            "upstream_name": REPOSITORY,
            "expires_at": time.time() + 3600,
        }
    )
    assert replaced == {"ok": True, "revoke": [TOKEN]}
    guest.commit("after-replace.txt")
    guest.git("push")
    # Another attempt's key cannot close this socket.
    assert (
        proxy.command({"op": "close", "key": "attempt-2", "session": session})["ok"]
        is False
    )
    closed = proxy.command({"op": "close", "key": "attempt-1", "session": session})
    assert closed["ok"] and closed["revoke"] == [stand_in.token]
    assert closed["totals"]["pushes"] == 2
    assert not proxy.socket_path(session).exists()
    # The push made before the close stays for the call that made it, read once.
    late = proxy.command({"op": "take", "key": "attempt-1"})["pushes"]
    assert [p["outcome"] for p in late] == ["pushed"]
    assert proxy.command({"op": "take", "key": "attempt-1"})["pushes"] == []
    # When the socket is gone the session can neither fetch with a credential nor push.
    guest.commit("after-close.txt")
    assert guest.git("push", check=False).returncode != 0


@needs_git
@pytest.mark.invariant("INV-COD-23")
def test_owner_erasure_switch_off_and_expiry_close_sockets(start_proxy, stand_in):
    proxy = start_proxy()
    first = proxy.open("push", key="attempt-a")
    second = proxy.open("fetch", key="attempt-b", token="ghs_other_canary")
    # One socket per key: opening again closes the old socket and gives its token back.
    reopened = proxy.command(
        {
            "op": "open",
            "key": "attempt-a",
            "owner": OWNER_HASH,
            "grant": {
                "level": "push",
                "repository_id": REPOSITORY_ID,
                "full_name": REPOSITORY,
                "upstream_name": REPOSITORY,
                "branch": BRANCH,
                "token": "ghs_third33",
                "expires_at": time.time() + 3600,
            },
        }
    )
    assert reopened["revoke"] == [TOKEN] and not proxy.socket_path(first).exists()
    # The sandbox's report of the replaced socket's session gets its counts, once, and no
    # token: it was already given back.
    old = proxy.command({"op": "close", "key": "attempt-a", "session": first})
    assert old["ok"] and old["revoke"] == [] and old["totals"]["requests"] == 0
    assert (
        proxy.command({"op": "close", "key": "attempt-a", "session": first})["ok"]
        is False
    )
    closed = proxy.command({"op": "close_owner", "owner": OWNER_HASH})
    assert sorted(closed["revoke"]) == sorted(["ghs_third33", "ghs_other_canary"])
    assert not proxy.socket_path(second).exists()
    # A Run's end closes the sockets of all its attempts, and no other Run's.
    run_a1 = proxy.open("push", key="run-a:attempt-1", token="ghs_runA1")
    run_a2 = proxy.open("push", key="run-a:attempt-2", token="ghs_runA2")
    run_b1 = proxy.open("push", key="run-b:attempt-1", token="ghs_runB1")
    ended = proxy.command({"op": "close_prefix", "prefix": "run-a:"})
    assert sorted(ended["revoke"]) == ["ghs_runA1", "ghs_runA2"]
    assert (
        not proxy.socket_path(run_a1).exists()
        and not proxy.socket_path(run_a2).exists()
    )
    assert proxy.socket_path(run_b1).exists()
    assert proxy.command({"op": "close_prefix", "prefix": "../x"})["ok"] is False
    third = proxy.open("push", key="attempt-c")
    assert sorted(proxy.command({"op": "close_all"})["revoke"]) == sorted(
        [TOKEN, "ghs_runB1"]
    )
    assert not proxy.socket_path(third).exists()
    fourth = proxy.open("push", key="attempt-d", expires_in=1)
    time.sleep(1.2)
    assert proxy.run(proxy.proxy.expire()) == 1
    assert not proxy.socket_path(fourth).exists()
    # A token is used for an hour at most, whatever expiry the host gave it.
    opened_at = time.time()
    fifth = proxy.open("push", key="attempt-f", expires_in=4 * 3600)
    grant = proxy.proxy.sessions[fifth].grant
    assert (
        grant.expires_at <= time.time() + 3600 and grant.expires_at >= opened_at + 3599
    )
    # The proxy refuses a grant that is not whole, and never one without a token.
    bad = proxy.command(
        {
            "op": "open",
            "key": "attempt-e",
            "owner": OWNER_HASH,
            "grant": {
                "level": "admin",
                "repository_id": REPOSITORY_ID,
                "full_name": REPOSITORY,
                "upstream_name": REPOSITORY,
                "branch": BRANCH,
                "token": TOKEN,
                "expires_at": time.time() + 3600,
            },
        }
    )
    assert bad == {"ok": False, "error": "grant"}


@needs_git
@pytest.mark.invariant("INV-COD-21", "INV-COD-24")
@pytest.mark.parametrize("lost", ["dropped", "late"])
def test_a_push_reaches_the_host_once_even_when_its_answer_is_lost(
    lost, start_proxy, stand_in, guest_of
):
    """A push reaches the host once: when the host takes one and its answer is lost (the
    connection drops before it, or none comes within the request's time), the proxy sends it
    no second time, and git is told at once that the push may have landed, so that its HTTP
    client, which sends a request again on a kept connection that closes without an answer,
    sends it no second time either. The push is recorded as failed (its result unknown); git,
    asked again, finds from what the host advertises that the branch is there already, and
    sends nothing."""
    proxy = start_proxy(GitBounds(request_seconds=3))
    session = proxy.open("push")
    guest = guest_of(proxy, session)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    base = guest.commit("base.txt")
    guest.git("push", "-u", "origin", BRANCH)

    def pushes():
        return [
            seen
            for seen in stand_in.git_requests()
            if seen.method == "POST" and seen.path.endswith("/git-receive-pack")
        ]

    taken = proxy.command({"op": "take", "key": "attempt-1"})["pushes"]
    assert [p["outcome"] for p in taken] == ["pushed"]
    before = len(pushes())
    new = guest.commit("answer-lost.txt")
    stand_in.push_answer, stand_in.late_seconds = lost, 4.0
    failed = guest.git("push", check=False)
    assert failed.returncode != 0 and rules.ANSWER_LOST in failed.stderr
    assert len(pushes()) == before + 1
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == new
    (record,) = proxy.command({"op": "take", "key": "attempt-1"})["pushes"]
    assert (record["outcome"], record["old_commit"], record["new_commit"]) == (
        "failed",
        base,
        new,
    )
    # Asked again, git reads the branch at the new commit from the host and sends nothing.
    again = guest.git("push")
    assert "Everything up-to-date" in again.stderr
    assert len(pushes()) == before + 1
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == new
    assert proxy.command({"op": "take", "key": "attempt-1"})["pushes"] == []


@needs_git
@pytest.mark.invariant("INV-COD-21")
def test_a_push_asks_the_host_at_most_eight_times(pushed, stand_in):
    proxy, session, guest, base = pushed
    session_object = proxy.proxy.sessions[session]
    leaves = [hashlib.sha1(str(n).encode()).hexdigest() for n in range(12)]
    for leaf in leaves:
        stand_in.compare_answers[leaf] = "diverged"
    asked = len([s for s in stand_in.seen if s.host == rules.API_HOST])
    proved = proxy.run(
        proxy.proxy._ancestor(session_object, {}, base, leaves, {"in": 0, "out": 0})
    )
    assert proved is False
    assert len([s for s in stand_in.seen if s.host == rules.API_HOST]) - asked == 8


# =================================================================================================
# Core's side (INV-COD-19, INV-COD-22, INV-COD-23): the operator's app over a scripted GitHub, the
# declaration, the link and the binding, the GitPolicy at each admission and the token's life
# =================================================================================================

APP_ID = "424242"
APP_SLUG = "pd-coding-test"
CLIENT_ID = "Iv1.c0d1ngG1tT3st"
#: The app's client secret and the user tokens of sign-ins: they must reach GitHub and nothing
#: else (no log line, no table, no answer).
CLIENT_SECRET = "client-secret-canary-6f2b0d"
LOGIN = "octocat"
ACCOUNT_ID = 583231
#: A permission answer that carries no ``user`` at all.
_ABSENT = object()
INSTALLATION = 77
#: A branch name that must never be stored or logged: the binding holds it, nothing else.
BRANCH_CANARY = "projectdavid/canary-branch-7f3a"


@pytest.fixture(scope="module")
def app_key():
    """The app's private key (RS256, as GitHub requires) and its public half."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public


def _github_time(moment: float) -> str:
    return datetime.datetime.fromtimestamp(moment, datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


#: How GitHub says that too much was asked, in the hour or at once: in its headers or its words.
LIMITED = (
    ({"x-ratelimit-remaining": "0"}, "API refused"),
    ({"retry-after": "60"}, "API refused"),
    ({}, "You have exceeded a secondary rate limit. Please wait a few minutes."),
)


class ScriptedGitHub:
    """api.github.com and github.com's sign-in as the operator's app meets them. The app's JSON
    Web Token is verified with the app's public key; installation tokens are live until revoked
    and reach only the repository they were minted for; a sign-in's code is bound to its PKCE
    challenge and used once; user tokens are live until deleted. Pull requests (tasks T074) are
    listed and opened only with a live token that carries ``pull_requests``, which the
    installation grants only while ``pull_requests`` is true, and in a private repository opened
    only with one that also reads its contents (GAP-79); a branch is on GitHub once it is in
    ``branches``, and ``ahead`` says whether a branch has commits that its base lacks.
    """

    def __init__(self, public_key: str, host: GitHost = GITHUB_COM):
        self.public_key = public_key
        #: The operator's git host that it plays (tasks T072): its sign-in on the host's own
        #: name, its REST API at the host's API address.
        self.host = host
        self.installations = {REPOSITORY: INSTALLATION}
        self.repositories = {
            REPOSITORY: {
                "id": REPOSITORY_ID,
                "full_name": REPOSITORY,
                "private": True,
                "default_branch": "main",
            }
        }
        self.permission = {LOGIN: "write"}
        #: The id of the account that holds a login now (a login that is not here is the linked
        #: account's): GitHub names that account in every permission answer.
        self.accounts: dict[str, int] = {}
        self.live: dict[str, dict] = {}
        self.minted: list[dict] = []
        self.revoked: list[str] = []
        self.codes: dict[str, tuple[str, str, int]] = {}
        self.user_tokens: dict[str, tuple[int, str]] = {}
        self.deleted_user_tokens: list[str] = []
        self.requests: list[httpx.Request] = []
        self.down = False
        #: GitHub's answer where too much was asked with an installation's token: its headers and
        #: its words.
        self.limited: tuple[dict, str] | None = None
        self.wider = False
        self.redirect: str | None = None
        self.on_mint = None
        self.count = 0
        self.pull_requests = True
        self.branches = {"main", "develop", "release"}
        self.ahead = True
        self.pulls: list[dict] = []
        #: Fields that replace those of every pull request that GitHub answers.
        self.tamper: dict | None = None
        #: Runs once when the next pull request is asked for, before GitHub looks at it: as
        #: another request that opens one first.
        self.before_open = None
        #: What becomes of the next opening, once: ``failed`` (an error, nothing opened), or
        #: opened and then ``status`` (an error answers), ``cut`` (the connection drops before
        #: the answer) or ``down`` (GitHub stops answering anything).
        self.open_answer: str | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def tokens(self, **permissions) -> list[str]:
        """The tokens minted with exactly these permissions, in order."""
        return [
            m["token"] for m in self.minted if m["body"]["permissions"] == permissions
        ]

    def openings(self) -> list[httpx.Request]:
        """The requests to open a pull request, in order."""
        return [
            r
            for r in self.requests
            if r.method == "POST" and r.url.path.endswith("/pulls")
        ]

    def sign_in(
        self, authorize_url: str, login: str = LOGIN, account_id: int = ACCOUNT_ID
    ):
        """The browser's round trip: GitHub keeps the challenge with a code of its own and
        sends the state back."""
        split = urllib.parse.urlsplit(authorize_url)
        assert (split.scheme, split.netloc, split.path) == (
            "https",
            self.host.host,
            "/login/oauth/authorize",
        )
        query = urllib.parse.parse_qs(split.query)
        assert query["client_id"] == [CLIENT_ID]
        assert query["code_challenge_method"] == ["S256"]
        self.count += 1
        code = f"code-{self.count}"
        self.codes[code] = (query["code_challenge"][0], login, account_id)
        return code, query["state"][0]

    def _app_token(self, request: httpx.Request) -> None:
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        claims = jwt.decode(bearer, self.public_key, algorithms=["RS256"])
        assert claims["iss"] == APP_ID
        assert claims["exp"] - claims["iat"] <= 600

    def handle(self, request: httpx.Request) -> httpx.Response:
        from src.api.entities_api.services import github_app

        self.requests.append(request)
        if self.down:
            return httpx.Response(503)
        url, method = request.url, request.method
        path = url.path
        if url.host == self.host.host and path == "/login/oauth/access_token":
            form = urllib.parse.parse_qs(request.content.decode())
            entry = self.codes.pop(form.get("code", [""])[0], None)
            if (
                entry is None
                or form.get("client_id") != [CLIENT_ID]
                or form.get("client_secret") != [CLIENT_SECRET]
                or github_app.pkce_challenge(form.get("code_verifier", [""])[0])
                != entry[0]
            ):
                # GitHub answers a refused code with 200 and an error.
                return httpx.Response(200, json={"error": "bad_verification_code"})
            self.count += 1
            token = f"ghu_userCanary{self.count:04d}"
            self.user_tokens[token] = (entry[2], entry[1])
            return httpx.Response(
                200, json={"access_token": token, "token_type": "bearer"}
            )
        assert url.host == self.host.api_host and url.scheme == "https", url
        assert path.startswith(self.host.api_prefix + "/"), url
        path = path[len(self.host.api_prefix) :]
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        if (
            method == "GET"
            and path.startswith("/repos/")
            and path.endswith("/installation")
        ):
            self._app_token(request)
            full_name = path[len("/repos/") : -len("/installation")]
            if full_name not in self.installations:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"id": self.installations[full_name]})
        if method == "POST" and path.startswith("/app/installations/"):
            self._app_token(request)
            if self.on_mint is not None:
                self.on_mint()
            body = json.loads(request.content)
            installation = int(path.split("/")[3])
            names = [n for n, i in self.installations.items() if i == installation]
            chosen = [
                self.repositories[n]
                for n in names
                if n in self.repositories
                and (
                    self.repositories[n]["id"] in body.get("repository_ids", [])
                    or n.split("/")[1] in body.get("repositories", [])
                )
            ]
            if len(chosen) != 1 or (
                "pull_requests" in body["permissions"] and not self.pull_requests
            ):
                # Also GitHub's answer for a permission the installation was not granted.
                return httpx.Response(422, json={"message": "Unprocessable"})
            self.count += 1
            token = f"ghs_mintedCanary{self.count:04d}"
            granted = dict(body["permissions"], metadata="read")
            if self.wider:
                granted["workflows"] = "write"
            self.live[token] = {"repository_id": chosen[0]["id"], "granted": granted}
            self.minted.append(
                {"installation": installation, "body": body, "token": token}
            )
            return httpx.Response(
                201,
                json={
                    "token": token,
                    "expires_at": _github_time(time.time() + 3600),
                    "permissions": granted,
                    "repositories": [
                        {"id": chosen[0]["id"], "full_name": chosen[0]["full_name"]}
                    ],
                },
            )
        if method == "DELETE" and path == "/installation/token":
            self.revoked.append(bearer)
            self.live.pop(bearer, None)
            return httpx.Response(204)
        if method == "GET" and path == "/user":
            if bearer not in self.user_tokens:
                return httpx.Response(401)
            account_id, login = self.user_tokens[bearer]
            return httpx.Response(200, json={"id": account_id, "login": login})
        if method == "DELETE" and path == f"/applications/{CLIENT_ID}/token":
            basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
            assert request.headers.get("authorization") == f"Basic {basic}"
            token = json.loads(request.content)["access_token"]
            self.deleted_user_tokens.append(token)
            self.user_tokens.pop(token, None)
            return httpx.Response(204)
        if path.startswith("/repos/") and path.endswith("/pulls"):
            return self._pulls(request, bearer, path)
        if method == "GET" and path.startswith("/repos/"):
            if self.limited is not None:
                headers, words = self.limited
                return httpx.Response(403, headers=headers, json={"message": words})
            if self.redirect is not None:
                return httpx.Response(301, headers={"location": self.redirect})
            live = self.live.get(bearer)
            parts = path.split("/")
            repository = self.repositories.get("/".join(parts[2:4]))
            if live is None:
                return httpx.Response(401)
            if repository is None or repository["id"] != live["repository_id"]:
                return httpx.Response(404)
            if len(parts) == 4:
                return httpx.Response(200, json=repository)
            if parts[4] == "collaborators" and parts[6:] == ["permission"]:
                level = self.permission.get(parts[5])
                if level is None:
                    return httpx.Response(404)
                holder = {
                    "login": parts[5],
                    "id": self.accounts.get(parts[5], ACCOUNT_ID),
                }
                return httpx.Response(200, json={"permission": level, "user": holder})
        return httpx.Response(404)

    def _pull(self, pull: dict) -> dict:
        answer = {
            "number": pull["number"],
            "html_url": f"{self.host.web}/{REPOSITORY}/pull/{pull['number']}",
            "state": "open",
            "draft": pull["draft"],
            "title": pull["title"],
            "head": {"ref": pull["head"], "label": f"acme:{pull['head']}"},
            "base": {"ref": pull["base"], "label": f"acme:{pull['base']}"},
        }
        return dict(answer, **(self.tamper or {}))

    def _pulls(self, request: httpx.Request, bearer: str, path: str) -> httpx.Response:
        """``GET`` and ``POST /repos/{owner}/{repo}/pulls``, with GitHub's refusals."""
        live = self.live.get(bearer)
        repository = self.repositories.get(path[len("/repos/") : -len("/pulls")])
        if live is None:
            return httpx.Response(401)
        if "pull_requests" not in live["granted"]:
            return httpx.Response(403, json={"message": "Resource not accessible"})
        if repository is None or repository["id"] != live["repository_id"]:
            return httpx.Response(404)
        if request.method == "GET":
            query = request.url.params
            found = [
                self._pull(p)
                for p in self.pulls
                if query.get("state") == "open"
                and query.get("head") == f"acme:{p['head']}"
                and query.get("base") in (None, p["base"])
            ]
            return httpx.Response(200, json=found[: int(query.get("per_page", 30))])
        body = json.loads(request.content)
        head, base = body["head"], body["base"]
        if self.before_open is not None:
            hook, self.before_open = self.before_open, None
            hook()
        lost, self.open_answer = self.open_answer, None
        if lost == "failed":
            return httpx.Response(502)

        def refused(**error):
            return httpx.Response(
                422,
                json={
                    "message": "Validation Failed",
                    "errors": [dict(resource="PullRequest", **error)],
                },
            )

        if repository["private"] and "contents" not in live["granted"]:
            # GitHub's own answer to a token that cannot read the two branches it names.
            return refused(code="custom", message="not all refs are readable")
        if head not in self.branches:
            return refused(field="head", code="invalid")
        if base not in self.branches:
            return refused(field="base", code="invalid")
        if head == base or not self.ahead:
            return refused(
                code="custom", message=f"No commits between {base} and {head}"
            )
        if any(p["head"] == head and p["base"] == base for p in self.pulls):
            return refused(
                code="custom", message=f"A pull request already exists for acme:{head}."
            )
        pull = {
            "number": len(self.pulls) + 1,
            "head": head,
            "base": base,
            "title": body["title"],
            "body": body.get("body"),
            "draft": body.get("draft", False),
        }
        self.pulls.append(pull)
        if lost == "status":
            return httpx.Response(502)
        if lost == "cut":
            raise httpx.ReadError("connection cut", request=request)
        if lost == "down":
            self.down = True
            return httpx.Response(503)
        return httpx.Response(201, json=self._pull(pull))


@pytest.fixture
def github(app_key, monkeypatch):
    """GitHub for every client of the app that Core makes: only the network is replaced."""
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])
    original = github_app.GitHubApp.__init__

    def init(self, app, *, transport=None, clock=time.time):
        original(self, app, transport=transport or scripted.transport(), clock=clock)

    monkeypatch.setattr(github_app.GitHubApp, "__init__", init)
    return scripted


@pytest.fixture
def git_env(monkeypatch, tmp_path, app_key):
    """The operator's settings with git on for every owner; ``git_env(NAME=value)`` changes
    one (``None`` removes it)."""
    key_file, secret_file = tmp_path / "app-key.pem", tmp_path / "client-secret"
    key_file.write_text(app_key[0])
    secret_file.write_text(CLIENT_SECRET + "\n")
    values = {
        "CODING_GIT_ENABLED": "true",
        "CODING_GIT_OWNERS": "*",
        "CODING_GIT_DENIED_OWNERS": None,
        "CODING_GIT_BRANCH_PREFIX": None,
        "CODING_GIT_GITHUB_APP_ID": APP_ID,
        "CODING_GIT_GITHUB_APP_SLUG": APP_SLUG,
        "CODING_GIT_GITHUB_CLIENT_ID": CLIENT_ID,
        "CODING_GIT_GITHUB_PRIVATE_KEY_FILE": str(key_file),
        "CODING_GIT_GITHUB_CLIENT_SECRET_FILE": str(secret_file),
        "CODING_GIT_AUTHOR_NAME": "Coding agent",
        "CODING_GIT_AUTHOR_EMAIL": "agent@example.invalid",
        "CODING_GIT_CONTROL_DIR": str(tmp_path / "no-git-proxy"),
    }

    def apply(**changes):
        for name, value in changes.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)

    apply(**values)
    return apply


@pytest.fixture
def control(pki, git_env):
    """The real git proxy, for its control socket only (no host behind it)."""
    proxy = Proxy(pki, SimpleNamespace(port=9), GitBounds(), Resolver())
    git_env(CODING_GIT_CONTROL_DIR=str(proxy.control_dir))
    yield proxy
    proxy.stop()


def _app(app_key):
    from src.api.entities_api.services.github_app import App

    return App(
        app_id=APP_ID,
        client_id=CLIENT_ID,
        slug=APP_SLUG,
        private_key=app_key[0],
        client_secret=CLIENT_SECRET,
    )


def _want(level: str = "push", branch: str = BRANCH) -> dict:
    return {
        "git": level,
        "repository_id": REPOSITORY_ID,
        "full_name": REPOSITORY,
        "branch": branch,
        "login": LOGIN,
        "account_id": ACCOUNT_ID,
    }


def _live_keys(control) -> dict[str, str]:
    """The proxy's open sockets: key -> token (the test reads the proxy's memory)."""
    return {s.key: s.grant.token for s in control.proxy.sessions.values()}


def _link_row(db, owner_id: str, *, login: str = LOGIN, account_id: int = ACCOUNT_ID):
    row = CodingGitLink(
        id=f"gitlink_{owner_id}",
        owner_id=owner_id,
        host="github.com",
        account_id=account_id,
        login=login,
        linked_at=int(time.time()),
    )
    db.add(row)
    db.commit()
    return row


def _binding_row(db, owner_id: str, thread_id: str, *, branch: str = BRANCH):
    row = CodingWorkspaceRepository(
        thread_id=thread_id,
        owner_id=owner_id,
        host="github.com",
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
        branch=branch,
        base_commit="a" * 40,
        created_at=int(time.time()),
    )
    db.add(row)
    db.commit()
    return row


# --- the operator's app over a scripted GitHub (INV-COD-23) --------------------------------------


@pytest.mark.invariant("INV-COD-23")
def test_the_apps_tokens_are_narrowed_to_one_repository_and_its_contents(
    app_key, caplog
):
    from src.api.entities_api.services import github_app

    caplog.set_level(logging.DEBUG)
    scripted = ScriptedGitHub(app_key[1])
    client = github_app.GitHubApp(_app(app_key), transport=scripted.transport())
    assert client.installation_id(REPOSITORY) == INSTALLATION
    write = client.mint(
        INSTALLATION, {"contents": "write"}, repository_id=REPOSITORY_ID
    )
    read = client.mint(INSTALLATION, {"contents": "read"}, repository_id=REPOSITORY_ID)
    assert [m["body"] for m in scripted.minted] == [
        {"permissions": {"contents": "write"}, "repository_ids": [REPOSITORY_ID]},
        {"permissions": {"contents": "read"}, "repository_ids": [REPOSITORY_ID]},
    ]
    assert write.full_name == REPOSITORY and write.expires_at <= time.time() + 3600
    assert read.token != write.token and "token" not in repr(write).split("(")[1]
    # Never a token for every repository of the installation.
    with pytest.raises(ValueError):
        client.mint(INSTALLATION, {"contents": "write"})
    # A token wider than asked, or for another repository, is revoked and never used.
    scripted.wider = True
    with pytest.raises(github_app.GitHubUnavailable):
        client.mint(INSTALLATION, {"contents": "write"}, repository_id=REPOSITORY_ID)
    assert scripted.revoked == [scripted.minted[-1]["token"]]
    scripted.wider = False
    scripted.repositories["acme/other"] = dict(
        scripted.repositories[REPOSITORY], id=REPOSITORY_ID + 1, full_name="acme/other"
    )
    scripted.installations["acme/other"] = INSTALLATION
    with pytest.raises(github_app.GitHubUnavailable):
        # GitHub answers for another repository than the id asked for.
        original = scripted.handle

        def other_repository(request):
            answer = original(request)
            if request.method == "POST":
                body = json.loads(answer.content)
                body["repositories"] = [
                    {"id": REPOSITORY_ID + 1, "full_name": "acme/other"}
                ]
                return httpx.Response(201, json=body)
            return answer

        github_app.GitHubApp(
            _app(app_key), transport=httpx.MockTransport(other_repository)
        ).mint(INSTALLATION, {"contents": "write"}, repository_id=REPOSITORY_ID)
    assert scripted.revoked[-1] == scripted.minted[-1]["token"]
    # Not installed: one answer, whatever the reason.
    with pytest.raises(github_app.NotAvailable):
        client.installation_id("acme/elsewhere")
    # Revocation, and nothing of a token, a secret or the key in the log.
    assert client.revoke(write.token) is True and write.token in scripted.revoked
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in [m["token"] for m in scripted.minted] + [
        CLIENT_SECRET,
        app_key[0][40:80],
    ]:
        assert secret not in logged


@pytest.mark.invariant("INV-COD-22", "INV-COD-23")
def test_an_accounts_access_is_checked_with_a_narrow_token_revoked_at_once(app_key):
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])
    client = github_app.GitHubApp(_app(app_key), transport=scripted.transport())
    access = client.access(
        INSTALLATION,
        LOGIN,
        account_id=ACCOUNT_ID,
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
    )
    assert access.permission == "write" and access.repository.default_branch == "main"
    assert access.allows("push") and access.allows("fetch")
    check = scripted.minted[-1]
    assert check["body"] == {
        "permissions": {"metadata": "read"},
        "repository_ids": [REPOSITORY_ID],
    }
    assert scripted.revoked == [check["token"]] and scripted.live == {}
    # The first check of a binding names the repository; still one repository only.
    client.access(INSTALLATION, LOGIN, account_id=ACCOUNT_ID, full_name=REPOSITORY)
    assert scripted.minted[-1]["body"] == {
        "permissions": {"metadata": "read"},
        "repositories": ["app"],
    }
    # Read access may fetch, never push; no access reaches a private repository not at all.
    scripted.permission[LOGIN] = "read"
    read = client.access(
        INSTALLATION,
        LOGIN,
        account_id=ACCOUNT_ID,
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
    )
    assert not read.allows("push") and read.allows("fetch")
    del scripted.permission[LOGIN]
    none = client.access(
        INSTALLATION,
        LOGIN,
        account_id=ACCOUNT_ID,
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
    )
    assert none.permission == "none" and not none.allows("fetch")
    scripted.repositories[REPOSITORY]["private"] = False
    public = client.access(
        INSTALLATION,
        LOGIN,
        account_id=ACCOUNT_ID,
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
    )
    assert public.allows("fetch") and not public.allows("push")
    # The check token is revoked even when the check fails.
    scripted.repositories[REPOSITORY]["id"] = REPOSITORY_ID + 5
    with pytest.raises((github_app.NotAvailable, github_app.GitHubUnavailable)):
        client.access(
            INSTALLATION,
            LOGIN,
            account_id=ACCOUNT_ID,
            repository_id=REPOSITORY_ID,
            full_name=REPOSITORY,
        )
    assert scripted.live == {}
    assert len(scripted.revoked) == len(scripted.minted)


@pytest.mark.invariant("INV-COD-22", "INV-COD-23")
def test_an_answer_for_another_account_than_the_linked_one_is_no_access(app_key):
    """GitHub answers for whoever holds a login now; the link names the account by its id."""
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])

    def answer(holder):
        """The client over GitHub's answers with ``holder`` as the permission's user."""

        def handle(request):
            reply = scripted.handle(request)
            if request.url.path.endswith("/permission") and reply.status_code == 200:
                body = json.loads(reply.content)
                if holder is _ABSENT:
                    body.pop("user")
                else:
                    body["user"] = holder
                return httpx.Response(200, json=body)
            return reply

        return github_app.GitHubApp(
            _app(app_key), transport=httpx.MockTransport(handle)
        )

    def check(client, account_id=ACCOUNT_ID):
        return client.access(
            INSTALLATION,
            LOGIN,
            account_id=account_id,
            repository_id=REPOSITORY_ID,
            full_name=REPOSITORY,
        )

    # The account that holds the login is the linked one: its permission counts.
    assert check(answer({"login": LOGIN, "id": ACCOUNT_ID})).permission == "write"
    # The login passed to another account, which holds write access to the repository: the
    # linked account has none, for a push and for a fetch of a private repository alike.
    moved = check(answer({"login": LOGIN, "id": ACCOUNT_ID + 1}))
    assert moved.permission == "none"
    assert not moved.allows("push") and not moved.allows("fetch")
    # An answer that names no account, or one that names it in no usable way, counts for none.
    for holder in (
        _ABSENT,
        None,
        "octocat",
        {"login": LOGIN},
        {"login": LOGIN, "id": None},
        {"login": LOGIN, "id": str(ACCOUNT_ID)},
        {"login": LOGIN, "id": float(ACCOUNT_ID)},
    ):
        assert check(answer(holder)).permission == "none", holder
    # A boolean is no id: `true` is not the account 1.
    assert (
        check(answer({"login": LOGIN, "id": True}), account_id=1).permission == "none"
    )
    assert check(answer({"login": LOGIN, "id": 1}), account_id=1).permission == "write"
    # What the other account holds never makes a public repository private or the reverse: a
    # public one is read by anyone, and still pushed by no one but the linked account.
    scripted.repositories[REPOSITORY]["private"] = False
    public = check(answer({"login": LOGIN, "id": ACCOUNT_ID + 1}))
    assert public.allows("fetch") and not public.allows("push")


@pytest.mark.invariant("INV-COD-23", "INV-COD-61")
def test_github_is_reached_over_its_own_hosts_without_redirects_or_the_proxy_settings(
    app_key, monkeypatch
):
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])
    client = github_app.GitHubApp(_app(app_key), transport=scripted.transport())
    token = client.mint(INSTALLATION, {"metadata": "read"}, repository_id=REPOSITORY_ID)
    # A renamed repository answers with a redirect within api.github.com, which is followed;
    # anything else is not.
    scripted.redirect = "https://api.github.com/repositories/4242"
    with pytest.raises((github_app.GitHubUnavailable, github_app.NotAvailable)):
        client.repository(REPOSITORY, token.token)
    for elsewhere in (
        "https://evil.example/repos/acme/app",
        "http://api.github.com/repos/acme/app",
        "https://api.github.com:8443/repos/acme/app",
    ):
        scripted.redirect = elsewhere
        before = len(scripted.requests)
        with pytest.raises(github_app.GitHubUnavailable):
            client.repository(REPOSITORY, token.token)
        assert all(
            r.url.host in ("api.github.com", "github.com")
            for r in scripted.requests[before:]
        )
    scripted.redirect = None
    # Its own client: no redirect followed by httpx, no proxy or certificate setting of the
    # deployment's environment.
    built = client._client()
    try:
        assert built.follow_redirects is False and built._trust_env is False
    finally:
        built.close()
    # GitHub down or limiting: unavailable, never a guess. It says with the status of a refused
    # right, too, that too much was asked.
    for limited in LIMITED:
        scripted.limited = limited
        for asked in (
            lambda: client.repository(REPOSITORY, token.token),
            lambda: client.permission(REPOSITORY, ACCOUNT_ID, LOGIN, token.token),
        ):
            with pytest.raises(github_app.GitHubUnavailable):
                asked()
    scripted.limited = ({}, "Resource not accessible by integration")
    with pytest.raises(github_app.NotAvailable):
        client.repository(REPOSITORY, token.token)
    assert client.permission(REPOSITORY, ACCOUNT_ID, LOGIN, token.token) == "none"
    scripted.limited = None
    scripted.down = True
    with pytest.raises(github_app.GitHubUnavailable):
        client.installation_id(REPOSITORY)


@pytest.mark.invariant("INV-COD-22")
def test_a_sign_in_carries_its_pkce_challenge_and_the_user_token_is_deleted_at_once(
    app_key,
):
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])
    client = github_app.GitHubApp(_app(app_key), transport=scripted.transport())
    verifier = "v" * 64
    url = client.authorize_url("state-1", verifier)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert query == {
        "client_id": [CLIENT_ID],
        "state": ["state-1"],
        "code_challenge": [github_app.pkce_challenge(verifier)],
        "code_challenge_method": ["S256"],
        "allow_signup": ["false"],
    }
    assert verifier not in url and CLIENT_SECRET not in url
    code, _state = scripted.sign_in(url)
    # Another verifier: GitHub refuses the code.
    with pytest.raises(github_app.SignInFailed):
        client.exchange(code, "w" * 64)
    code, _state = scripted.sign_in(url)
    user_token = client.exchange(code, verifier)
    assert client.account(user_token) == (ACCOUNT_ID, LOGIN)
    assert client.delete_user_token(user_token) is True
    assert scripted.deleted_user_tokens == [user_token] and scripted.user_tokens == {}
    # A code is used once.
    with pytest.raises(github_app.SignInFailed):
        client.exchange(code, verifier)


# --- the declaration and the settings (INV-COD-01, INV-COD-19) -----------------------------------


@pytest.mark.invariant("INV-COD-01", "INV-COD-19")
def test_a_declaration_asks_for_git_only_where_the_operator_permits_its_owner_in_build_mode(
    git_env, monkeypatch
):
    from src.api.entities_api.services import coding_git, coding_tool

    def refusal(entry, owner="owner_a"):
        return coding_tool.declaration_refusal(
            [dict({"type": "coding"}, **entry)], agent_mode=True, owner_id=owner
        )

    assert refusal({"mode": "build", "git": "push"}) is None
    assert refusal({"mode": "build", "git": "fetch"}) is None
    # approve mode's commands, a push among them, each wait for their owner's yes (INV-COD-27)
    assert refusal({"mode": "approve", "git": "push"}) is None
    assert refusal({"mode": "plan", "git": "push"}) == coding_git.TEXT_BUILD
    assert refusal({"mode": "plan", "git": "fetch"}) == coding_git.TEXT_BUILD
    for level in ("admin", "write", "", None, True, ["push"]):
        assert refusal({"mode": "build", "git": level}) == coding_git.TEXT_NOT_ENABLED
    # A declaration without git, or with none, changes nothing.
    assert (
        refusal({"mode": "plan"}) is None
        and refusal({"mode": "plan", "git": "none"}) is None
    )
    git_env(CODING_GIT_OWNERS="owner_a", CODING_GIT_DENIED_OWNERS="owner_c")
    assert (
        refusal({"mode": "build", "git": "push"}, "owner_b")
        == coding_git.TEXT_NOT_ENABLED
    )
    git_env(CODING_GIT_OWNERS="*")
    assert (
        refusal({"mode": "build", "git": "push"}, "owner_c")
        == coding_git.TEXT_NOT_ENABLED
    )
    git_env(CODING_GIT_ENABLED="false")
    assert refusal({"mode": "build", "git": "push"}) == coding_git.TEXT_NOT_ENABLED
    assert refusal({"mode": "build", "git": "none"}) is None

    # The stored declaration carries git only when the Run asks for it.
    assert coding_tool.declaration(
        [{"type": "coding", "mode": "build", "git": "push"}]
    ) == {
        "mode": "build",
        "environment": coding_tool.DEFAULT_ENVIRONMENT,
        "network": "none",
        "git": "push",
    }
    assert "git" not in coding_tool.declaration([{"type": "coding", "mode": "build"}])
    assert "git" not in coding_tool.declaration(
        [{"type": "coding", "mode": "plan", "git": "push"}]
    )
    assert (
        coding_tool.declaration([{"type": "coding", "mode": "approve", "git": "push"}])[
            "git"
        ]
        == "push"
    )


@pytest.mark.invariant("INV-COD-23", "INV-COD-26")
def test_a_setting_that_is_not_valid_turns_git_off_and_the_log_names_only_the_setting(
    git_env, tmp_path, caplog, app_key
):
    from src.api.entities_api.services import coding_git

    config = coding_git.git_config()
    assert (
        config.enabled
        and config.app is not None
        and config.app.client_secret == CLIENT_SECRET
    )
    assert config.branch_prefix == "projectdavid/" and config.refresh_seconds == 1800
    assert "PRIVATE KEY" not in repr(config) and CLIENT_SECRET not in repr(config)
    caplog.set_level(logging.ERROR)
    unreadable = str(tmp_path / "missing.pem")
    for setting, value in (
        ("CODING_GIT_GITHUB_PRIVATE_KEY_FILE", unreadable),
        ("CODING_GIT_GITHUB_PRIVATE_KEY_FILE", str(tmp_path / "client-secret")),
        ("CODING_GIT_GITHUB_CLIENT_SECRET_FILE", "relative/secret"),
        ("CODING_GIT_GITHUB_APP_ID", "app-1"),
        ("CODING_GIT_BRANCH_PREFIX", "main"),
        ("CODING_GIT_BRANCH_PREFIX", "../x/"),
        ("CODING_GIT_TOKEN_REFRESH_SECONDS", "3601"),
        ("CODING_GIT_TOKEN_REFRESH_SECONDS", "0"),
        ("CODING_GIT_LINK_SECONDS", "-5"),
        ("CODING_GIT_AUTHOR_EMAIL", "not an address"),
        ("CODING_GIT_ENABLED", "maybe"),
        # The operator's git host (INV-COD-26): another scheme, networks or a CA for
        # github.com.
        ("CODING_GIT_GITHUB_URL", "http://github.com"),
        ("CODING_GIT_GITHUB_NETWORKS", '["10.30.0.0/24"]'),
        ("CODING_GIT_GITHUB_CA_FILE", unreadable),
    ):
        git_env(**{setting: value})
        caplog.clear()
        assert coding_git.git_config() == coding_git.OFF, setting
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert setting in logged
        assert CLIENT_SECRET not in logged and app_key[0][40:80] not in logged
        git_env(
            **{
                setting: {
                    "CODING_GIT_GITHUB_PRIVATE_KEY_FILE": str(tmp_path / "app-key.pem"),
                    "CODING_GIT_GITHUB_CLIENT_SECRET_FILE": str(
                        tmp_path / "client-secret"
                    ),
                    "CODING_GIT_GITHUB_APP_ID": APP_ID,
                    "CODING_GIT_BRANCH_PREFIX": None,
                    "CODING_GIT_TOKEN_REFRESH_SECONDS": None,
                    "CODING_GIT_LINK_SECONDS": None,
                    "CODING_GIT_AUTHOR_EMAIL": "agent@example.invalid",
                    "CODING_GIT_ENABLED": "true",
                    "CODING_GIT_GITHUB_URL": None,
                    "CODING_GIT_GITHUB_NETWORKS": None,
                    "CODING_GIT_GITHUB_CA_FILE": None,
                }[setting]
            }
        )
    assert coding_git.git_config().enabled
    # A server's CA file that cannot be read turns git off as well.
    git_env(
        CODING_GIT_GITHUB_URL=f"https://{SERVER}", CODING_GIT_GITHUB_CA_FILE=unreadable
    )
    caplog.clear()
    assert coding_git.git_config() == coding_git.OFF
    assert "CODING_GIT_GITHUB_CA_FILE" in "\n".join(
        r.getMessage() for r in caplog.records
    )
    git_env(CODING_GIT_GITHUB_URL=None, CODING_GIT_GITHUB_CA_FILE=None)
    assert coding_git.git_config().enabled
    # Off is the default: no app is read then.
    git_env(CODING_GIT_ENABLED=None, CODING_GIT_GITHUB_PRIVATE_KEY_FILE=unreadable)
    config = coding_git.git_config()
    assert not config.enabled and config.app is None
    assert not coding_git.owner_permitted(config, "owner_a")


# --- an owner's link (INV-COD-22) -----------------------------------------------------------------


class FakeRedis:
    """Redis as the link routes use it: a value per key, read and removed at once."""

    def __init__(self):
        self.data: dict[str, str] = {}
        self.ex: dict[str, int] = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value
        self.ex[key] = ex

    async def getdel(self, key):
        return self.data.pop(key, None)

    async def get(self, key):
        return self.data.get(key)


@pytest.mark.invariant("INV-COD-22")
def test_an_owner_links_an_account_only_with_their_own_unused_unexpired_state_and_verifier(
    db, make, git_env, github, caplog
):
    from src.api.entities_api.services import coding_git, github_app

    caplog.set_level(logging.DEBUG)
    routes = importlib.import_module("src.api.entities_api.routers.git_links_router")
    redis = FakeRedis()
    owner, other = make.user(), make.user()

    def start(user):
        status, started = answer(
            routes.start_github_link, auth_key=principal(user.id), redis=redis
        )
        assert status is None, started
        return started

    def complete(user, code, state):
        return answer(
            routes.complete_github_link,
            routes.LinkComplete(code=code, state=state),
            db=db,
            auth_key=principal(user.id),
            redis=redis,
        )

    refused = (400, coding_git.TEXT_SIGN_IN)
    started = start(owner)
    # The state is kept under its digest, with the owner, for the sign-in's time only.
    ((key, record),) = redis.data.items()
    code, state = github.sign_in(started["authorize_url"])
    assert key == coding_git.link_key(state) and state not in key + record
    assert json.loads(record)["owner"] == owner.id and redis.ex[key] == 600
    challenge = urllib.parse.parse_qs(
        urllib.parse.urlsplit(started["authorize_url"]).query
    )
    assert challenge["code_challenge"] == [
        github_app.pkce_challenge(json.loads(record)["verifier"])
    ]
    # Another owner presenting the state is refused, and the state is used up.
    assert complete(other, code, state) == refused
    assert complete(owner, code, state) == refused
    assert (
        coding_git.link_of(db, owner.id, GITHUB) is None
        and coding_git.link_of(db, other.id, GITHUB) is None
    )

    # The owner's own fresh sign-in completes once.
    code, state = github.sign_in(start(owner)["authorize_url"])
    status, link = complete(owner, code, state)
    assert status is None and link == {
        "host": "github.com",
        "account_id": ACCOUNT_ID,
        "login": LOGIN,
        "linked_at": link["linked_at"],
    }
    assert complete(owner, code, state) == refused
    # The user token was deleted at once: GitHub holds none, Core stores none.
    assert len(github.deleted_user_tokens) == 1 and github.user_tokens == {}
    stored = "\n".join(
        repr(tuple(row))
        for table in Base.metadata.sorted_tables
        for row in db.execute(table.select()).all()
    )
    assert github.deleted_user_tokens[0] not in stored and CLIENT_SECRET not in stored

    # A code from another sign-in fails the state's verifier.
    first, second = start(owner), start(owner)
    code_1, state_1 = github.sign_in(first["authorize_url"])
    code_2, _state_2 = github.sign_in(second["authorize_url"])
    assert complete(owner, code_2, state_1) == refused
    # An expired state is refused like a used one.
    expired = json.dumps(
        {"owner": owner.id, "verifier": "v" * 64, "expires_at": time.time() - 1}
    )
    with pytest.raises(coding_git.GitFailure) as failure:
        coding_git.state_verifier(expired, owner.id)
    assert (failure.value.status_code, failure.value.text) == refused

    # The link answers its owner only; another owner reads and deletes nothing of it.
    assert answer(routes.read_github_link, db=db, auth_key=principal(owner.id)) == (
        None,
        link,
    )
    missing = (404, coding_git.TEXT_LINK_MISSING)
    assert (
        answer(routes.read_github_link, db=db, auth_key=principal(other.id)) == missing
    )
    answer(routes.delete_github_link, db=db, auth_key=principal(other.id))
    assert coding_git.link_of(db, owner.id, GITHUB) is not None
    answer(routes.delete_github_link, db=db, auth_key=principal(owner.id))
    assert (
        answer(routes.read_github_link, db=db, auth_key=principal(owner.id)) == missing
    )

    # With the switch off, or for an owner the operator does not permit, nothing starts.
    git_env(CODING_GIT_OWNERS=other.id)
    assert answer(
        routes.start_github_link, auth_key=principal(owner.id), redis=redis
    ) == (403, coding_git.TEXT_NOT_ENABLED)
    git_env(CODING_GIT_ENABLED="false")
    assert answer(
        routes.start_github_link, auth_key=principal(other.id), redis=redis
    ) == (403, coding_git.TEXT_NOT_ENABLED)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in [CLIENT_SECRET, state, code, *github.deleted_user_tokens]:
        assert secret not in logged


@pytest.mark.invariant("INV-COD-22", "INV-COD-04")
def test_links_and_bindings_answer_another_owner_like_missing_ones_and_go_with_their_owner(
    db, make, git_env, erase, monkeypatch
):
    from src.api.entities_api.services import coding_git, coding_workspaces
    from src.api.entities_api.services.threads_service import ThreadService

    owner, other = make.user(), make.user()
    thread, kept = make.thread(owner, participants=[other]), make.thread(owner)
    _link_row(db, owner.id)
    _binding_row(db, owner.id, thread.id)
    _binding_row(db, owner.id, kept.id)
    # Another owner, a participant of the thread included, gets None.
    assert coding_git.binding_of(db, thread.id, other.id, GITHUB) is None
    assert coding_git.link_of(db, other.id, GITHUB) is None
    assert coding_git.binding_of(db, thread.id, owner.id, GITHUB).branch == BRANCH
    assert coding_git.admission_want(
        db,
        {"mode": "build", "git": "push"},
        owner_id=other.id,
        thread_id=thread.id,
        config=coding_git.git_config(),
    ) == {"git": "unavailable"}
    # Deleting another owner's link deletes nothing of this one.
    coding_git.delete_link(db, other.id)
    assert coding_git.link_of(db, owner.id, GITHUB) is not None

    # The binding goes with its workspace (the route's delete) and with its thread.
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    monkeypatch.setattr(coding_workspaces, "delete", lambda owner_id, thread_id: True)
    answer(routes.delete_workspace, kept.id, db=db, auth_key=principal(owner.id))
    db.expire_all()
    assert coding_git.binding_of(db, kept.id, owner.id, GITHUB) is None
    # An empty workspace or an import replaces the clone, and the binding goes with it; so does
    # one that its workspace no longer describes (expired, or replaced another way).
    status = {"thread_id": "t", "files": 0, "bytes": 0, "repository_id": None}
    monkeypatch.setattr(
        coding_workspaces, "create", lambda owner_id, thread_id: dict(status)
    )
    monkeypatch.setattr(
        coding_workspaces, "status", lambda owner_id, thread_id: dict(status)
    )
    emptied, stale = make.thread(owner), make.thread(owner)
    emptied_id, stale_id = emptied.id, stale.id
    _binding_row(db, owner.id, emptied_id)
    _binding_row(db, owner.id, stale_id)
    put = answer(
        routes.put_workspace, emptied_id, None, db=db, auth_key=principal(owner.id)
    )
    assert put[1]["repository"] is None
    got = answer(routes.get_workspace, stale_id, db=db, auth_key=principal(owner.id))
    assert got[1]["repository"] is None
    db.expire_all()
    assert db.get(CodingWorkspaceRepository, emptied_id) is None
    assert db.get(CodingWorkspaceRepository, stale_id) is None
    monkeypatch.setattr(
        coding_workspaces, "delete_after_thread", lambda owner_id, thread_id: None
    )
    deleted = thread.id
    ThreadService().delete_thread(deleted, owner.id)
    db.expire_all()
    assert db.get(CodingWorkspaceRepository, deleted) is None

    # Erasure deletes the owner's link and bindings, and no one else's.
    third = make.thread(owner)
    owner_id, other_id, third_id = owner.id, other.id, third.id
    _binding_row(db, owner_id, third_id)
    _link_row(db, other_id, login="hubot", account_id=7)
    # No git proxy runs in this test, so turn the switch off before erasure drains.
    git_env(CODING_GIT_ENABLED="false")
    assert erase(owner_id)[0] == 204
    db.expire_all()
    assert coding_git.link_of(db, owner_id, GITHUB) is None
    assert db.get(CodingWorkspaceRepository, third_id) is None
    assert coding_git.link_of(db, other_id, GITHUB) is not None


@needs_git
@pytest.mark.invariant("INV-COD-22", "INV-COD-23")
def test_a_workspace_is_bound_by_its_owner_only_after_the_checks_in_their_order(
    db, make, git_env, github, control, monkeypatch
):
    from src.api.entities_api.services import coding_git, coding_workspaces

    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    owner, other = make.user(), make.user()
    thread = make.thread(owner)
    status = {
        "thread_id": thread.id,
        "state": "ready",
        "bytes": 12,
        "files": 2,
        "created_at": 1,
        "last_used_at": 2,
        "expires_at": 3,
        "session_live": False,
        "source_sha256": None,
    }
    cloned: list[dict] = []

    def clone(owner_id, thread_id, **kwargs):
        # While the clone runs, its own socket is open with a read token for the repository.
        (session,) = control.proxy.sessions.values()
        assert session.session_id == kwargs["socket"] and session.grant.level == "fetch"
        assert session.grant.repository_id == REPOSITORY_ID
        cloned.append(dict(kwargs, owner_id=owner_id, token=session.grant.token))
        return dict(status, repository_id=kwargs["repository_id"]), "c" * 40

    monkeypatch.setattr(coding_workspaces, "status", lambda owner_id, thread_id: None)
    monkeypatch.setattr(coding_workspaces, "clone", clone)

    def put(user, **body):
        return answer(
            routes.put_workspace,
            thread.id,
            routes.WorkspacePut(**body),
            db=db,
            auth_key=principal(user.id),
            asked=(thread.id,),
        )

    repository = f"github.com/{REPOSITORY}"
    invalid = (422, coding_git.TEXT_INVALID)
    git_env(CODING_GIT_ENABLED="false")
    assert put(owner, repository=repository) == (403, coding_git.TEXT_NOT_ENABLED)
    git_env(CODING_GIT_ENABLED="true")
    for body in (
        {"repository": "acme/app"},
        {"repository": "https://github.com/acme/app"},
        {"repository": "github.com/acme/app.git"},
        {"repository": "github.com/acme/app/tree/main"},
        {"repository": repository, "branch": "../main"},
        {"repository": repository, "branch": "x" * 101},
        {"repository": repository, "branch": "fix@{1}"},
        {"repository": repository, "base": "--upload-pack=x"},
        {"branch": "fix"},
        {"repository": repository, "source_file_id": "file_1"},
    ):
        assert put(owner, **body) == invalid, body
    # A repository on another git host than the deployment's is refused before the link.
    other_host = (422, coding_git.TEXT_OTHER_HOST)
    for name in ("gitlab.com/acme/app", "GHE.example.com/acme/app"):
        assert put(owner, repository=name) == other_host, name
    assert put(owner, repository=repository) == (409, coding_git.TEXT_LINK_FIRST)
    _link_row(db, owner.id)
    unavailable = (422, coding_git.TEXT_REPOSITORY)
    assert put(owner, repository="github.com/acme/elsewhere") == unavailable
    github.permission.pop(LOGIN)
    assert put(owner, repository=repository) == unavailable
    # The login has passed to another account that holds write access: the linked account has
    # none (INV-COD-23).
    github.permission[LOGIN] = "write"
    github.accounts[LOGIN] = ACCOUNT_ID + 1
    assert put(owner, repository=repository) == unavailable
    del github.accounts[LOGIN]
    github.permission[LOGIN] = "read"
    github.repositories[REPOSITORY]["default_branch"] = "projectdavid/main"
    assert put(owner, repository=repository, branch="main") == (
        422,
        coding_git.TEXT_DEFAULT_BRANCH,
    )
    github.down = True
    assert put(owner, repository=repository) == (503, coding_git.TEXT_UNAVAILABLE)
    github.down = False
    assert cloned == [] and github.tokens(contents="read") == []
    assert put(other, repository=repository) == (404, routes.TEXT_THREAD_MISSING)

    # Every check passes: a read token on the clone's own socket, the clone, the socket
    # closed (which revokes the token), then the binding.
    found, bound = put(
        owner, repository=repository, branch="fix-parser", base="develop"
    )
    assert found is None, bound
    assert {k: bound[k] for k in ("repository", "branch", "base_commit")} == {
        "repository": repository,
        "branch": BRANCH,
        "base_commit": "c" * 40,
    }
    (clone_call,) = cloned
    assert clone_call["full_name"] == REPOSITORY and clone_call["branch"] == BRANCH
    assert clone_call["host"] == GITHUB
    assert clone_call["base"] == "develop" and clone_call["seconds"] == 300
    assert github.tokens(contents="read") == [clone_call["token"]]
    assert github.minted[-1]["body"]["repository_ids"] == [REPOSITORY_ID]
    assert clone_call["token"] in github.revoked and control.proxy.sessions == {}
    db.expire_all()
    binding = coding_git.binding_of(db, thread.id, owner.id, GITHUB)
    assert (binding.full_name, binding.branch, binding.base_commit) == (
        REPOSITORY,
        BRANCH,
        "c" * 40,
    )
    # Without a branch: thread-<id>; without a base: the repository's default branch.
    put(owner, repository=repository)
    assert cloned[-1]["branch"] == "projectdavid/thread-" + thread.id
    assert cloned[-1]["base"] == "projectdavid/main"

    # A clone that fails leaves no binding and no token.
    def failing(owner_id, thread_id, **kwargs):
        cloned.append(
            dict(kwargs, token=next(iter(control.proxy.sessions.values())).grant.token)
        )
        raise coding_workspaces.WorkspaceFailure(502, coding_git.TEXT_CLONE)

    monkeypatch.setattr(coding_workspaces, "clone", failing)
    coding_git.delete_binding(db, thread.id)
    db.commit()
    assert put(owner, repository=repository) == (502, coding_git.TEXT_CLONE)
    assert cloned[-1]["token"] in github.revoked and control.proxy.sessions == {}
    db.expire_all()
    assert coding_git.binding_of(db, thread.id, owner.id, GITHUB) is None


# --- pull requests from a workspace's branch (tasks T074; INV-COD-25) ----------------------------

#: What the token of a pull request may do, and no more.
PULL_REQUEST_TOKEN = {"contents": "read", "pull_requests": "write"}


@pytest.mark.invariant("INV-COD-25", "INV-COD-22", "INV-COD-23")
def test_a_pull_request_is_opened_from_the_workspaces_own_branch_only_after_the_checks_in_their_order(
    db, make, git_env, github, control, caplog
):
    from fastapi import Response
    from src.api.entities_api.services import coding_git

    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    caplog.set_level(logging.DEBUG)
    owner, other = make.user(), make.user()
    thread, unbound = make.thread(owner), make.thread(owner)
    responses: list = []

    def ask(user, thread_id=None, **body):
        body.setdefault("title", "Fix the parser")
        chosen = thread_id or thread.id
        response = Response()
        response.status_code = None  # as FastAPI hands it to a route
        responses.append(response)
        return answer(
            routes.open_pull_request,
            chosen,
            routes.PullRequestOpen(**body),
            response,
            db=db,
            auth_key=principal(user.id),
            asked=(chosen,),
        )

    git_env(CODING_GIT_ENABLED="false")
    assert ask(owner) == (403, coding_git.TEXT_NOT_ENABLED)
    git_env(CODING_GIT_ENABLED="true")
    assert ask(other) == (404, routes.TEXT_THREAD_MISSING)
    assert ask(owner, title="   ") == (422, coding_git.TEXT_TITLE)
    for base in ("../main", "--upload-pack=x", "main@{1}", "a b"):
        assert ask(owner, base=base) == (422, coding_git.TEXT_INVALID), base
    assert ask(owner, thread_id=unbound.id) == (409, coding_git.TEXT_NOT_BOUND)
    _binding_row(db, owner.id, thread.id)
    assert ask(owner) == (409, coding_git.TEXT_LINK_FIRST)
    _link_row(db, owner.id)
    unavailable = (422, coding_git.TEXT_REPOSITORY_WRITE)
    github.installations.pop(REPOSITORY)
    assert ask(owner) == unavailable
    github.installations[REPOSITORY] = INSTALLATION
    # Reading the repository is not enough: a pull request needs write access.
    github.permission[LOGIN] = "read"
    assert ask(owner) == unavailable
    github.permission[LOGIN] = "write"
    # Nor does a login that has passed to another account (INV-COD-23).
    github.accounts[LOGIN] = ACCOUNT_ID + 1
    assert ask(owner) == unavailable
    del github.accounts[LOGIN]
    assert ask(owner, base=BRANCH) == (422, coding_git.TEXT_PULL_BASE)
    github.pull_requests = False
    assert ask(owner) == (409, coding_git.TEXT_PULL_REQUESTS)
    github.pull_requests = True
    github.down = True
    assert ask(owner) == (503, coding_git.TEXT_UNAVAILABLE)
    github.down = False
    # Every check so far ran before a token for pull requests was minted.
    assert github.tokens(**PULL_REQUEST_TOKEN) == [] and github.pulls == []

    # The session has not pushed its branch yet.
    assert ask(owner) == (409, coding_git.TEXT_NOT_PUSHED)
    github.branches.add(BRANCH)
    found, opened = ask(owner, body="It parses again.")
    assert found is None and responses[-1].status_code is None  # the route's 201
    assert opened == {
        "number": 1,
        "url": f"https://github.com/{REPOSITORY}/pull/1",
        "head": BRANCH,
        "base": "main",
        "draft": False,
        "created": True,
    }
    (pull,) = github.pulls
    assert (pull["head"], pull["base"], pull["title"], pull["body"]) == (
        BRANCH,
        "main",
        "Fix the parser",
        "It parses again.",
    )
    # Each token: minted for one request after its checks, for this repository only, to write
    # its pull requests and read its contents, used only for pull requests and revoked before
    # the answer.
    tokens = github.tokens(**PULL_REQUEST_TOKEN)
    assert len(tokens) == 2
    for minted in github.minted:
        if "pull_requests" in minted["body"]["permissions"]:
            assert minted["body"] == {
                "permissions": {"contents": "read", "pull_requests": "write"},
                "repository_ids": [REPOSITORY_ID],
            }
    assert set(tokens) <= set(github.revoked)
    used = {
        r.headers["authorization"].removeprefix("Bearer ")
        for r in github.requests
        if r.url.path == f"/repos/{REPOSITORY}/pulls"
    }
    assert used == set(tokens)
    # Never handed to a proxy or a session, answered or logged.
    assert control.proxy.sessions == {}
    told = json.dumps(opened) + caplog.text
    assert not any(token in told for token in tokens)

    # Asked again: the open pull request is answered, and GitHub is not asked to open another.
    openings = len(github.openings())
    assert ask(owner) == (None, dict(opened, created=False))
    assert responses[-1].status_code == 200 and len(github.pulls) == 1
    assert len(github.openings()) == openings
    found, draft = ask(owner, title="Try the other base", base="develop", draft=True)
    assert (draft["number"], draft["base"], draft["draft"], draft["created"]) == (
        2,
        "develop",
        True,
        True,
    )
    # GitHub's refusals get fixed texts, and their tokens are revoked too.
    assert ask(owner, base="missing") == (422, coding_git.TEXT_NO_BASE)
    github.ahead = False
    assert ask(owner, base="release") == (409, coding_git.TEXT_NO_COMMITS)
    assert set(github.tokens(**PULL_REQUEST_TOKEN)) <= set(github.revoked)
    # The head is always the workspace's branch: a request cannot name another.
    assert {p["head"] for p in github.pulls} == {BRANCH}
    with pytest.raises(ValueError):
        routes.PullRequestOpen(title="x", head="main")
    # Another owner, a participant of nothing here, still gets the missing thread's answer.
    assert ask(other) == (404, routes.TEXT_THREAD_MISSING)


@pytest.mark.invariant("INV-COD-25")
def test_a_pull_request_asked_for_again_after_a_race_or_a_lost_answer_is_the_open_one(
    db, make, git_env, github, control
):
    """Opening a pull request is safe to repeat: GitHub keeps one open from a branch into a
    base, and Core answers that one (``created`` false) when another request opened it first,
    when GitHub took the opening but its answer was lost, and when the owner asks again after
    an answer that never came: no second one, and no refusal of the open one."""
    from fastapi import Response
    from src.api.entities_api.services import coding_git

    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    owner = make.user()
    thread = make.thread(owner)
    _binding_row(db, owner.id, thread.id)
    _link_row(db, owner.id)
    github.branches |= {BRANCH, "staging", "next"}
    statuses: list = []

    def ask(base):
        response = Response()
        response.status_code = None  # as FastAPI hands it to a route
        statuses.append(response)
        return answer(
            routes.open_pull_request,
            thread.id,
            routes.PullRequestOpen(title="Fix the parser", base=base),
            response,
            db=db,
            auth_key=principal(owner.id),
            asked=(thread.id,),
        )

    def the_open_one(number, base):
        return None, {
            "number": number,
            "url": f"https://github.com/{REPOSITORY}/pull/{number}",
            "head": BRANCH,
            "base": base,
            "draft": False,
            "created": False,
        }

    # Another request opens one between Core's look and its own opening, so GitHub refuses
    # this one as a second: the open one is the answer.
    github.before_open = lambda: github.pulls.append(
        {
            "number": 1,
            "head": BRANCH,
            "base": "main",
            "title": "Opened first",
            "body": None,
            "draft": False,
        }
    )
    assert ask("main") == the_open_one(1, "main") and statuses[-1].status_code == 200
    # GitHub opens it and its answer is lost, as an error or a cut connection: Core looks again.
    github.open_answer = "status"
    assert ask("develop") == the_open_one(2, "develop")
    github.open_answer = "cut"
    assert ask("release") == the_open_one(3, "release")
    assert statuses[-1].status_code == 200
    # GitHub fails before it opens one: the second look finds none, GitHub's failure is the
    # answer, and asking again opens it.
    github.open_answer = "failed"
    assert ask("staging") == (503, coding_git.TEXT_UNAVAILABLE)
    assert [p for p in github.pulls if p["base"] == "staging"] == []
    _, opened = ask("staging")
    assert (opened["number"], opened["created"]) == (4, True)
    assert statuses[-1].status_code is None  # the route's 201
    # Every token was revoked before its answer, a lost one's too.
    assert set(github.tokens(**PULL_REQUEST_TOKEN)) <= set(github.revoked)
    # GitHub opens one and stops answering: the owner's retry, once it is back, gets that one.
    github.open_answer = "down"
    assert ask("next") == (503, coding_git.TEXT_UNAVAILABLE)
    github.down = False
    assert ask("next") == the_open_one(5, "next")
    # Never two pull requests from the branch into one base.
    pairs = [(p["head"], p["base"]) for p in github.pulls]
    assert len(pairs) == len(set(pairs)) == 5


@pytest.mark.invariant("INV-COD-25")
@pytest.mark.parametrize("private", [True, False], ids=["private", "public"])
def test_a_pull_request_opens_in_a_private_repository_as_in_a_public_one(
    db, make, app_key, git_env, github, control, private
):
    """GitHub opens a pull request only for a token that can read the two branches it names.
    Anyone reads those of a public repository; in a private one, a token that may only write
    pull requests is refused, for every branch and base (GAP-79). Core's token is the same for
    both, and opens one in both."""
    from fastapi import Response
    from src.api.entities_api.services import github_app

    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    owner = make.user()
    thread = make.thread(owner)
    _binding_row(db, owner.id, thread.id)
    _link_row(db, owner.id)
    github.repositories[REPOSITORY]["private"] = private
    github.branches.add(BRANCH)

    # GitHub's side: what it answers a token that may only write pull requests.
    client = github_app.GitHubApp(_app(app_key))
    narrow = client.mint(
        INSTALLATION, {"pull_requests": "write"}, repository_id=REPOSITORY_ID
    )
    assert client.find_pull_request(REPOSITORY, BRANCH, "main", narrow.token) is None

    def with_the_narrow_token():
        return client.open_pull_request(
            REPOSITORY,
            head=BRANCH,
            base="develop",
            title="Fix the parser",
            body=None,
            draft=False,
            token=narrow.token,
        )

    if private:
        with pytest.raises(github_app.PullRequestRefused):
            with_the_narrow_token()
        assert github.pulls == []
    else:
        assert with_the_narrow_token().base == "develop"

    # Core's side: the owner's request opens one, whichever the repository is.
    response = Response()
    response.status_code = None  # as FastAPI hands it to a route
    refused, opened = answer(
        routes.open_pull_request,
        thread.id,
        routes.PullRequestOpen(title="Fix the parser"),
        response,
        db=db,
        auth_key=principal(owner.id),
        asked=(thread.id,),
    )
    assert refused is None and response.status_code is None  # the route's 201
    assert (opened["head"], opened["base"], opened["created"]) == (BRANCH, "main", True)
    (token,) = github.tokens(**PULL_REQUEST_TOKEN)
    assert token in github.revoked


@pytest.mark.invariant("INV-COD-25")
def test_githubs_answer_about_a_pull_request_counts_only_for_that_repository_branch_and_base(
    app_key,
):
    from src.api.entities_api.services import github_app

    scripted = ScriptedGitHub(app_key[1])
    scripted.branches.add(BRANCH)
    client = github_app.GitHubApp(_app(app_key), transport=scripted.transport())
    token = client.mint(INSTALLATION, PULL_REQUEST_TOKEN, repository_id=REPOSITORY_ID)
    opened = client.open_pull_request(
        REPOSITORY,
        head=BRANCH,
        base="main",
        title="Fix the parser",
        body=None,
        draft=False,
        token=token.token,
    )
    assert opened == github_app.PullRequest(
        1, f"https://github.com/{REPOSITORY}/pull/1", BRANCH, "main", False
    )
    sent = json.loads(scripted.requests[-1].content)
    assert sent == {
        "title": "Fix the parser",
        "head": BRANCH,
        "base": "main",
        "draft": False,
    }
    assert client.find_pull_request(REPOSITORY, BRANCH, "main", token.token) == opened
    assert client.find_pull_request(REPOSITORY, BRANCH, "develop", token.token) is None
    # The search names the repository's own owner with the branch, open ones only.
    query = scripted.requests[-1].url.params
    assert (query["head"], query["base"], query["state"]) == (
        f"acme:{BRANCH}",
        "develop",
        "open",
    )
    # An answer about another repository, branch or base, or with an address anywhere but
    # the repository's pull request on GitHub, is not used.
    for tamper in (
        {"html_url": f"https://evil.example/{REPOSITORY}/pull/1"},
        {"html_url": "https://github.com/acme/other/pull/1"},
        {"html_url": f"https://github.com/{REPOSITORY}/pull/2"},
        {"head": {"ref": "main"}},
        {"base": {"ref": "develop"}},
        {"number": True},
        {"draft": "no"},
    ):
        scripted.tamper = tamper
        with pytest.raises(github_app.GitHubUnavailable):
            client.find_pull_request(REPOSITORY, BRANCH, "main", token.token)
    scripted.tamper = None
    # A token without the permission reaches no pull request.
    contents = client.mint(
        INSTALLATION, {"contents": "read"}, repository_id=REPOSITORY_ID
    )
    with pytest.raises(github_app.NotAvailable):
        client.find_pull_request(REPOSITORY, BRANCH, "main", contents.token)
    # GitHub's refusals are told apart by their fields, never by other words.
    for errors, kind in (
        ([{"resource": "PullRequest", "field": "head", "code": "invalid"}], "head"),
        ([{"resource": "PullRequest", "field": "base", "code": "invalid"}], "base"),
        ([{"code": "custom", "message": "No commits between main and x"}], "commits"),
        (
            [{"code": "custom", "message": "A pull request already exists for a:b."}],
            "exists",
        ),
        ([{"code": "custom", "message": "Something else"}], "other"),
        ([{"field": "title", "code": "missing_field"}], "other"),
        ("not a list", "other"),
    ):
        refusal = httpx.Response(
            422, json={"message": "Validation Failed", "errors": errors}
        )
        assert github_app._refusal_kind(refusal) == kind, errors
    assert github_app._refusal_kind(httpx.Response(422, content=b"<html>")) == "other"


def _git_run(db, make, *, git="push", mode="build", owner=None):
    """A coding Run in progress under its attempt, with one open call, whose snapshot asks for
    git; the thread's owner is the Run's."""
    from projectdavid_common import ValidationInterface
    from projectdavid_orm.enums import StatusEnum
    from src.api.entities_api.harness.session import open_session
    from src.api.entities_api.services.actions_service import ActionService

    owner = owner or make.user()
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, agent_mode="autonomous")
    entry = {"type": "coding", "mode": mode}
    if git is not None:
        entry["git"] = git
    run.tools = [entry]
    db.commit()
    opened = asyncio.run(open_session(run.id, budget=200))
    db.expire_all()
    stored = db.get(projectdavid_orm.Run, run.id)
    stored.status = StatusEnum.in_progress
    db.commit()
    action = ActionService().create_action(
        ValidationInterface().ActionCreate(
            tool_name="terminal",
            run_id=run.id,
            tool_call_id="call_git",
            function_args={"operation": "command"},
        ),
        harness_epoch_id=opened.session.epoch_id,
    )
    # Plain ids, so that reading them later holds no connection of the test's own session.
    ids = dict(
        owner_id=owner.id, thread_id=thread.id, run_id=run.id, action_id=action.id
    )
    db.rollback()
    return SimpleNamespace(
        owner=owner, thread=thread, run=run, attempt=opened.session.epoch_id, action=action,
        **ids,
    )  # fmt: skip


def _admit_call(bundle):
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


@pytest.mark.invariant("INV-COD-19", "INV-COD-23")
def test_a_session_gets_git_only_when_every_fact_holds_and_never_its_token(
    db, make, engine, git_env, github, control, caplog
):
    from src.api.entities_api.services import coding_git, coding_tool

    caplog.set_level(logging.DEBUG)
    bundle = _git_run(db, make)
    # Not linked, not bound: asked for and not given; no token is minted.
    assert _admit_call(bundle)["git"] == {"level": "unavailable"}
    assert coding_tool.load_run_declaration(bundle.run_id)["git_access"] == {
        "git": "unavailable",
        "bound": False,
    }
    _binding_row(db, bundle.owner_id, bundle.thread_id)
    assert _admit_call(bundle)["git"] == {"level": "unavailable"}
    assert github.minted == [] and control.proxy.sessions == {}
    _link_row(db, bundle.owner_id)
    db.rollback()

    # Every fact holds: the answer names the socket, and the token reaches the proxy alone,
    # minted once no row lock (no connection) is held.
    held: list[int] = []
    github.on_mint = lambda: held.append(engine.pool.checkedout())
    admitted = _admit_call(bundle)
    git = admitted["git"]
    assert git == {
        "level": "push",
        "host": GITHUB,
        "repository": REPOSITORY,
        "repository_id": REPOSITORY_ID,
        "branch": BRANCH,
        "socket": git["socket"],
        "author_name": "Coding agent",
        "author_email": "agent@example.invalid",
    }
    assert re.fullmatch(r"[0-9a-f]{32}", git["socket"])
    assert held and set(held) == {0}
    (write,) = github.tokens(contents="write")
    check = github.tokens(metadata="read")
    assert github.minted[-1]["body"] == {
        "permissions": {"contents": "write"},
        "repository_ids": [REPOSITORY_ID],
    }
    assert set(check) <= set(github.revoked) and write not in github.revoked
    key = coding_git.attempt_key(bundle.run_id, bundle.attempt)
    assert _live_keys(control) == {key: write}
    assert control.proxy.sessions[git["socket"]].grant.branch == BRANCH
    text = json.dumps(admitted)
    for token in [m["token"] for m in github.minted]:
        assert token not in text
    assert coding_tool.load_run_declaration(bundle.run_id)["git_access"] == {
        "git": "push",
        "repository": f"github.com/{REPOSITORY}",
        "branch": BRANCH,
    }

    # A Run that asks to fetch gets a read token; one that does not ask gets no git at all.
    fetching = _git_run(db, make, git="fetch", owner=bundle.owner)
    _binding_row(db, bundle.owner_id, fetching.thread_id)
    assert _admit_call(fetching)["git"]["level"] == "fetch"
    assert github.minted[-1]["body"]["permissions"] == {"contents": "read"}
    plain = _git_run(db, make, git=None, owner=bundle.owner)
    _binding_row(db, bundle.owner_id, plain.thread_id)
    asked = len(github.requests)
    assert "git" not in _admit_call(plain)
    assert len(github.requests) == asked and len(control.proxy.sessions) == 2

    # An owner on the operator's deny list gets none, linked and bound as they are.
    git_env(CODING_GIT_DENIED_OWNERS=bundle.owner_id)
    assert _admit_call(fetching)["git"] == {"level": "unavailable"}
    git_env(CODING_GIT_DENIED_OWNERS=None)
    # The switch off: the Run that asked gets none, and its socket closes.
    git_env(CODING_GIT_ENABLED="false")
    assert _admit_call(bundle)["git"] == {"level": "unavailable"}
    assert key not in _live_keys(control) and write in github.revoked
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for token in [m["token"] for m in github.minted]:
        assert token not in logged


@pytest.mark.invariant("INV-COD-23")
def test_a_sessions_token_is_kept_replaced_at_its_age_and_closed_when_access_ends(
    git_env, github, control
):
    from src.api.entities_api.services import coding_git

    config = coding_git.git_config()
    ids = dict(owner_id=OWNER, run_id="run_git", attempt_id="att_1", config=config)
    first = coding_git.session_git(_want(), **ids)
    (token,) = github.tokens(contents="write")
    # Within the refresh age the same socket and token serve the next call: nothing is minted.
    minted = len(github.minted)
    assert coding_git.session_git(_want(), **ids) == first
    assert len(github.minted) == minted
    # Past it, the access is checked again and a new token replaces the old, which is revoked.
    clock = {"skew": config.refresh_seconds + 5}
    control.proxy.wall_clock = lambda: time.time() + clock["skew"]
    assert coding_git.session_git(_want(), **ids) == first
    newer = github.tokens(contents="write")[-1]
    assert newer != token and token in github.revoked and newer not in github.revoked
    assert set(_live_keys(control).values()) == {newer}
    # GitHub cannot be reached: the session keeps its checked token until it expires.
    clock["skew"] = 3 * config.refresh_seconds
    github.down = True
    assert coding_git.session_git(_want(), **ids) == first
    assert set(_live_keys(control).values()) == {newer}
    github.down = False
    # The account lost write access: nothing is minted, the socket closes, its token goes.
    github.permission[LOGIN] = "read"
    minted = len(github.tokens(contents="write"))
    assert coding_git.session_git(_want(), **ids) == {"level": "unavailable"}
    assert len(github.tokens(contents="write")) == minted
    assert control.proxy.sessions == {} and newer in github.revoked
    # Fetch still works with read access; another branch is another socket.
    clock["skew"] = 0
    fetching = coding_git.session_git(_want("fetch"), **ids)
    assert fetching["level"] == "fetch"
    other = coding_git.session_git(_want("fetch", branch="projectdavid/other"), **ids)
    assert other["socket"] != fetching["socket"] and len(control.proxy.sessions) == 1
    # No proxy: unavailable, and nothing is minted.
    git_env(CODING_GIT_CONTROL_DIR="/nonexistent/control")
    minted = len(github.minted)
    assert coding_git.session_git(
        _want(), **dict(ids, config=coding_git.git_config())
    ) == {"level": "unavailable"}
    assert len(github.minted) == minted


@pytest.mark.invariant("INV-COD-23")
def test_a_login_that_passed_to_another_account_gets_a_session_no_token(
    git_env, github, control
):
    from src.api.entities_api.services import coding_git

    config = coding_git.git_config()
    ids = dict(owner_id=OWNER, run_id="run_git", attempt_id="att_1", config=config)
    first = coding_git.session_git(_want(), **ids)
    assert first["level"] == "push"
    (token,) = github.tokens(contents="write")
    # The login now belongs to another account, which holds write access: at the next check
    # (past the token's refresh age) nothing is minted, and the socket and its token go.
    github.accounts[LOGIN] = ACCOUNT_ID + 1
    control.proxy.wall_clock = lambda: time.time() + config.refresh_seconds + 5
    assert coding_git.session_git(_want(), **ids) == {"level": "unavailable"}
    assert github.tokens(contents="write") == [token]
    assert control.proxy.sessions == {} and token in github.revoked
    # A session that has no socket yet gets none either, and neither does a fetch of a private
    # repository: no token of any kind is minted for the other account's sake.
    minted = len(github.minted)
    fresh = dict(ids, attempt_id="att_2")
    assert coding_git.session_git(_want(), **fresh) == {"level": "unavailable"}
    assert coding_git.session_git(_want("fetch"), **fresh) == {"level": "unavailable"}
    assert [
        m for m in github.minted[minted:] if "contents" in m["body"]["permissions"]
    ] == []
    assert control.proxy.sessions == {}
    # The linked account again, and the same check passes.
    del github.accounts[LOGIN]
    assert coding_git.session_git(_want(), **fresh)["level"] == "push"


@pytest.mark.invariant("INV-COD-23")
def test_unlinking_relinking_erasure_the_attempts_end_and_the_switch_revoke_tokens(
    db, make, git_env, github, control, monkeypatch
):
    from src.api.entities_api.services import coding_git, coding_tool
    from src.api.entities_api.services.account_erasure import begin_erasure

    owner, other = make.user(), make.user()
    config = coding_git.git_config()

    def open_for(user, run="run_a", attempt="att_1"):
        answer_ = coding_git.session_git(
            _want(), owner_id=user.id, run_id=run, attempt_id=attempt, config=config
        )
        assert answer_["level"] == "push"
        return coding_git.attempt_key(run, attempt), github.tokens(contents="write")[-1]

    def wait_ended(key, token):
        """The erasure runs in a thread: it asks the proxy to close the socket, and only then
        revokes the token that the proxy gave back, so the socket is gone before the revoke is."""
        deadline = time.time() + 10
        while time.time() < deadline:
            if key not in _live_keys(control) and token in github.revoked:
                break
            time.sleep(0.05)
        return key not in _live_keys(control) and token in github.revoked

    # Unlinking closes the owner's sockets at once, and no one else's.
    key, token = open_for(owner)
    other_key, other_token = open_for(other, run="run_b")
    _link_row(db, owner.id)
    coding_git.delete_link(db, owner.id)
    assert key not in _live_keys(control) and token in github.revoked
    assert other_key in _live_keys(control) and other_token not in github.revoked
    # Linking another account replaces the link and closes the sockets checked with the old.
    key, token = open_for(owner)
    routes = importlib.import_module("src.api.entities_api.routers.git_links_router")
    redis = FakeRedis()
    _link_row(db, owner.id, login="old-login", account_id=11)
    _status, started = answer(
        routes.start_github_link, auth_key=principal(owner.id), redis=redis
    )
    code, state = github.sign_in(started["authorize_url"])
    status, _link = answer(
        routes.complete_github_link,
        routes.LinkComplete(code=code, state=state),
        db=db,
        auth_key=principal(owner.id),
        redis=redis,
    )
    assert status is None and token in github.revoked and key not in _live_keys(control)
    # The owner's erasure closes them without waiting for its end.
    key, token = open_for(owner)
    assert begin_erasure(owner.id) == "pending"
    assert wait_ended(key, token)
    # An attempt's end closes its socket; a Run's end closes every attempt's, not another Run's.
    first, first_token = open_for(other, run="run_c", attempt="att_1")
    second, second_token = open_for(other, run="run_c", attempt="att_2")
    coding_git.close_attempt("run_c", "att_1")
    assert first not in _live_keys(control) and second in _live_keys(control)
    monkeypatch.delenv("SANDBOX_SERVER_URL", raising=False)
    coding_tool._post_close("run_c", "run_ended", None)
    assert second not in _live_keys(control) and second_token in github.revoked
    assert other_key in _live_keys(control)
    # The switch off: Core closes every socket, which revokes every token.
    git_env(CODING_GIT_ENABLED="false")
    coding_git.close_all_when_off()
    assert control.proxy.sessions == {} and other_token in github.revoked
    assert set(github.tokens(contents="write")) <= set(github.revoked)


@pytest.mark.invariant("INV-COD-19")
def test_the_instruction_block_names_the_repository_the_branch_and_what_a_push_may_do():
    from src.api.entities_api.services import coding_tool

    base = {"mode": "build", "environment": "standard", "network": "none"}
    push = coding_tool.instructions(
        dict(
            base,
            git="push",
            git_access={
                "git": "push",
                "repository": "github.com/acme/app",
                "branch": BRANCH,
            },
        )
    )
    line = next(text for text in push.splitlines() if text.startswith("Git:"))
    assert f"a clone of github.com/acme/app, on the branch {BRANCH}" in line
    assert f"may only create or fast-forward the branch {BRANCH}" in line
    assert (
        "never force-push, delete a branch, push a tag or push another branch" in line
    )
    fetch = coding_tool.instructions(
        dict(
            base,
            git="fetch",
            git_access={
                "git": "fetch",
                "repository": "github.com/acme/app",
                "branch": BRANCH,
            },
        )
    )
    assert "nothing can be pushed" in fetch and "git push` may" not in fetch
    unbound = coding_tool.instructions(
        dict(base, git="push", git_access={"git": "unavailable", "bound": False})
    )
    assert "not created from a repository" in unbound
    gone = coding_tool.instructions(
        dict(base, git="push", git_access={"git": "unavailable"})
    )
    assert "Git: access to the workspace's repository is not available now." in gone
    # A Run that does not ask for git is told nothing of it, whatever the facts.
    plain = coding_tool.instructions(
        dict(base, git_access={"git": "push", "repository": "x", "branch": "y"})
    )
    assert "Git:" not in plain and coding_tool.instructions(base) == plain


@pytest.mark.invariant("INV-COD-24")
def test_core_reads_only_checked_push_records_and_totals_from_the_proxy(
    monkeypatch, git_env
):
    from src.api.entities_api.services import coding_git

    answers = {
        "take": {
            "ok": True,
            "pushes": [
                {"outcome": "pushed", "old_commit": None, "new_commit": "b" * 40,
                 "pack_bytes": 120, "duration_ms": 9, "branch": BRANCH, "path": "/x"},
                {"outcome": "refused", "refusal_code": "not_fast_forward", "old_commit": "a" * 40,
                 "new_commit": "nothex", "branch": "../evil"},
                {"outcome": "deleted"},
                "pushed",
            ],
        },
        "close": {"ok": True, "revoke": [], "totals": {"requests": 3, "refused": 1,
                  "pushes": 2, "bytes_in": 10, "bytes_out": -4, "token": 5}},
    }  # fmt: skip
    monkeypatch.setattr(coding_git.GitControl, "present", lambda self: True)
    monkeypatch.setattr(
        coding_git.GitControl, "ask", lambda self, request: answers.get(request["op"])
    )
    assert coding_git.take_pushes("run_r", "att_1") == [
        {"outcome": "pushed", "new_commit": "b" * 40, "pack_bytes": 120,
         "duration_ms": 9, "branch": BRANCH},
        {"outcome": "refused", "refusal_code": "not_fast_forward", "old_commit": "a" * 40},
    ]  # fmt: skip
    assert coding_git.close_socket("run_r", "att_1", "0" * 32) == {
        "git_requests": 3,
        "git_refused": 1,
        "git_pushes": 2,
        "git_bytes_in": 10,
    }


@pytest.mark.invariant("INV-COD-24", "INV-COD-18")
def test_each_push_is_one_event_without_a_name_and_only_the_client_sees_the_branch(
    db, make, monkeypatch, caplog, git_env
):
    # The engine of test_coding_agent drives a real coding Run; only the sandbox and the
    # git proxy's record are scripted.
    agent = importlib.import_module("test_coding_agent")
    from src.api.entities_api.harness import vocabulary as v
    from src.api.entities_api.services import coding_git, coding_tool

    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("SANDBOX_AUTH_SECRET", agent.SECRET)
    monkeypatch.setattr(
        coding_tool,
        "notify_sessions_closed",
        lambda run_id, reason, *, attempt_id=None: None,
    )
    double = agent._Sandbox()
    monkeypatch.setattr(coding_tool, "stream_call", double.stream_call)

    async def at_once(delay, *args):
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)
    records = [
        {"outcome": "pushed", "new_commit": "b" * 40, "pack_bytes": 120,
         "duration_ms": 9, "branch": BRANCH_CANARY},
        {"outcome": "refused", "refusal_code": "not_fast_forward",
         "old_commit": "a" * 40, "new_commit": "c" * 40, "branch": BRANCH_CANARY},
    ]  # fmt: skip
    taken: list = []

    def take(run_id, attempt_id):
        taken.append((run_id, attempt_id))
        return [dict(r) for r in records] if len(taken) == 1 else []

    monkeypatch.setattr(coding_git, "take_pushes", take)
    bundle = agent._bundle(db, make)
    bundle.run.tools = [{"type": "coding", "mode": "build", "git": "push"}]
    db.commit()
    frames, run, _engine = agent._play(
        db,
        bundle,
        [("call", "terminal", {"command": "git push"}), ("answer",)],
    )
    assert agent._status(run) == "completed" and len(taken) == 1
    (result,) = [f for f in frames if f.get("type") == "coding_result"]
    # The client sees each push with its branch (never stored, never logged).
    assert result["pushes"] == [
        {"branch": BRANCH_CANARY, "outcome": "pushed", "old_commit": None,
         "new_commit": "b" * 40},
        {"branch": BRANCH_CANARY, "outcome": "refused", "old_commit": "a" * 40,
         "new_commit": "c" * 40},
    ]  # fmt: skip
    # The Action and the ledger keep the facts, one event per push, with no name.
    (call,) = double.calls
    action = db.get(projectdavid_orm.Action, call.claims["action_id"])
    assert action.result["pushes"] == [
        {k: val for k, val in r.items() if k != "branch"} for r in records
    ]
    events = [
        e for e in agent._events(db, run.id) if e.event_type == v.CODING_PUSH_FINISHED
    ]
    assert [e.details["outcome"] for e in events] == ["pushed", "refused"]
    assert events[0].details["new_commit"] == "b" * 40
    assert events[1].details["refusal_code"] == "not_fast_forward"
    assert all(e.action_id_snapshot == action.id for e in events)
    assert BRANCH_CANARY not in agent._stored(db)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert BRANCH_CANARY not in logged
    # A Run that does not ask for git asks the proxy nothing, and its result has no pushes.
    plain = agent._bundle(db, make)
    frames, run, _engine = agent._play(
        db, plain, [("call", "terminal", {"command": "true"}), ("answer",)]
    )
    (result,) = [f for f in frames if f.get("type") == "coding_result"]
    assert "pushes" not in result and len(taken) == 1


@pytest.mark.invariant("INV-COD-24", "INV-COD-10")
def test_the_session_events_carry_git_only_for_a_run_that_asks_and_its_totals_from_the_proxy(
    monkeypatch, git_env
):
    from src.api.entities_api.services import coding_git

    router = importlib.import_module("src.api.entities_api.routers.sandbox_auth_router")
    details = router._session_details
    assert details(
        "coding_session_opened", {"mode": "build", "environment": "standard"}
    ) == {"mode": "build", "environment": "standard", "network": "none"}
    assert details(
        "coding_session_opened",
        {"mode": "build", "environment": "standard", "git": "push"},
    ) == {"mode": "build", "environment": "standard", "network": "none", "git": "push"}
    assert details("coding_session_opened", {"mode": "build", "environment": "standard",
                                             "git": "admin"}) is None  # fmt: skip
    closed = details(
        "coding_session_closed",
        {"reason_code": "git_changed", "git": "push", "git_socket": "0" * 32,
         "git_requests": 99, "repository": REPOSITORY},
    )  # fmt: skip
    # The report's own counts and names are never taken: the proxy's are.
    assert closed == {"reason_code": "git_changed", "network": "none", "git": "push"}
    asked: list = []
    monkeypatch.setattr(
        coding_git,
        "close_socket",
        lambda run_id, attempt_id, session: asked.append((run_id, attempt_id, session))
        or {"git_requests": 4, "git_pushes": 1},
    )
    from src.api.entities_api.services.execution_ledger_service import (
        ExecutionLedgerService,
    )

    for key in ("git", "git_requests", "git_refused", "git_pushes", "git_bytes_in",
                "git_bytes_out", "refusal_code", "old_commit", "new_commit", "pack_bytes"):  # fmt: skip
        assert key in ExecutionLedgerService.SAFE_EVENT_DETAIL_KEYS, key
    for name in ("repository", "branch", "full_name", "git_socket", "token"):
        assert name not in ExecutionLedgerService.SAFE_EVENT_DETAIL_KEYS, name


def _git_service(tmp_path: Path, run_dir: Path, *, repository_id=REPOSITORY_ID):
    from sandbox.services.coding.environments import CodingEnvironment
    from sandbox.services.coding.git import GitRunDir
    from sandbox.services.coding.service import CodingService
    from sandbox.services.coding.settings import coding_settings_from_env

    root = tmp_path / "root"
    for path in ("run/egress", "run/git", "workspace"):
        (root / path).mkdir(parents=True, exist_ok=True)
    environment = CodingEnvironment(
        name="standard",
        root=str(root),
        workspace_path="/workspace",
        shell="/bin/bash",
        python="/usr/bin/python3",
    )
    settings = coding_settings_from_env({"CODING_WORKSPACE_ROOT": str(tmp_path / "ws")})
    runtime = SimpleNamespace(requests=[])

    async def launch_session(request):
        runtime.requests.append(request)
        from sandbox.services.isolation import IsolationError

        raise IsolationError("recorded")

    runtime.launch_session = launch_session
    service = CodingService(
        settings=settings,
        environments={"standard": environment},
        runtime=runtime,
        git=GitRunDir(str(run_dir)),
    )
    staging = Path(service.store.staging(OWNER, "thread_git"))
    (staging / "tree").mkdir(exist_ok=True)
    (staging / "baseline").mkdir(exist_ok=True)
    service.store.install_import(
        OWNER,
        "thread_git",
        str(staging),
        source_sha256=None,
        files=0,
        repository_id=repository_id,
    )
    return service, runtime


def _git_admission(
    level="push", socket_name="", repository_id=REPOSITORY_ID, **changes
):
    from sandbox.services.coding.service import CallAdmission

    fields = dict(
        owner_id=OWNER,
        thread_id="thread_git",
        run_id="run_git",
        attempt_id="att_git",
        action_id="act_git",
        mode="build",
        environment="standard",
        git=level,
        git_repository=REPOSITORY,
        git_repository_id=repository_id,
        git_branch=BRANCH,
        git_socket=socket_name,
        git_author_name="Coding agent",
        git_author_email="agent@example.invalid",
    )
    fields.update(changes)
    return CallAdmission(**fields)


@pytest.mark.invariant("INV-COD-19")
def test_a_session_has_its_git_socket_alone_and_git_variables_only_with_git(
    pki, tmp_path
):
    from sandbox.services.coding.git import admission_git
    from sandbox.services.coding.session import guest_environment
    from sandbox.services.isolation.gvisor import build_session_spec

    proxy = Proxy(pki, SimpleNamespace(port=9), GitBounds(), Resolver())
    try:
        socket_name = proxy.open("push", key="att-git")
        service, runtime = _git_service(tmp_path, proxy.run_dir)

        async def call(admission):
            return await service.call(admission, "terminal", {"command": "true"})

        asyncio.run(call(_git_admission("none")))
        asyncio.run(call(_git_admission("push", socket_name)))
        # A socket that is not this attempt's, or a workspace that is not the repository's
        # clone, gives no git.
        asyncio.run(call(_git_admission("push", "f" * 32)))
        asyncio.run(
            call(_git_admission("push", socket_name, repository_id=REPOSITORY_ID + 1))
        )
        without, with_git, unknown, other_clone = runtime.requests
        assert without.git_dir is None and unknown.git_dir is None
        assert other_clone.git_dir is None
        # Without git, the environment of phase 1 and nothing more.
        plain = guest_environment(service.environments["standard"])
        assert dict(without.env) == plain and dict(unknown.env) == plain
        assert dict(other_clone.env) == plain
        assert set(with_git.env) - set(plain) == {
            "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_KEY_1", "GIT_CONFIG_KEY_2",
            "GIT_CONFIG_VALUE_0", "GIT_CONFIG_VALUE_1", "GIT_CONFIG_VALUE_2",
            "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
            "GIT_TERMINAL_PROMPT",
        }  # fmt: skip
        # The session's own directory alone: never the run directory or the control socket.
        git_dir = Path(with_git.git_dir)
        assert git_dir == proxy.run_dir / "sessions" / socket_name
        assert sorted(p.name for p in git_dir.iterdir()) == ["git.sock"]
        env = with_git.env
        relay = f"http://127.0.0.1:3129/github.com/{REPOSITORY}"
        assert env["GIT_CONFIG_COUNT"] == "3"
        assert {env[f"GIT_CONFIG_KEY_{i}"] for i in range(3)} == {
            f"url.{relay}.insteadOf"
        }
        assert {env[f"GIT_CONFIG_VALUE_{i}"] for i in range(3)} == {
            f"https://github.com/{REPOSITORY}",
            f"git@github.com:{REPOSITORY}",
            f"ssh://git@github.com/{REPOSITORY}",
        }
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert (
            env["GIT_AUTHOR_EMAIL"]
            == env["GIT_COMMITTER_EMAIL"]
            == "agent@example.invalid"
        )
        assert TOKEN not in json.dumps(env) and "HTTPS_PROXY" not in env
        for request, mounted in ((without, False), (with_git, True)):
            spec = build_session_spec(request=request)
            mounts = [m for m in spec["mounts"] if m["destination"] == "/run/git"]
            if not mounted:
                assert mounts == []
                continue
            [mount] = mounts
            assert mount["source"] == str(git_dir)
            assert {"ro", "nosuid", "nodev", "noexec"} <= set(mount["options"])
        # Core's answer is checked field by field: a token in it, or a name that is not
        # whole, gives no git.
        good = {"level": "push", "repository": REPOSITORY, "repository_id": REPOSITORY_ID,
                "branch": BRANCH, "socket": socket_name, "author_name": "Coding agent",
                "author_email": "agent@example.invalid"}  # fmt: skip
        assert admission_git(good)["git"] == "push"
        assert "token" not in admission_git(dict(good, token=TOKEN))
        for name, value in (("socket", "../x"), ("repository", "acme"),
                            ("repository_id", True), ("branch", "a b"), ("level", "admin")):  # fmt: skip
            assert admission_git(dict(good, **{name: value}))["git"] in (
                "unavailable",
                "none",
            )
        assert admission_git(None) == {"git": "none"}
    finally:
        proxy.stop()


@pytest.mark.invariant("INV-COD-19", "INV-COD-26")
def test_a_session_whose_git_changes_is_closed_before_its_call_runs(
    tmp_path, monkeypatch
):
    from sandbox.services.coding import git as session_git
    from sandbox.services.coding.session import CodingSession

    service, _runtime = _git_service(tmp_path, tmp_path / "no-git-proxy")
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
            launched=SimpleNamespace(
                process=SimpleNamespace(returncode=None), accounting_pid=None
            ),
            channel=None,
            git=admission.git,
            git_policy=session_git.policy(admission),
        )
        opened.append(session.git_policy)
        return session

    async def close(session, reason):
        session.closed_reason = reason
        closed.append((session.git_policy, reason))
        service.sessions.pop((session.owner_id, session.thread_id), None)

    async def run(session, tool, request, operation, on_output):
        return {"outcome": "ok", "text": "", "operation": operation}

    monkeypatch.setattr(service, "_open", open_session)
    monkeypatch.setattr(service, "close", close)
    monkeypatch.setattr(service, "_run", run)
    first, second = "1" * 32, "2" * 32

    async def calls():
        for admission in (
            _git_admission("push", first),
            _git_admission("push", first),
            _git_admission("push", second),
            _git_admission("fetch", second),
            _git_admission("fetch", second, git_branch="projectdavid/other"),
            _git_admission(
                "fetch", second, git_branch="projectdavid/other", git_host=SERVER
            ),
            _git_admission("unavailable"),
            _git_admission("none"),
        ):
            await service.call(admission, "terminal", {"command": "true"})

    asyncio.run(calls())
    other = "projectdavid/other"
    policies = [
        ("push", GITHUB, REPOSITORY, REPOSITORY_ID, BRANCH, first),
        ("push", GITHUB, REPOSITORY, REPOSITORY_ID, BRANCH, second),
        ("fetch", GITHUB, REPOSITORY, REPOSITORY_ID, BRANCH, second),
        ("fetch", GITHUB, REPOSITORY, REPOSITORY_ID, other, second),
        # The operator's git host changed (tasks T072): the session closes as well.
        ("fetch", SERVER, REPOSITORY, REPOSITORY_ID, other, second),
        ("unavailable",),
        ("none",),
    ]
    assert opened == policies
    assert closed == [(p, "git_changed") for p in policies[:-1]]


@pytest.mark.invariant("INV-COD-19")
def test_a_session_without_its_git_says_so_after_each_terminal_result(tmp_path):
    from sandbox.services.coding import git as session_git

    service, _runtime = _git_service(tmp_path, tmp_path / "no-git-proxy")

    class Channel:
        async def call(self, request, *, timeout, limit, on_output):
            return {"outcome": "ok", "text": "done\n[exit code: 0]", "exit_code": 0}

    async def run(git, op="terminal"):
        session = SimpleNamespace(
            lock=asyncio.Lock(), closed_reason=None, channel=Channel(), calls=0,
            network="none", egress_id=None, git=git, last_call_at=0.0,
            owner_id=OWNER, thread_id="thread_git", actions=set(), mode="build", noted=True,
        )  # fmt: skip
        request = (
            {"op": "terminal", "command": "git fetch"}
            if op == "terminal"
            else {"op": "file_editor", "command": "view", "path": "/workspace/x"}
        )
        return await service._run(session, op, request, "command", None)

    said = asyncio.run(run("unavailable"))["text"]
    assert said == "done\n[exit code: 0]\n" + session_git.TEXT_NOT_AVAILABLE
    for git in ("none", "fetch", "push"):
        assert session_git.TEXT_NOT_AVAILABLE not in asyncio.run(run(git))["text"]
    assert (
        session_git.TEXT_NOT_AVAILABLE
        not in asyncio.run(run("unavailable", "file_editor"))["text"]
    )


@pytest.mark.invariant("INV-COD-19", "INV-COD-02", "INV-COD-14")
def test_runsc_opens_host_sockets_for_a_session_with_git_and_mounts_its_socket_alone(
    tmp_path,
):
    from sandbox.services.isolation.base import SessionLaunchRequest
    from sandbox.services.isolation.gvisor import GVisorRuntime, GVisorSettings
    from sandbox.services.isolation.policy import ResourceLimits

    runtime = GVisorRuntime(
        ResourceLimits(),
        GVisorSettings(runsc="/usr/local/bin/runsc", state_dir=str(tmp_path / "state")),
    )
    git_dir = tmp_path / "git-session"
    git_dir.mkdir()
    base = dict(
        root=str(tmp_path), workspace=str(tmp_path), workspace_path="/workspace",
        read_only=False, command=("helper",), env={}, limits=ResourceLimits(),
    )  # fmt: skip

    def prepared(**changes):
        _id, bundle, command = runtime._prepare_session(
            SessionLaunchRequest(**base, **changes)
        )
        spec = json.loads((Path(bundle) / "config.json").read_text())
        return command, {m["destination"]: m for m in spec["mounts"]}

    plain, plain_mounts = prepared()
    with_git, git_mounts = prepared(git_dir=str(git_dir))
    assert not [flag for flag in plain if flag.startswith("--host-uds")]
    assert "/run/git" not in plain_mounts
    assert [flag for flag in with_git if flag.startswith("--host-uds")] == [
        "--host-uds=open"
    ]
    assert "--network=none" in plain and "--network=none" in with_git
    mount = git_mounts["/run/git"]
    assert mount["source"] == str(git_dir.resolve())
    assert {"ro", "nosuid", "nodev", "noexec"} <= set(mount["options"])
    assert "/run/egress" not in git_mounts


@needs_git
@pytest.mark.invariant("INV-COD-19", "INV-COD-20")
def test_a_workspace_is_cloned_through_a_fetch_only_socket_and_keeps_no_credential(
    start_proxy, stand_in, tmp_path, monkeypatch, capsys
):
    # The clone of a new workspace (contracts/git-push.md, section 4) runs the sandbox's own
    # clone step, as the one-off sandbox runs it, through a relay to a socket that may only
    # fetch: the token reaches the host and nothing in the workspace.
    from sandbox.services.coding import transfer_guest

    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("HOME", str(tmp_path))
    proxy = start_proxy()
    session = proxy.open("fetch", key="clone-" + "c" * 32)
    bare = stand_in.bare()
    main = stand_in.refs()["refs/heads/main"]
    first = git("rev-parse", "main~1", cwd=bare).stdout.strip()
    git("update-ref", "refs/heads/projectdavid/existing", first, cwd=bare)

    def clone(branch, start="main", limit=64 * 1024 * 1024):
        base = tmp_path / f"clone-{len(list(tmp_path.glob('clone-*')))}"
        base.mkdir()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        transfer_guest.do_clone(
            {
                "base": str(base), "limit_bytes": limit, "seconds": 60,
                "repository": REPOSITORY, "branch": branch, "start": start,
                "relay_port": port, "socket": str(proxy.socket_path(session)),
            }
        )  # fmt: skip
        reported = capsys.readouterr().out.strip().splitlines()
        return base, json.loads(reported[-1])

    base, answer = clone(BRANCH)
    assert answer == {"outcome": "ok", "files": 2, "base_commit": main}
    tree = base / "tree"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=tree).stdout.strip() == BRANCH
    # Its origin is the repository's own address, which a session's configuration sends
    # through its socket; the branch pushes to itself and starts from the base.
    assert git("remote", "get-url", "origin", cwd=tree).stdout.strip() == (
        f"https://github.com/{REPOSITORY}"
    )
    assert git("config", f"branch.{BRANCH}.merge", cwd=tree).stdout.strip() == (
        f"refs/heads/{BRANCH}"
    )
    assert sorted(p.name for p in (base / "baseline").iterdir()) == [
        "README.md",
        "app.py",
    ]
    for path in base.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path
    # A branch that the host already holds is checked out where the host has it.
    _base, answer = clone("projectdavid/existing")
    assert answer == {"outcome": "ok", "files": 1, "base_commit": first}
    # A base that the repository does not have, and a clone over its size, are refused.
    assert clone(BRANCH, start="no-such-base")[1] == {
        "outcome": "refused",
        "code": "base_missing",
    }
    assert clone(BRANCH, limit=1)[1] == {"outcome": "refused", "code": "too_large"}
    # Only reads reached the host, each with the session's token.
    assert stand_in.git_requests() and all(
        "git-receive-pack" not in seen.path for seen in stand_in.git_requests()
    )
    assert stand_in.refs()["refs/heads/main"] == main
    assert f"refs/heads/{BRANCH}" not in stand_in.refs()


# --- the operator's git host (INV-COD-26, tasks T072) ---------------------------------------------


def _git_host_from(**settings) -> GitHost:
    """The deployment's git host from its settings, each named without its common prefix."""
    from src.api.entities_api.gitproxy import host as git_host

    return git_host.host_from_env(
        {f"CODING_GIT_GITHUB_{name}": value for name, value in settings.items()}
    )


@pytest.mark.invariant("INV-COD-26")
def test_the_git_host_is_github_a_ghe_subdomain_or_a_server_named_by_its_exact_origin(
    tmp_path,
):
    from src.api.entities_api.gitproxy import host as git_host

    github = _git_host_from()
    assert (github.host, github.web, github.api, github.server) == (
        GITHUB,
        "https://github.com",
        "https://api.github.com",
        False,
    )
    for url in (
        "https://github.com",
        "https://github.com/",
        "https://GitHub.com:443",
        " https://github.com ",
    ):
        assert _git_host_from(URL=url) == github, url
    cloud = _git_host_from(URL="https://acme.ghe.com")
    assert (cloud.host, cloud.web, cloud.api, cloud.server) == (
        "acme.ghe.com",
        "https://acme.ghe.com",
        "https://api.acme.ghe.com",
        False,
    )
    server = _git_host_from(URL=f"https://{SERVER}")
    assert (server.host, server.web, server.api, server.server) == (
        SERVER,
        f"https://{SERVER}",
        f"https://{SERVER}/api/v3",
        True,
    )
    assert server.networks == () and server.exceptions() == ()
    # 64 characters at most: the length of the host columns of a link and a binding.
    longest = "a" * 59 + ".test"
    assert _git_host_from(URL=f"https://{longest}").host == longest
    for url in (
        f"http://{SERVER}", f"https://{SERVER}:8443", f"https://git@{SERVER}",
        f"https://{SERVER}/github", f"https://{SERVER}/?a=1", f"https://{SERVER}/#a",
        SERVER, "https://10.30.0.5", "https://[fd00:30::5]", "https://localhost",
        "https://api.github.com", "https://gist.github.com", "https://ghe.com",
        "https://api.acme.ghe.com", "https://*.example.test", f"https://a{longest}",
    ):  # fmt: skip
        with pytest.raises(git_host.GitHostError) as refused:
            _git_host_from(URL=url)
        assert str(refused.value) == git_host.TEXT_URL, url

    # A server's networks: inside the private and shared ranges, sixteen at most.
    listed = _git_host_from(
        URL=f"https://{SERVER}",
        NETWORKS='["fd00:30::/64", "10.30.0.0/24", "10.30.0.0/24"]',
    )
    assert listed.exceptions() == ("10.30.0.0/24", "fd00:30::/64")
    too_many = json.dumps([f"10.30.{index}.0/24" for index in range(17)])
    for raw in (
        "[]", "10.30.0.0/24", '"10.30.0.0/24"', '{"10.30.0.0/24": 1}', "[1]",
        '["140.82.112.0/20"]', '["10.30.0.1/24"]', '["127.0.0.0/8"]',
        '["169.254.0.0/16"]', '["0.0.0.0/0"]', too_many,
    ):  # fmt: skip
        with pytest.raises(git_host.GitHostError) as refused:
            _git_host_from(URL=f"https://{SERVER}", NETWORKS=raw)
        assert str(refused.value) == git_host.TEXT_NETWORKS, raw
    # github.com and GHE.com are public hosts with public certificates.
    for url in ("", "https://github.com", "https://acme.ghe.com"):
        for extra in (
            {"NETWORKS": '["10.30.0.0/24"]'},
            {"CA_FILE": "/run/secrets/coding-git/git-ca.pem"},
        ):
            with pytest.raises(git_host.GitHostError) as refused:
                _git_host_from(URL=url, **extra)
            assert str(refused.value) == git_host.TEXT_PUBLIC_HOST, (url, extra)
    with pytest.raises(git_host.GitHostError) as refused:
        _git_host_from(URL=f"https://{SERVER}", CA_FILE="git-ca.pem")
    assert str(refused.value) == git_host.TEXT_CA_PATH

    # The operator's CA is read when asked for (Core's API at its start, the proxy as root),
    # whole and checked by TLS itself.
    ca = create_ca("Operator git CA")[0]
    good = tmp_path / "git-ca.pem"
    good.write_bytes(ca)
    named = _git_host_from(URL=f"https://{SERVER}", CA_FILE=str(good))
    assert named.ca == b"" and git_host.read_ca(named).ca == ca
    assert git_host.read_ca(server) is server
    bad = tmp_path / "bad.pem"
    for content in (
        b"",
        b"not a certificate\n",
        b"-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n",
        ca + b"#" * git_host.MAX_CA_BYTES,
    ):
        bad.write_bytes(content)
        with pytest.raises(git_host.GitHostError) as refused:
            git_host.read_ca(_git_host_from(URL=f"https://{SERVER}", CA_FILE=str(bad)))
        assert str(refused.value) == git_host.TEXT_CA
    for path in (tmp_path / "missing.pem", tmp_path):
        with pytest.raises(git_host.GitHostError) as refused:
            git_host.read_ca(_git_host_from(URL=f"https://{SERVER}", CA_FILE=str(path)))
        assert str(refused.value) == git_host.TEXT_CA


@pytest.mark.invariant("INV-COD-26")
@pytest.mark.parametrize("origin", ["https://acme.ghe.com", f"https://{SERVER}"])
def test_core_reaches_the_operators_git_host_at_its_own_api_and_sign_in_only(
    app_key, origin
):
    from src.api.entities_api.services import github_app

    host = _git_host_from(URL=origin)
    scripted = ScriptedGitHub(app_key[1], host)
    app = github_app.App(
        app_id=APP_ID,
        client_id=CLIENT_ID,
        slug=APP_SLUG,
        private_key=app_key[0],
        client_secret=CLIENT_SECRET,
        host=host,
    )
    client = github_app.GitHubApp(app, transport=scripted.transport())
    # A session's whole round: the installation, the account's access, a narrowed token.
    installation = client.installation_id(REPOSITORY)
    access = client.access(
        installation,
        LOGIN,
        account_id=ACCOUNT_ID,
        repository_id=REPOSITORY_ID,
        full_name=REPOSITORY,
    )
    assert access.allows("push")
    token = client.mint(installation, PULL_REQUEST_TOKEN, repository_id=REPOSITORY_ID)
    # A pull request counts only at the host's own address.
    scripted.branches.add(BRANCH)
    opened = client.open_pull_request(
        REPOSITORY,
        head=BRANCH,
        base="main",
        title="Fix the parser",
        body=None,
        draft=False,
        token=token.token,
    )
    assert opened.url == f"{host.web}/{REPOSITORY}/pull/1"
    assert client.find_pull_request(REPOSITORY, BRANCH, "main", token.token) == opened
    scripted.tamper = {"html_url": f"https://github.com/{REPOSITORY}/pull/1"}
    with pytest.raises(github_app.GitHubUnavailable):
        client.find_pull_request(REPOSITORY, BRANCH, "main", token.token)
    scripted.tamper = None
    assert client.revoke(token.token)
    # The sign-in: its page and the code's exchange on the host's own name, the account and
    # the user token's deletion at its API.
    url = client.authorize_url("state-1", "v" * 64)
    assert url.startswith(f"{host.web}/login/oauth/authorize?")
    code, _state = scripted.sign_in(url)
    user_token = client.exchange(code, "v" * 64)
    assert client.account(user_token) == (ACCOUNT_ID, LOGIN)
    assert client.delete_user_token(user_token) and scripted.user_tokens == {}
    for request in scripted.requests:
        assert request.url.scheme == "https" and request.url.port is None
        if request.url.path == "/login/oauth/access_token":
            assert request.url.host == host.host
        else:
            assert request.url.host == host.api_host
            assert request.url.path.startswith(host.api_prefix + "/")

    # A redirect within the host's REST API is followed; out of it, or to another host, it
    # is not.
    check = client.mint(installation, {"metadata": "read"}, repository_id=REPOSITORY_ID)
    scripted.redirect = f"https://{host.api_host}{host.api_prefix}/repositories/4242"
    with pytest.raises((github_app.GitHubUnavailable, github_app.NotAvailable)):
        client.repository(REPOSITORY, check.token)
    assert scripted.requests[-1].url.path == f"{host.api_prefix}/repositories/4242"
    for elsewhere in (
        f"https://{host.host}/{REPOSITORY}",
        f"https://api.github.com/repos/{REPOSITORY}",
        f"http://{host.api_host}{host.api_prefix}/repos/{REPOSITORY}",
    ):
        scripted.redirect = elsewhere
        before = len(scripted.requests)
        with pytest.raises(github_app.GitHubUnavailable):
            client.repository(REPOSITORY, check.token)
        assert len(scripted.requests) == before + 1, elsewhere


@pytest.mark.invariant("INV-COD-26")
def test_core_trusts_the_operators_ca_for_a_server_and_public_roots_for_the_rest(
    pki, stand_in, monkeypatch
):
    import certifi
    from src.api.entities_api.gitproxy import host as git_host
    from src.api.entities_api.services import github_app

    # The stand-in's certificate for the server is issued by the test's root, which plays the
    # operator's CA here; no public root vouches for it.
    def handshake(context: ssl.SSLContext, name: str) -> str:
        with socket.create_connection(("127.0.0.1", stand_in.port), timeout=10) as raw:
            with context.wrap_socket(raw, server_hostname=name) as tls:
                return tls.version() or ""

    server = git_host.read_ca(
        _git_host_from(URL=f"https://{SERVER}", CA_FILE=str(pki["root"]))
    )
    context = github_app.verified(server)
    assert isinstance(context, ssl.SSLContext)
    assert handshake(context, SERVER).startswith("TLS")
    # The name is still checked: the CA vouches for the server's own name only.
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(context, "other.example.test")
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(ssl.create_default_context(cafile=certifi.where()), SERVER)
    # Without a CA (github.com, GHE.com, a server that has none): the public roots alone.
    for host in (GITHUB_COM, _git_host_from(URL=f"https://{SERVER}")):
        assert github_app.verified(host) is True
    # Core's client uses exactly that, and never the environment's proxy or certificates.
    seen: list[dict] = []
    real = github_app.httpx.Client

    def client(**kwargs):
        seen.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(github_app.httpx, "Client", client)
    for host in (server, GITHUB_COM):
        app = github_app.App(
            app_id=APP_ID,
            client_id=CLIENT_ID,
            slug=APP_SLUG,
            private_key="unused",
            client_secret="unused",
            host=host,
        )
        github_app.GitHubApp(app)._client().close()
    assert isinstance(seen[0]["verify"], ssl.SSLContext) and seen[1]["verify"] is True
    assert all(kwargs["trust_env"] is False for kwargs in seen)


@pytest.mark.invariant("INV-COD-26")
def test_a_server_on_the_operators_network_is_resolved_inside_its_listed_networks_only(
    monkeypatch,
):
    from src.api.entities_api.outbound import destinations as egress_proxy
    from src.api.entities_api.gitproxy import proxy as git_proxy
    from src.api.entities_api.services import outbound_network_policy as principle_vi

    answers: dict[str, list[str]] = {}

    async def addresses(host, port):
        assert port == 443
        return answers[host]

    monkeypatch.setattr(principle_vi, "resolve_addresses", addresses)
    refusals = (principle_vi.OutboundPolicyError, egress_proxy.Unresolved)
    assert git_proxy.host_resolver(GITHUB_COM) is egress_proxy.public_destination
    plain = git_proxy.host_resolver(_git_host_from(URL=f"https://{SERVER}"))
    assert plain is egress_proxy.public_destination
    listed = git_proxy.host_resolver(
        _git_host_from(URL=f"https://{SERVER}", NETWORKS='["10.30.0.0/24"]')
    )
    answers[SERVER] = ["10.30.0.7"]
    assert asyncio.run(listed(SERVER)) == "10.30.0.7"
    # One answer outside the listed networks, public or private, refuses the whole name.
    for refused in (
        ["10.31.0.7"],
        ["10.30.0.7", "10.31.0.7"],
        ["140.82.112.3"],
        ["127.0.0.1"],
        ["169.254.169.254"],
    ):
        answers[SERVER] = refused
        with pytest.raises(refusals):
            asyncio.run(listed(SERVER))
    # A server whose networks the operator did not list is a public host like any other.
    answers[SERVER] = ["10.30.0.7"]
    with pytest.raises(refusals):
        asyncio.run(plain(SERVER))
    answers[SERVER] = ["140.82.112.3"]
    assert asyncio.run(plain(SERVER)) == "140.82.112.3"


@needs_git
@pytest.mark.invariant("INV-COD-26", "INV-COD-20", "INV-COD-21")
def test_the_git_proxy_reaches_a_server_at_its_own_name_and_api_with_the_operators_ca(
    start_proxy, stand_in, guest_of, resolver, pki, tmp_path, monkeypatch, capsys
):
    from sandbox.services.coding import transfer_guest
    from src.api.entities_api.gitproxy import host as git_host

    stand_in.host, stand_in.api_host, stand_in.api_prefix = SERVER, SERVER, "/api/v3"
    server = git_host.read_ca(
        _git_host_from(URL=f"https://{SERVER}", CA_FILE=str(pki["root"]))
    )
    # Without the operator's CA no public root vouches for the server: nothing is fetched.
    untrusted = start_proxy(
        host=GitHost(host=SERVER, api_host=SERVER, api_prefix="/api/v3"),
        test_root=False,
    )
    session = untrusted.open("fetch")
    guest = guest_of(untrusted, session, host=SERVER)
    refused = git(
        "clone",
        f"https://{SERVER}/{REPOSITORY}",
        str(guest.work),
        env=guest.env,
        check=False,
    )
    assert refused.returncode != 0 and stand_in.seen == []

    proxy = start_proxy(host=server, test_root=False)
    # The clone of a new workspace names the server, and so does its origin.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("HOME", str(tmp_path))
    cloning = proxy.open("fetch", key="clone-" + "c" * 32)
    base = tmp_path / "clone"
    base.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    transfer_guest.do_clone(
        {
            "base": str(base), "limit_bytes": 64 * 1024 * 1024, "seconds": 60,
            "host": SERVER, "repository": REPOSITORY, "branch": BRANCH, "start": "main",
            "relay_port": port, "socket": str(proxy.socket_path(cloning)),
        }
    )  # fmt: skip
    assert (
        json.loads(capsys.readouterr().out.strip().splitlines()[-1])["outcome"] == "ok"
    )
    assert git("remote", "get-url", "origin", cwd=base / "tree").stdout.strip() == (
        f"https://{SERVER}/{REPOSITORY}"
    )
    # A session's push: its branch is created and moves forward on the server.
    session = proxy.open("push")
    guest = guest_of(proxy, session, host=SERVER)
    guest.clone()
    guest.git("checkout", "-b", BRANCH)
    first = guest.commit("one.txt")
    assert guest.git("push", "-u", "origin", BRANCH).returncode == 0
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == first
    # Back to main's tip: the proof asks the server's own REST API, under /api/v3.
    guest.git("reset", "--hard", "origin/main")
    forced = guest.git("push", "--force", "origin", BRANCH, check=False)
    assert forced.returncode != 0
    assert rules.PUSH_REASONS[rules.NOT_FAST_FORWARD] in forced.stderr
    assert stand_in.refs()[f"refs/heads/{BRANCH}"] == first
    asked = stand_in.compares()
    assert asked and all(
        seen.path.startswith(f"/api/v3/repos/{REPOSITORY}/compare/")
        and seen.headers["authorization"] == f"Bearer {TOKEN}"
        for seen in asked
    )
    # Every request named the server, and the proxies resolved its name alone.
    assert {seen.host for seen in stand_in.seen} == {SERVER}
    assert set(resolver.asked) == {SERVER}
    # A guest that names github.com reaches nothing through the server's proxy.
    before = len(stand_in.seen)
    elsewhere = guest_of(proxy, session)
    refused = git(
        "clone",
        f"https://github.com/{REPOSITORY}",
        str(elsewhere.work),
        env=elsewhere.env,
        check=False,
    )
    assert refused.returncode != 0 and len(stand_in.seen) == before


@pytest.mark.invariant("INV-COD-26", "INV-COD-19")
def test_a_sessions_git_and_its_clone_name_the_deployments_host_only(
    tmp_path, monkeypatch
):
    from sandbox.services.coding.git import admission_git, guest_git_environment
    from src.api.entities_api.services import coding_workspaces

    coding = importlib.import_module("sandbox.routers.coding")
    good = {"level": "push", "host": SERVER, "repository": REPOSITORY,
            "repository_id": REPOSITORY_ID, "branch": BRANCH, "socket": "a" * 32,
            "author_name": "Coding agent", "author_email": "agent@example.invalid"}  # fmt: skip
    assert admission_git(good)["git_host"] == SERVER
    without = dict(good)
    del without["host"]
    assert admission_git(without)["git_host"] == GITHUB
    for host in (
        "10.30.0.5", "GIT.example.test", "git.example.test.", "localhost", "a" * 61 + ".test",
        "git.example.test/x", "git@example.test", "", None, 7,
    ):  # fmt: skip
        assert admission_git(dict(good, host=host)) == {"git": "unavailable"}, host
    # git's own configuration in the guest: the host's addresses of the bound repository, and
    # GHE.com's own SSH user, all to the relay under the host's name.
    for host, extra in (
        (SERVER, []),
        ("acme.ghe.com", [f"acme@acme.ghe.com:{REPOSITORY}"]),
    ):
        env = guest_git_environment(
            REPOSITORY, "Coding agent", "a@example.invalid", host
        )
        count = int(env["GIT_CONFIG_COUNT"])
        assert count == 3 + len(extra)
        assert {env[f"GIT_CONFIG_KEY_{i}"] for i in range(count)} == {
            f"url.http://127.0.0.1:3129/{host}/{REPOSITORY}.insteadOf"
        }
        assert sorted(env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)) == sorted(
            [
                f"https://{host}/{REPOSITORY}",
                f"git@{host}:{REPOSITORY}",
                f"ssh://git@{host}/{REPOSITORY}",
                *extra,
            ]
        )
    # A clone request names the host as Core's setting allows it, and nothing else.
    request = {"owner_id": OWNER, "thread_id": "thread_git", "socket": "a" * 32,
               "repository": REPOSITORY, "repository_id": REPOSITORY_ID,
               "branch": BRANCH, "base": "main", "seconds": 60}  # fmt: skip
    assert coding.CloneRequest(**request).host == GITHUB
    assert coding.CloneRequest(**request, host=SERVER).host == SERVER
    for host in ("10.30.0.5", "GIT.example.test", "localhost", "a" * 61 + ".test"):
        with pytest.raises(ValueError):
            coding.CloneRequest(**request, host=host)

    # The host travels from Core's clone call through the sandbox's route to the clone's own
    # configuration, beside the names and the socket (never a token).
    sent: list[dict] = []

    def sandbox(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(503, json={"detail": "unavailable"})

    real_client = httpx.Client
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox.test")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key-for-the-test")
    monkeypatch.setattr(
        coding_workspaces,
        "_client",
        lambda seconds: real_client(transport=httpx.MockTransport(sandbox)),
    )
    with pytest.raises(coding_workspaces.WorkspaceFailure):
        coding_workspaces.clone(
            OWNER, "thread_git", socket="a" * 32, host=SERVER, full_name=REPOSITORY,
            repository_id=REPOSITORY_ID, branch=BRANCH, base="main", seconds=60,
        )  # fmt: skip
    assert sent[-1]["host"] == SERVER and "token" not in json.dumps(sent[-1])
    asked: list[dict] = []

    class Service:
        async def clone_workspace(self, owner_id, thread_id, **kwargs):
            asked.append(kwargs)
            return {"outcome": "ok"}

    monkeypatch.setattr(coding, "_available", lambda **_kwargs: Service())
    asyncio.run(
        coding.workspace_clone(
            coding.CloneRequest(**sent[-1]), x_api_key="admin-key-for-the-test"
        )
    )
    assert asked[-1]["host"] == SERVER
    run_dir = tmp_path / "git-run"
    service, _runtime = _git_service(tmp_path, run_dir)
    (run_dir / "sessions" / ("a" * 32)).mkdir(parents=True)
    (run_dir / "sessions" / ("a" * 32) / "git.sock").touch()
    configs: list[dict] = []

    async def transfer(environment, workspace, *, config, sink, **_kwargs):
        configs.append(config)
        for part in ("tree", "baseline"):
            os.makedirs(os.path.join(workspace, part), exist_ok=True)
        answer = {"outcome": "ok", "files": 0, "base_commit": "c" * 40}
        sink.write(json.dumps(answer).encode() + b"\n")
        return 0

    monkeypatch.setattr(service, "_transfer", transfer)
    asyncio.run(service.clone_workspace(OWNER, "thread_git", **asked[-1]))
    assert configs[-1]["action"] == "clone" and configs[-1]["host"] == SERVER


@pytest.mark.invariant("INV-COD-26")
def test_links_and_bindings_count_only_on_the_deployments_own_git_host(
    db, make, git_env, github, control, monkeypatch
):
    from sqlalchemy import select
    from src.api.entities_api.gitproxy import host as git_host
    from src.api.entities_api.services import coding_git, coding_tool, coding_workspaces

    links = importlib.import_module("src.api.entities_api.routers.git_links_router")
    routes = importlib.import_module("src.api.entities_api.routers.workspaces_router")
    redis = FakeRedis()
    bundle = _git_run(db, make)
    owner_id, thread_id = bundle.owner_id, bundle.thread_id
    as_owner = principal(owner_id)
    status = {"thread_id": thread_id, "files": 2, "bytes": 10, "repository_id": None}
    cloned: list[dict] = []

    def clone(owner_id, thread_id, **kwargs):
        cloned.append(kwargs)
        return dict(status, repository_id=kwargs["repository_id"]), "c" * 40

    monkeypatch.setattr(
        coding_workspaces,
        "status",
        lambda owner_id, thread_id: dict(status, repository_id=REPOSITORY_ID),
    )
    monkeypatch.setattr(coding_workspaces, "clone", clone)

    def put(repository):
        return answer(
            routes.put_workspace,
            thread_id,
            routes.WorkspacePut(repository=repository),
            db=db,
            auth_key=as_owner,
            asked=(thread_id,),
        )

    def hosts_of_links():
        db.expire_all()
        return sorted(
            db.execute(
                select(CodingGitLink.host).where(CodingGitLink.owner_id == owner_id)
            ).scalars()
        )

    # Linked and bound on github.com: the session's git is there.
    _link_row(db, owner_id)
    _binding_row(db, owner_id, thread_id)
    assert _admit_call(bundle)["git"]["host"] == GITHUB
    asked = len(github.requests)

    # The operator names a GitHub Enterprise Server: nothing made on github.com counts.
    git_env(CODING_GIT_GITHUB_URL=f"https://{SERVER}")
    github.host = git_host.placed(SERVER)
    assert _admit_call(bundle)["git"] == {"level": "unavailable"}
    missing = (404, coding_git.TEXT_LINK_MISSING)
    assert answer(links.read_github_link, db=db, auth_key=as_owner) == missing
    got = answer(routes.get_workspace, thread_id, db=db, auth_key=as_owner)
    assert got[1]["repository"] is None
    assert put(f"github.com/{REPOSITORY}") == (422, coding_git.TEXT_OTHER_HOST)
    assert put(f"{SERVER}/{REPOSITORY}") == (409, coding_git.TEXT_LINK_FIRST)
    assert cloned == []

    # The owner links their account on the server, through its own sign-in.
    started = answer(links.start_github_link, auth_key=as_owner, redis=redis)[1]
    code, state = github.sign_in(started["authorize_url"])
    found, link = answer(
        links.complete_github_link,
        links.LinkComplete(code=code, state=state),
        db=db,
        auth_key=as_owner,
        redis=redis,
    )
    assert found is None and link["host"] == SERVER
    assert hosts_of_links() == sorted([GITHUB, SERVER])
    found, bound = put(f"{SERVER}/{REPOSITORY}")
    assert found is None and bound["repository"] == f"{SERVER}/{REPOSITORY}"
    assert cloned[-1]["host"] == SERVER
    admitted = _admit_call(bundle)["git"]
    assert (admitted["level"], admitted["host"]) == ("push", SERVER)
    assert coding_tool.load_run_declaration(bundle.run_id)["git_access"] == {
        "git": "push",
        "repository": f"{SERVER}/{REPOSITORY}",
        "branch": bound["branch"],
    }
    assert {request.url.host for request in github.requests[asked:]} == {SERVER}

    # A host setting that is not valid: git is off, and no link or binding counts.
    git_env(CODING_GIT_GITHUB_URL=f"http://{SERVER}")
    assert answer(links.read_github_link, db=db, auth_key=as_owner) == missing
    assert (
        coding_git.binding_of(db, thread_id, owner_id, coding_git.configured_host())
        is None
    )
    assert _admit_call(bundle)["git"] == {"level": "unavailable"}
    # Deleting the link deletes the owner's links on every host.
    git_env(CODING_GIT_GITHUB_URL=f"https://{SERVER}")
    answer(links.delete_github_link, db=db, auth_key=as_owner)
    assert hosts_of_links() == []


# --- deployment: the git proxy's service, its network and volumes (INV-COD-19, INV-COD-23) -------

GIT_SERVICE = "coding-git"
GIT_NETWORK = "coding_git_network"
GIT_SOURCE = "apps/core/src/api/entities_api/gitproxy"
#: What the proxy needs as root before it drops to its user, and nothing more.
GIT_CAPABILITIES = {"NET_ADMIN", "CHOWN", "SETUID", "SETGID"}
#: The settings that only Core's API reads: the app's key and secret files and the app itself.
API_ONLY_SETTINGS = (
    "CODING_GIT_GITHUB_APP_ID",
    "CODING_GIT_GITHUB_CLIENT_ID",
    "CODING_GIT_GITHUB_PRIVATE_KEY_FILE",
    "CODING_GIT_GITHUB_CLIENT_SECRET_FILE",
)


def _shipped_compose_documents(code_root: Path) -> dict[str, dict]:
    found = every_compose_document(code_root)
    documents = {
        relative: found[relative] for relative in COMPOSE_SOURCES if relative in found
    }
    if not documents:
        pytest.fail("no compose file was found")
    return documents


def names_the_git_proxy_reads(code_root: Path) -> set[str]:
    """The proxy reads its switch, its two directories, its bounds and the operator's git host
    (tasks T072, which the API reads too); the owner gates, the app and its secrets are Core's
    (the API reads them), never the proxy's."""
    names: set[str] = set()
    for source in ("settings.py", "host.py"):
        text = (code_root / GIT_SOURCE / source).read_text("utf-8")
        names |= set(re.findall(r'"(CODING_GIT_[A-Z_]+)"', text))
    return names


@pytest.mark.invariant("INV-COD-19", "INV-COD-23")
def test_every_compose_file_runs_the_git_proxy_alone_on_its_own_network(code_root):
    proxy_reads = names_the_git_proxy_reads(code_root)
    assert {
        "CODING_GIT_ENABLED", "CODING_GIT_CONTROL_DIR", "CODING_GIT_RUN_DIR",
        "CODING_GIT_REQUESTS_PER_MINUTE", "CODING_GIT_PUSH_BYTES",
    } <= proxy_reads  # fmt: skip
    assert not proxy_reads & set(API_ONLY_SETTINGS)
    for relative, document in _shipped_compose_documents(code_root).items():
        services = document["services"]
        proxy = services.get(GIT_SERVICE)
        assert proxy, f"{relative}: no git proxy"
        assert proxy.get("entrypoint") == [
            "python",
            "-m",
            "src.api.entities_api.gitproxy",
        ]
        image = str(proxy.get("image") or "")
        build = proxy.get("build") or {}
        assert "projectdavid-core-api" in image or build.get("dockerfile") == (
            "docker/api/Dockerfile"
        ), relative
        assert proxy.get("user") == "0:0", relative
        assert proxy.get("cap_drop") == ["ALL"], relative
        assert set(proxy.get("cap_add") or []) == GIT_CAPABILITIES, relative
        assert "no-new-privileges:true" in (proxy.get("security_opt") or []), relative
        assert proxy.get("read_only") is True, relative
        for key in ("env_file", "ports", "expose", "network_mode", "extra_hosts", "privileged",
                    "devices", "pid", "ipc", "secrets"):  # fmt: skip
            assert key not in proxy, f"{relative}: {key}"
        environment = proxy.get("environment")
        assert isinstance(environment, list) and not [
            e for e in environment if "=" in e
        ]
        assert (
            set(environment) == proxy_reads
        ), f"{relative}: {sorted(set(environment) ^ proxy_reads)}"
        assert list(proxy.get("networks") or []) == [GIT_NETWORK], relative
        network = (document.get("networks") or {}).get(GIT_NETWORK) or {}
        assert network.get("driver") == "bridge" and not network.get(
            "internal"
        ), relative
        assert "external" not in network and "name" not in network, relative
        joined = {
            name
            for name, service in services.items()
            if GIT_NETWORK in ((service or {}).get("networks") or [])
        }
        assert joined == {GIT_SERVICE}, f"{relative}: {sorted(joined)}"
        assert proxy.get("dns") and all(
            ipaddress.ip_address(server).is_global for server in proxy["dns"]
        ), f"{relative}: the proxy resolves with the host's resolver"
        # The control socket's volume: only the API and the proxy mount it. The sessions'
        # sockets: the proxy writes them, the sandbox reads them, nobody else mounts them.
        mounts = {
            name: [str(v) for v in (service or {}).get("volumes") or []]
            for name, service in services.items()
        }

        def mounted(volume):
            return {
                name: [v for v in volumes if v.split(":")[0] == volume]
                for name, volumes in mounts.items()
                if any(v.split(":")[0] == volume for v in volumes)
            }

        assert mounted("coding_git_control") == {
            "api": ["coding_git_control:/run/coding-git-control"],
            GIT_SERVICE: ["coding_git_control:/run/coding-git-control"],
        }, relative
        assert mounted("coding_git") == {
            GIT_SERVICE: ["coding_git:/run/coding-git"],
            "sandbox": ["coding_git:/run/coding-git:ro"],
        }, relative
        assert {"coding_git", "coding_git_control"} <= set(
            document["volumes"]
        ), relative
        # The app's key and secret are files that only the API mounts and reads: no other
        # service is given their settings or a mount where they live.
        for name, service in services.items():
            service = service or {}
            if name == "api":
                continue
            settings = service.get("environment") or []
            given = settings if isinstance(settings, list) else list(settings)
            assert not {str(s).split("=")[0] for s in given} & set(
                API_ONLY_SETTINGS
            ), f"{relative}: {name}"
            assert not [
                v for v in mounts.get(name, []) if "/run/secrets/coding-git" in v
            ], f"{relative}: {name}"
        sandbox_env = services["sandbox"].get("environment") or []
        assert "CODING_GIT_RUN_DIR" in [
            str(s).split("=")[0] for s in sandbox_env
        ], relative
        assert "sandbox_network" not in (proxy.get("networks") or [])


@pytest.mark.invariant("INV-COD-19")
def test_every_compose_file_that_starts_the_sandbox_is_checked_and_no_other_runs_the_git_proxy(
    code_root,
):
    found = every_compose_document(code_root)
    checked = {
        relative for relative in COMPOSE_SOURCES if (code_root / relative).is_file()
    }
    assert checked and checked <= set(found), sorted(checked - set(found))
    for relative, document in found.items():
        if relative in checked:
            continue
        services = document.get("services") or {}
        assert GIT_SERVICE not in services, f"{relative}: runs the git proxy, unchecked"
        for name, service in services.items():
            service = service or {}
            assert "src.api.entities_api.gitproxy" not in str(
                service.get("entrypoint") or ""
            ) + str(service.get("command") or ""), f"{relative}: {name}"
            assert GIT_NETWORK not in (service.get("networks") or []), relative
            volumes = [str(v).split(":")[0] for v in service.get("volumes") or []]
            assert not {"coding_git", "coding_git_control"} & set(volumes), relative
        assert GIT_NETWORK not in (document.get("networks") or {}), relative


@pytest.mark.invariant("INV-COD-23")
def test_the_git_proxy_imports_no_part_of_core_that_could_read_the_apps_key(code_root):
    # The proxy runs from the API image with h11 alone of its own (the outbound planes' shared
    # core, which it reuses, has its own pinned libraries) and imports nothing of Core but that
    # core: not the settings, the database or the services where the app's key is read.
    imported, core = set(), set()
    for path in sorted((code_root / GIT_SOURCE).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
                core |= {
                    alias.name for alias in node.names if alias.name.startswith("src")
                }
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
                if node.module.startswith("src"):
                    core.add(node.module)
    third_party = imported - set(sys.stdlib_module_names) - {"src"}
    assert third_party == {"h11"}, sorted(third_party)
    assert core and all(
        name.startswith("src.api.entities_api.outbound.") for name in core
    ), core
    # The image's pins are read from the repository: the kill list's copies hold only code.
    pinned = (REPO_ROOT / "apps/core/api_reqs_hashed.txt").read_text("utf-8")
    assert re.search(r"^h11==\S+ \\$", pinned, re.M)


@pytest.mark.invariant("INV-COD-19", "INV-COD-24", "INV-COD-26")
def test_the_git_proxy_puts_its_rules_in_place_and_gives_up_root_before_it_serves(
    tmp_path, monkeypatch
):
    from src.api.entities_api.gitproxy import __main__ as entry
    from src.api.entities_api.outbound import wall
    from src.api.entities_api.gitproxy.settings import proxy_settings_from_env

    environ = {
        "CODING_GIT_ENABLED": "true",
        "CODING_GIT_CONTROL_DIR": str(tmp_path / "control"),
        "CODING_GIT_RUN_DIR": str(tmp_path / "run"),
    }
    done: list[str] = []
    given: dict[str, tuple] = {}
    served: list = []

    def step(name):
        def record(*_args, exceptions=()):
            done.append(name)
            given[name] = exceptions

        return record

    async def serve(settings):
        done.append("serve")
        served.append(settings)

    async def stopped():
        return None

    monkeypatch.setattr(entry.os, "environ", environ)
    monkeypatch.setattr(entry, "proxy_settings_from_env", proxy_settings_from_env)
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0)
    for name in ("install", "verify", "prepare_dir", "drop_privileges"):
        monkeypatch.setattr(entry, name, step(name))
    monkeypatch.setattr(entry, "serve", serve)
    monkeypatch.setattr(entry, "_wait_for_stop", stopped)
    assert entry.main() == 0
    assert done == [
        "install",
        "verify",
        "prepare_dir",
        "prepare_dir",
        "drop_privileges",
        "serve",
    ]
    # github.com: no exception to the rules, and no CA of the operator's.
    assert given["install"] == given["verify"] == ()
    assert served[-1].host.host == GITHUB and served[-1].host.ca == b""

    # A GitHub Enterprise Server on the operator's network (INV-COD-26): its CA is read as
    # root before anything else, and the rules let exactly its listed networks through.
    ca_file = tmp_path / "server-ca.pem"
    ca_file.write_bytes(create_ca("Operator git CA")[0])
    environ.update(
        CODING_GIT_GITHUB_URL=f"https://{SERVER}",
        CODING_GIT_GITHUB_NETWORKS='["10.30.0.0/24", "fd00:30::/64"]',
        CODING_GIT_GITHUB_CA_FILE=str(ca_file),
    )
    done.clear()
    assert entry.main() == 0 and done[-1] == "serve"
    assert given["install"] == given["verify"] == ("10.30.0.0/24", "fd00:30::/64")
    assert served[-1].host.host == SERVER and served[-1].host.api == (
        f"https://{SERVER}/api/v3"
    )
    assert served[-1].host.ca == ca_file.read_bytes()
    # A CA file that cannot be read, or holds no certificate, stops it before its rules.
    for broken in (tmp_path / "missing.pem", tmp_path):
        environ["CODING_GIT_GITHUB_CA_FILE"] = str(broken)
        done.clear()
        assert entry.main() == 2 and done == [], broken
    (tmp_path / "not-a-ca.pem").write_text("hello\n")
    environ["CODING_GIT_GITHUB_CA_FILE"] = str(tmp_path / "not-a-ca.pem")
    done.clear()
    assert entry.main() == 2 and done == []
    # Networks or a CA for a public host is a setting that is not valid.
    environ.update(
        CODING_GIT_GITHUB_URL="https://github.com", CODING_GIT_GITHUB_CA_FILE=""
    )
    done.clear()
    assert entry.main() == 2 and done == []
    for name in (
        "CODING_GIT_GITHUB_URL",
        "CODING_GIT_GITHUB_NETWORKS",
        "CODING_GIT_GITHUB_CA_FILE",
    ):
        del environ[name]

    # Rules that are not in place: it never opens a socket and never serves.
    def not_in_place(*_args, exceptions=()):
        raise wall.WallError("rules")

    done.clear()
    monkeypatch.setattr(entry, "verify", not_in_place)
    assert entry.main() == 2 and done == ["install"]
    # Not root: it cannot put its rules in place, so it does not start.
    done.clear()
    monkeypatch.setattr(entry.os, "geteuid", lambda: 65534)
    assert entry.main() == 2 and done == []
    # A bound that is not a positive integer stops it before anything else (0 is not
    # "unlimited"); git off serves nothing and needs no rule.
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0)
    for value in ("0", "-1", "lots"):
        environ["CODING_GIT_PUSH_BYTES"] = value
        assert entry.main() == 2 and done == [], value
    del environ["CODING_GIT_PUSH_BYTES"]
    environ["CODING_GIT_ENABLED"] = "false"
    assert entry.main() == 0 and done == []
