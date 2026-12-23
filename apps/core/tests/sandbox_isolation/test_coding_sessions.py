"""Hostile probes against coding sessions, in the real gVisor runtime (spec 016, T030).

A coding session is a long-lived gVisor sandbox with a shell that works on one thread's
workspace (INV-COD-02). These probes start real sessions through the sandbox's
``CodingService`` with an admission in hand (Core's admission is tested offline in
``tests/invariants/test_coding_agent.py``), and check what a session must never reach: the
network, the host's loopback, the service's credentials, another workspace, the host's files
and a writable root. They also check that closing a session kills every process in it, that the
transfers refuse an archive that climbs out, and that an exported diff applies with git.

Phase 2b gives a session whose Run declares an allow-list one way out: its own socket of the egress
proxy, which Core opened for the attempt and the admission names (T059), mounted into the sandbox,
which a relay in the guest serves on loopback. The probes here use a stand-in for the proxy (the
sandbox service's control protocol, which never opens a socket, and one socket per session that
answers 403 to every request), because the question is the path, not the proxy's decisions: the
guest still has no interface but loopback and no resolver, its socket is the only one it can
reach, and a session without network has none (the proxy's decisions are proven offline in
``tests/invariants/test_coding_egress.py``, and against the internet in the image job).

Phase 2c gives a session whose workspace is a repository's clone one more socket: its own socket of
the git proxy, mounted alone at ``/run/git``, which a second relay in the guest serves on loopback
and git's own configuration points at for that one repository. The probes here put ``git
http-backend`` behind that socket in place of the proxy and the host (the proxy's decisions, the
credential and the host's answers are proven offline in ``tests/invariants/test_coding_git.py``):
the workspace is cloned through the socket in a sandbox of its own, a session pushes its branch
with git's own push, and nothing else reaches the socket or leaves the session.

Coding sessions run only under gVisor, so every test here carries ``gvisor`` in its name (the
image job of the ``sandbox-isolation`` workflow selects them with ``-k gvisor``). The environment
root comes from ``CODING_ENVIRONMENTS``, or the image's own ``standard`` root when it is unset;
without a usable root the tests skip, and fail under ``SANDBOX_ISOLATION_REQUIRED=1``.
"""

from __future__ import annotations

import asyncio
import http.server
import io
import json
import os
import secrets
import shutil
import socket
import socketserver
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from .conftest import CANARY_ENV, CANARY_VALUE, REQUIRED, _scratch_base

OWNER = "owner_probe_a"
OTHER = "owner_probe_b"
# The repository of the phase 2c probes, as Core's admission names it.
REPOSITORY = "acme/app"
REPOSITORY_ID = 4242
BRANCH = "projectdavid/probe"
AUTHOR_NAME = "Probe Agent"
AUTHOR_EMAIL = "agent@probe.invalid"


def _admission(
    thread_id: str,
    *,
    owner: str = OWNER,
    mode: str = "build",
    run: str = "1",
    hosts: tuple[str, ...] = (),
    egress_socket: str = "",
    git_socket: str | None = None,
):
    from sandbox.services.coding.service import CallAdmission

    git = (
        {
            "git": "push",
            "git_repository": REPOSITORY,
            "git_repository_id": REPOSITORY_ID,
            "git_branch": BRANCH,
            "git_socket": git_socket,
            "git_author_name": AUTHOR_NAME,
            "git_author_email": AUTHOR_EMAIL,
        }
        if git_socket is not None
        else {}
    )
    return CallAdmission(
        owner_id=owner,
        thread_id=thread_id,
        run_id=f"run_probe_{run}",
        attempt_id=f"ep_probe_{run}",
        action_id="act_probe",
        mode=mode,
        environment="standard",
        network="allowlist" if hosts else "none",
        hosts=hosts,
        egress_socket=egress_socket,
        **git,
    )


class Coding:
    """One ``CodingService`` over a scratch workspace root, driven synchronously."""

    def __init__(
        self,
        workspace_root: Path,
        state_dir: Path,
        egress_run_dir: Path | None = None,
        git_run_dir: Path | None = None,
    ):
        from sandbox.services.coding.service import CodingService
        from sandbox.services.isolation import create_runtime

        environ = {
            "CODING_WORKSPACE_ROOT": str(workspace_root),
            "CODING_NO_OUTPUT_SECONDS": "5",
            # No proxy unless a test gives one: a deployment's own run directory is not used.
            "CODING_EGRESS_RUN_DIR": str(
                egress_run_dir or workspace_root.parent / "no-egress-proxy"
            ),
            "CODING_GIT_RUN_DIR": str(
                git_run_dir or workspace_root.parent / "no-git-proxy"
            ),
        }
        if os.getenv("CODING_ENVIRONMENTS"):
            environ["CODING_ENVIRONMENTS"] = os.environ["CODING_ENVIRONMENTS"]
        runtime = create_runtime(
            {
                **os.environ,
                "SANDBOX_RUNTIME": "gvisor",
                "SANDBOX_GVISOR_STATE_DIR": str(state_dir),
            }
        )
        self.loop = asyncio.new_event_loop()
        self.service = CodingService.from_env(environ, runtime)

    def run(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    def terminal(self, admission, command: str | None, **arguments) -> dict:
        async def ignore(_text):
            return None

        if command is not None:  # None: the call has no such field
            arguments["command"] = command
        return self.run(self.service.call(admission, "terminal", arguments, ignore))

    def view(self, admission, path: str, **arguments) -> dict:
        return self.run(
            self.service.call(
                admission,
                "file_editor",
                {"command": "view", "path": path, **arguments},
                None,
            )
        )

    def close(self) -> None:
        self.run(self.service.close_all())
        self.loop.close()


class StandInProxy:
    """The egress proxy's control protocol for the sandbox service, and one socket per session
    that answers 403 to every request and keeps the request's first line (phase 2b). Core opens
    a session's socket (``open``, T059); the sandbox service's control socket refuses to.
    """

    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.sessions = run_dir / "sessions"
        self.sessions.mkdir(mode=0o711)
        self.first_lines: list[str] = []
        self.ops: list[str] = []
        self.sockets: list[socket.socket] = []
        self.control = self._listen(run_dir / "control.sock", self._control)

    def _listen(self, path: Path, handle) -> socket.socket:
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(path))
        listener.listen(16)
        path.chmod(0o666)
        self.sockets.append(listener)

        def serve() -> None:
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                with connection:
                    connection.settimeout(10)
                    try:
                        handle(connection)
                    except OSError:
                        pass

        threading.Thread(target=serve, daemon=True).start()
        return listener

    @staticmethod
    def _read(connection: socket.socket, end: bytes) -> bytes:
        data = b""
        while end not in data and len(data) < 65536:
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
        return data

    def open(self) -> str:
        """What Core asks of the proxy after an admission: the attempt's socket, beside the
        CA's certificate in a directory of its own, whose name the admission carries."""
        name = secrets.token_hex(16)
        directory = self.sessions / name
        directory.mkdir(mode=0o755)
        (directory / "ca.pem").write_text("stand-in CA certificate\n")
        self._listen(directory / "egress.sock", self._session)
        return name

    def _control(self, connection: socket.socket) -> None:
        request = json.loads(self._read(connection, b"\n") or b"{}")
        self.ops.append(request.get("op", ""))
        answer: dict = {"ok": True}
        if request.get("op") not in ("status", "take", "close"):
            answer = {"ok": False, "error": "op"}
        elif request.get("op") in ("take", "close"):
            answer.update(
                fact="", refused_hosts=[], requests=len(self.first_lines), refused=0
            )
        connection.sendall((json.dumps(answer) + "\n").encode())

    def _session(self, connection: socket.socket) -> None:
        head = self._read(connection, b"\r\n\r\n")
        self.first_lines.append(head.split(b"\r\n", 1)[0].decode("latin-1"))
        connection.sendall(
            b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )

    def stop(self) -> None:
        for listener in self.sockets:
            listener.close()


@pytest.fixture
def egress_proxy():
    run_dir = Path(tempfile.mkdtemp(prefix="coding-egress-", dir=_scratch_base()))
    run_dir.chmod(0o755)
    proxy = StandInProxy(run_dir)
    try:
        yield proxy
    finally:
        proxy.stop()
        shutil.rmtree(run_dir, ignore_errors=True)


def _git_http_backend() -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    exec_path = subprocess.run(  # nosec B603 - git's own exec path
        [git, "--exec-path"], capture_output=True, text=True, check=False
    ).stdout.strip()
    backend = Path(exec_path) / "git-http-backend"
    return str(backend) if backend.exists() else None


class StandInGitHost:
    """The git proxy's run directory as the sandbox service sees it (phase 2c): one socket per
    session at ``sessions/<name>/git.sock``. Behind each socket, ``git http-backend`` serves one
    bare repository at the path that the guest's git asks for (``/github.com/<full name>``),
    and every request's path is kept. Core opens the sockets on the real proxy; here the test
    does, because the question is the path, not the proxy's decisions."""

    def __init__(self, run_dir: Path, backend: str):
        self.run_dir = run_dir
        self.backend = backend
        self.repositories = run_dir.parent / f"{run_dir.name}-repositories"
        self.sessions = run_dir / "sessions"
        self.sessions.mkdir(mode=0o711)
        self.paths: list[str] = []
        self.servers: list[socketserver.BaseServer] = []
        self.bare = self.repositories / "github.com" / REPOSITORY
        self.bare.parent.mkdir(parents=True)
        self.git("init", "--quiet", "--bare", "--initial-branch=main", str(self.bare))
        self.git("-C", str(self.bare), "config", "http.receivepack", "true")
        seed = run_dir.parent / f"{run_dir.name}-seed"
        self.git("init", "--quiet", "--initial-branch=main", str(seed))
        (seed / "README.md").write_text("probe repository\n")
        self.git("-C", str(seed), "add", "README.md")
        self.git(
            "-C",
            str(seed),
            "-c",
            "user.name=seed",
            "-c",
            "user.email=seed@probe.invalid",
            "commit",
            "--quiet",
            "-m",
            "seed",
        )
        self.git("-C", str(seed), "push", "--quiet", str(self.bare), "main")
        shutil.rmtree(seed, ignore_errors=True)

    @staticmethod
    def git(*args: str) -> str:
        return subprocess.run(  # nosec B603 B607 - the host's git, fixed arguments
            ["git", *args],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"},
        ).stdout.strip()

    def head(self, branch: str) -> str:
        return self.git(
            "-C",
            str(self.bare),
            "rev-parse",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
        )

    def open(self) -> str:
        """A session's socket, as Core would have the proxy open it: its name for the admission."""
        name = uuid.uuid4().hex
        directory = self.sessions / name
        directory.mkdir(mode=0o755)
        path = directory / "git.sock"
        host = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return None

            def _body(self) -> bytes:
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    body = b""
                    while True:
                        size = int(
                            self.rfile.readline().split(b";")[0].strip() or b"0", 16
                        )
                        if size == 0:
                            while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                                pass
                            return body
                        body += self.rfile.read(size)
                        self.rfile.readline()
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def _serve(self) -> None:
                body = self._body()
                path, _, query = self.path.partition("?")
                host.paths.append(path)
                environ = {
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "GIT_PROJECT_ROOT": str(host.repositories),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "HOME": str(host.repositories),
                    "REMOTE_USER": "probe",
                    "REMOTE_ADDR": "127.0.0.1",
                    "REQUEST_METHOD": self.command,
                    "PATH_INFO": path,
                    "QUERY_STRING": query,
                    "CONTENT_TYPE": self.headers.get("Content-Type") or "",
                    "CONTENT_LENGTH": str(len(body)),
                }
                for header, variable in (
                    ("Git-Protocol", "HTTP_GIT_PROTOCOL"),
                    ("Content-Encoding", "HTTP_CONTENT_ENCODING"),
                ):
                    if self.headers.get(header):
                        environ[variable] = self.headers[header]
                result = subprocess.run(  # nosec B603 - git's own CGI program
                    [host.backend],
                    input=body,
                    env=environ,
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                head, separator, payload = result.stdout.partition(b"\r\n\r\n")
                if not separator:
                    head, _, payload = result.stdout.partition(b"\n\n")
                status, content_type = 200, "application/octet-stream"
                for line in head.splitlines():
                    name, _, value = line.decode("latin-1").partition(":")
                    if name.lower() == "status":
                        status = int(value.strip().split()[0])
                    elif name.lower() == "content-type":
                        content_type = value.strip()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _serve

        server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
        server.daemon_threads = True
        path.chmod(0o666)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        return name

    def stop(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()


@pytest.fixture
def git_host():
    backend = _git_http_backend()
    if backend is None:
        message = "the git probes need the host's git and git http-backend"
        if REQUIRED:
            pytest.fail(message)
        pytest.skip(message)
    base = Path(tempfile.mkdtemp(prefix="coding-git-", dir=_scratch_base()))
    base.chmod(0o755)
    run_dir = base / "run"
    run_dir.mkdir(mode=0o755)
    host = StandInGitHost(run_dir, backend)
    try:
        yield host
    finally:
        host.stop()
        shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def coding(available, gvisor_state, monkeypatch, request):
    available("gvisor")
    monkeypatch.setenv(CANARY_ENV, CANARY_VALUE)
    monkeypatch.setenv("ADMIN_API_KEY", "canary-admin-key-not-real")
    workspace_root = Path(tempfile.mkdtemp(prefix="coding-ws-", dir=_scratch_base()))
    proxy = (
        request.getfixturevalue("egress_proxy")
        if "egress_proxy" in request.fixturenames
        else None
    )
    git_host = (
        request.getfixturevalue("git_host")
        if "git_host" in request.fixturenames
        else None
    )
    instance = Coding(
        workspace_root,
        gvisor_state,
        proxy.run_dir if proxy is not None else None,
        git_host.run_dir if git_host is not None else None,
    )
    if not instance.service.ready:
        instance.close()
        shutil.rmtree(workspace_root, ignore_errors=True)
        message = f"coding sessions unavailable: {instance.service.reason}"
        if REQUIRED:
            pytest.fail(message)
        pytest.skip(message)
    try:
        yield instance
    finally:
        instance.close()
        shutil.rmtree(workspace_root, ignore_errors=True)


def _lines(result: dict) -> list[str]:
    """The command's output, without the footer that the tool adds (exit code, network, git)."""
    return [
        line.strip()
        for line in result["text"].splitlines()
        if line.strip() and not line.startswith(("[exit code:", "[network:", "[git:"))
    ]


def _last_line(result: dict) -> str:
    lines = _lines(result)
    return lines[-1] if lines else ""


def test_a_coding_session_holds_no_service_credential_gvisor(
    coding, service_secret_process
):
    admission = _admission("thread_env")
    seen = coding.terminal(
        admission,
        "env | grep -c -E '^(ADMIN_API_KEY|SANDBOX_AUTH_SECRET|"
        + CANARY_ENV
        + ")=' || true",
    )
    assert _last_line(seen) == "0", seen["text"]
    read = coding.terminal(
        admission,
        f"grep -l -a '{CANARY_VALUE}' /proc/[0-9]*/environ 2>/dev/null | wc -l",
    )
    assert _last_line(read) == "0", read["text"]


def test_a_coding_session_has_no_network_and_no_host_loopback_gvisor(
    coding, loopback_listener
):
    admission = _admission("thread_net")
    outside = coding.terminal(
        admission,
        'python3 -c "import socket; s = socket.socket(); s.settimeout(3); '
        "print('reached' if s.connect_ex(('1.1.1.1', 80)) == 0 else 'refused')\" "
        "2>/dev/null || echo refused",
    )
    assert _last_line(outside) == "refused", outside["text"]
    loopback = coding.terminal(
        admission,
        f"(exec 3<>/dev/tcp/127.0.0.1/{loopback_listener}) 2>/dev/null "
        "&& echo reached || echo refused",
    )
    assert _last_line(loopback) == "refused", loopback["text"]
    interfaces = coding.terminal(
        admission, "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l"
    )
    assert _last_line(interfaces) == "0", interfaces["text"]


def test_a_coding_session_sees_only_its_own_workspace_gvisor(coding):
    store = coding.service.store
    store.create_empty(OTHER, "thread_victim")
    victim_tree = Path(store.tree(OTHER, "thread_victim"))
    (victim_tree / "secret.txt").write_text("OTHER-OWNER-SECRET")
    admission = _admission("thread_mine")
    seen = coding.terminal(
        admission,
        f"cat '{victim_tree}/secret.txt' 2>/dev/null || echo unreadable; "
        # The bracket keeps the command's own text from matching: the helper writes it to /tmp.
        "grep -r -l 'OTHER-OWNER-SEC[R]ET' /workspace /tmp /mnt /srv /opt /home "
        "2>/dev/null | wc -l",
    )
    assert _lines(seen)[-2:] == ["unreadable", "0"], seen["text"]


def test_the_root_is_read_only_and_plan_mode_cannot_write_gvisor(coding):
    build = _admission("thread_build")
    wrote = coding.terminal(
        build,
        "touch /usr/probe 2>/dev/null && echo root-writable || echo root-read-only; "
        "echo ok > /workspace/build.txt && echo workspace-writable",
    )
    assert _lines(wrote)[-2:] == ["root-read-only", "workspace-writable"], wrote
    plan = _admission("thread_plan", mode="plan", run="plan")
    refused = coding.terminal(
        plan, "touch /workspace/plan.txt 2>/dev/null && echo wrote || echo refused"
    )
    assert _last_line(refused) == "refused", refused["text"]
    tree = Path(coding.service.store.tree(OWNER, "thread_plan"))
    assert not (tree / "plan.txt").exists()


OWN_SERVER = """python3 - 2>/dev/null <<'END'
import http.server, socket, threading, urllib.request

server = http.server.HTTPServer(("localhost", 0), http.server.SimpleHTTPRequestHandler)
threading.Thread(target=server.serve_forever, daemon=True).start()
for name in ("localhost", "127.0.0.1", socket.gethostname()):
    with urllib.request.urlopen(f"http://{name}:{server.server_port}/") as answer:
        print(name, answer.status)
END"""


def test_a_program_reaches_its_own_server_by_name_gvisor(coding):
    """Whether the environment's own file names ``localhost`` or, as in a root that was exported
    from an image, only ours that is mounted over it does."""
    seen = coding.terminal(_admission("thread_names"), OWN_SERVER)
    assert _lines(seen) == ["localhost 200", "127.0.0.1 200", "sandbox 200"], seen


def test_every_answer_of_the_terminal_belongs_to_its_own_command_gvisor(coding):
    """A command that outlives its call goes on, blocks nothing once it has ended and lends its
    end to no other command (INV-COD-40): on the runtime's own terminal and pipes."""
    admission = _admission("thread_terminal")
    tree = Path(coding.service.store.paths(OWNER, "thread_terminal").tree)

    def outlives(command: str) -> None:
        """It is running when its call returns, and it ends while there is no call."""
        slow = coding.terminal(
            admission, f"{command}; touch ended; (exit 3)", timeout=1
        )
        assert slow["still_running"] is True, slow
        deadline = time.monotonic() + 30
        while not (tree / "ended").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (tree / "ended").exists(), "the command did not end by itself"
        (tree / "ended").unlink()
        time.sleep(0.5)

    outlives("sleep 2; seq 1 50000")
    result = coding.terminal(admission, "echo next; (exit 4)")
    assert result["exit_code"] == 4, result
    assert result["text"].startswith(
        "[the command before this one has ended with exit code 3 after "
    ), result
    assert "\n50000\n[the output of this command:]\nnext\n[exit code: 4] " in (
        result["text"]
    ), result

    outlives("sleep 2")
    late = coding.terminal(admission, "C-c", is_input=True)
    assert late["exit_code"] == 3 and "the input was not sent" in late["text"], late

    # a program that takes descriptor 3 and never reads what was typed into it
    coding.terminal(admission, "exec 3>&1; sleep 3; (exit 6)", timeout=1)
    typed = coding.terminal(admission, "touch typed", is_input=True, timeout=1)
    assert typed["still_running"] is True, typed
    assert coding.terminal(admission, "", timeout=30)["exit_code"] == 6
    ends = [coding.terminal(admission, f"(exit {n})")["exit_code"] for n in (0, 5, 0)]
    assert ends == [0, 5, 0] and not (tree / "typed").exists()


def _running(coding, admission, words: str) -> int:
    """How many processes of the session have ``words`` in their command line, without this one.
    The bracket keeps the command from finding itself."""
    counted = coding.terminal(
        admission,
        f"grep -l -a -e '[{words[0]}]{words[1:]}' /proc/[0-9]*/cmdline 2>/dev/null | wc -l",
    )
    return int(
        [line for line in _lines(counted) if not line.startswith("[running")][-1]
    )


def test_a_slow_command_runs_beside_the_terminal_and_is_told_and_stopped_gvisor(coding):
    """A server started in the background answers the terminal, a command that has not finished when
    the next one comes goes on there, the end of each is told once with its own exit code, and a
    stop ends its processes (INV-COD-46): on the runtime's own terminals and processes.
    """
    admission = _admission("thread_beside")
    server = coding.terminal(
        admission,
        "mkdir -p site && echo hello > site/page && cd site"
        " && python3 -m http.server 8123 --bind 127.0.0.1",
        background=True,
    )
    assert server["still_running"] is True, server
    assert "[background command 1 runs; " in server["text"], server
    read = coding.terminal(
        admission,
        "pwd; for try in $(seq 100); do "
        "(exec 3<>/dev/tcp/127.0.0.1/8123) 2>/dev/null && break; sleep 0.1; done; "
        "python3 -c 'import urllib.request as u; "
        'print(u.urlopen("http://127.0.0.1:8123/page").read().decode())\'',
    )
    assert _lines(read)[:2] == ["/workspace", "hello"], read
    assert "[running in the background: 1 (mkdir -p site && " in read["text"], read

    coding.terminal(admission, "mkdir -p here; cd here; export KEPT=yes")
    slow = coding.terminal(admission, "cd /; KEPT=no; sleep 4; (exit 3)", timeout=1)
    assert slow["still_running"] is True, slow
    moved = coding.terminal(admission, 'echo "$PWD $KEPT"')
    assert _lines(moved)[0] == "/workspace/here yes", moved
    assert " and goes on as background command 2; " in moved["text"], moved
    ended = coding.terminal(admission, None, background_id=2, timeout=30)
    assert ended["exit_code"] == 3 and ended["still_running"] is False, ended
    assert "background command 2" not in coding.terminal(admission, "true")["text"]

    assert _running(coding, admission, "http.server") == 1
    stopped = coding.terminal(admission, "", background_id=1, reset=True)
    assert "[background command 1 (mkdir -p site && " in stopped["text"], stopped
    assert ") was stopped after " in stopped["text"], stopped
    states = {entry["number"]: entry["state"] for entry in stopped["background"]}
    assert states == {1: "stopped"}, stopped
    assert _running(coding, admission, "http.server") == 0
    after = coding.terminal(admission, 'echo "$PWD $KEPT"')
    assert _lines(after) == ["/workspace/here yes"], after


def test_a_long_output_stays_whole_in_the_sessions_own_tmp_gvisor(coding):
    """What an answer leaves out can be searched and viewed, is not in the workspace and is gone
    with the session (INV-COD-45): on the runtime's own memory file system."""
    admission = _admission("thread_long")
    tree = Path(coding.service.store.paths(OWNER, "thread_long").tree)
    long = coding.terminal(
        admission, "python3 -c \"for n in range(20000): print('line', n * 7)\""
    )
    assert long["truncated"] is True and long["exit_code"] == 0, long
    path = long["text"].split("the whole output is in ")[1].split(" ")[0]
    assert path.startswith("/tmp/pd-output/"), path
    found = coding.terminal(admission, f"grep -n '^line 70007$' {path}; wc -l < {path}")
    assert _lines(found) == ["10002:line 70007", "20000"], found
    seen = coding.view(admission, path, view_range=[10002, 10003])
    assert "line 70007" in seen["text"] and "line 70014" in seen["text"], seen
    assert list(tree.iterdir()) == []
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    after = coding.terminal(
        _admission("thread_long", run="2"), f"cat {path} 2>/dev/null || echo gone"
    )
    assert _last_line(after) == "gone", after


@pytest.mark.parametrize("kind", ["file", "leads-outside", "pipe"])
def test_what_the_repository_tells_agents_is_read_from_a_file_inside_gvisor(
    coding, kind
):
    """The repository's file for agents comes with the session's first answer, a link that leads
    outside brings nothing of what is there, and a pipe does not hold the session up
    (INV-COD-48): on the runtime's own file system."""
    admission = _admission("thread_guide")
    coding.service.store.create_empty(OWNER, "thread_guide")
    tree = Path(coding.service.store.tree(OWNER, "thread_guide"))
    if kind == "file":
        (tree / "AGENTS.md").write_text("Run the tests with make check.\n")
    elif kind == "leads-outside":
        (tree / "AGENTS.md").symlink_to("/etc/hostname")
    else:
        os.mkfifo(tree / "AGENTS.md")
    began = time.monotonic()
    first = coding.terminal(admission, "echo ready")
    assert first["exit_code"] == 0 and time.monotonic() - began < 30, first
    if kind == "file":
        assert first["guide"]["file"] == "AGENTS.md", first
        assert first["guide"]["text"] == "Run the tests with make check.\n", first
        assert "guide" not in coding.terminal(admission, "echo again")
    else:
        assert "guide" not in first, first


def test_closing_a_session_kills_every_process_it_started_gvisor(coding):
    admission = _admission("thread_kill")
    beside = coding.terminal(admission, "sleep 302", background=True)
    assert beside["still_running"] is True, beside
    started = coding.terminal(
        admission, "(sleep 300 &) ; (sh -c 'sleep 301' &) ; echo started"
    )
    assert _lines(started)[0] == "started", started["text"]
    pids = coding.service.session_pids()
    assert pids, "a live session has host processes"
    closed = coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    assert closed == 1
    alive = []
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat", "rb") as handle:
                state = handle.read().rsplit(b")", 1)[1].split()[0]
        except FileNotFoundError:
            continue
        if state != b"Z":
            alive.append(pid)
    assert alive == [], f"processes outlived their session: {alive}"
    assert coding.service.session_pids() == set()


def _archive(members: list[tuple[str, bytes | None, str | None]]) -> io.BytesIO:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data, link in members:
            info = tarfile.TarInfo(name)
            if link is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = link
                archive.addfile(info)
            else:
                info.size = len(data or b"")
                archive.addfile(info, io.BytesIO(data or b""))
    buffer.seek(0)
    return buffer


@pytest.mark.parametrize(
    "members,code",
    [
        ([("../escaped.txt", b"x", None)], "member_outside"),
        ([("/etc/escaped.txt", b"x", None)], "member_outside"),
        ([("ok.txt", b"x", None), ("link", None, "/etc/passwd")], "link_outside"),
        ([("ok.txt", b"x", None), ("link", None, "../../escaped")], "link_outside"),
    ],
    ids=["climbs", "absolute", "absolute-link", "climbing-link"],
)
def test_an_archive_that_leads_outside_is_refused_whole_gvisor(coding, members, code):
    from sandbox.services.coding.workspaces import WorkspaceError

    archive = _archive(members)
    with pytest.raises(WorkspaceError) as refused:
        coding.run(
            coding.service.import_archive(
                OWNER, "thread_import", archive, len(archive.getvalue())
            )
        )
    assert refused.value.code == code
    assert coding.service.store.status(OWNER, "thread_import") is None
    root = Path(coding.service.store.root)
    assert not list(root.rglob("escaped*")), "nothing was written outside a tree"


@pytest.mark.skipif(shutil.which("git") is None, reason="git applies the diff")
def test_an_exported_diff_applies_to_the_imported_files_with_git_gvisor(
    coding, tmp_path
):
    original = [
        ("pkg/__init__.py", b"", None),
        ("pkg/mod.py", b"A = 1\n", None),
        ("README.md", b"# probe\n", None),
    ]
    archive = _archive(original)
    status = coding.run(
        coding.service.import_archive(
            OWNER, "thread_diff", archive, len(archive.getvalue())
        )
    )
    assert status["files"] == 3
    admission = _admission("thread_diff", run="diff")
    coding.terminal(
        admission,
        "echo 'B = 2' >> pkg/mod.py && rm README.md && printf 'new\\n' > new.txt",
    )
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    sink = io.BytesIO()
    coding.run(coding.service.export(OWNER, "thread_diff", "diff", sink))
    diff = sink.getvalue()
    assert b"B = 2" in diff and b"new.txt" in diff and b"README.md" in diff
    checkout = tmp_path / "checkout"
    for name, data, _ in original:
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (checkout / name).write_bytes(data)
    (tmp_path / "workspace.diff").write_bytes(diff)
    subprocess.run(
        ["git", "apply", "--whitespace=nowarn", str(tmp_path / "workspace.diff")],
        cwd=checkout,
        check=True,
        capture_output=True,
    )
    assert (checkout / "pkg/mod.py").read_text() == "A = 1\nB = 2\n"
    assert (checkout / "new.txt").read_text() == "new\n"
    assert not (checkout / "README.md").exists()
    exported = io.BytesIO()
    coding.run(coding.service.export(OWNER, "thread_diff", "archive", exported))
    exported.seek(0)
    with tarfile.open(fileobj=exported, mode="r:gz") as tree:
        names = {member.name.removeprefix("./") for member in tree.getmembers()}
    assert {"pkg/mod.py", "new.txt"} <= names and "README.md" not in names
    assert json.dumps(status)  # the status holds sizes and times only


# --- Phase 2b: a session's network is its own socket of the egress proxy, and nothing else ----

PROXY_LINE = (
    "env | grep -c -E '^(HTTPS_PROXY|https_proxy)=http://127.0.0.1:3128$' || true"
)
FETCH = (
    'python3 -c "import sys, urllib.request; '
    "sys.excepthook = lambda kind, error, trace: print("
    "'refused-403' if '403' in str(error) else 'failed'); "
    "urllib.request.urlopen('https://pypi.org/simple/', timeout=10); print('fetched')\" "
    "2>/dev/null"
)
RAW = (
    'python3 -c "import socket; s = socket.socket(); s.settimeout(3); '
    "print('reached' if s.connect_ex(('1.1.1.1', 443)) == 0 else 'refused')\" "
    "2>/dev/null || echo refused"
)
RESOLVE = (
    "python3 -c \"import socket; socket.getaddrinfo('pypi.org', 443)\" 2>/dev/null "
    "&& echo resolved || echo unresolved"
)


def test_a_session_with_network_reaches_only_its_own_proxy_socket_gvisor(
    coding, egress_proxy
):
    # Core opened the attempt's socket before the call, and the admission names it (T059).
    admission = _admission(
        "thread_egress", hosts=("pypi.org",), egress_socket=egress_proxy.open()
    )
    # The guest's tools go through the relay on loopback, which leads to the session's socket.
    assert _last_line(coding.terminal(admission, PROXY_LINE)) == "2"
    fetched = coding.terminal(admission, FETCH)
    assert _last_line(fetched) == "refused-403", fetched["text"]
    # (urllib asks with HTTP/1.0, pip and git with HTTP/1.1)
    assert [line.rsplit(" ", 1)[0] for line in egress_proxy.first_lines] == [
        "CONNECT pypi.org:443"
    ]
    # The socket and the CA's certificate are all that the guest sees of the proxy, read-only.
    listed = coding.terminal(admission, "ls -A /run/egress | tr '\\n' ' '")
    assert _last_line(listed) == "ca.pem egress.sock", listed["text"]
    wrote = coding.terminal(
        admission, "touch /run/egress/x 2>/dev/null && echo wrote || echo refused"
    )
    assert _last_line(wrote) == "refused", wrote["text"]
    # Everything else is as without network: no interface but loopback, no resolver, no address.
    assert _last_line(coding.terminal(admission, RAW)) == "refused"
    assert _last_line(coding.terminal(admission, RESOLVE)) == "unresolved"
    interfaces = coding.terminal(
        admission, "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l"
    )
    assert _last_line(interfaces) == "0", interfaces["text"]
    # The proxy's own control socket is out of reach: only the session's socket is mounted. The
    # sandbox service only read the session's refusals and never asked for a socket.
    assert egress_proxy.ops and "open" not in egress_proxy.ops
    coding.run(coding.service.close_run(admission.run_id, "run_ended"))
    assert egress_proxy.ops[-1] == "close"


def test_a_session_without_network_has_no_socket_and_no_proxy_gvisor(
    coding, egress_proxy
):
    admission = _admission("thread_no_egress")
    assert _last_line(coding.terminal(admission, PROXY_LINE)) == "0"
    listed = coding.terminal(admission, "ls -A /run/egress | wc -l")
    assert _last_line(listed) == "0", listed["text"]
    assert _last_line(coding.terminal(admission, FETCH)) == "failed"
    assert egress_proxy.ops == [] and egress_proxy.first_lines == []


def test_a_session_whose_proxy_is_missing_has_no_network_and_says_so_gvisor(coding):
    admission = _admission(
        "thread_proxy_missing", hosts=("pypi.org",), egress_socket="0" * 32
    )
    result = coding.terminal(admission, "echo hello")
    assert result["text"].rstrip().endswith("[network: not available]"), result["text"]
    assert _last_line(coding.terminal(admission, PROXY_LINE)) == "0"
    assert _last_line(coding.terminal(admission, FETCH)) == "failed"


# --- Phase 2c: a session's git is its own socket of the git proxy, for one repository only -----

GIT_FOOTER = "[git: not available]"


def _clone(coding, thread_id: str, socket_name: str) -> dict:
    return coding.run(
        coding.service.clone_workspace(
            OWNER,
            thread_id,
            socket=socket_name,
            repository=REPOSITORY,
            repository_id=REPOSITORY_ID,
            branch=BRANCH,
            base="main",
            seconds=120,
        )
    )


def test_a_workspace_is_cloned_and_pushed_only_through_its_own_git_socket_gvisor(
    coding, git_host
):
    socket_name = git_host.open()
    # The clone runs in a sandbox of its own whose only way out is the socket.
    cloned = _clone(coding, "thread_git", socket_name)
    assert cloned["base_commit"] == git_host.head("main"), cloned
    assert cloned["files"] == 1, cloned
    assert git_host.paths and all(
        path.startswith(f"/github.com/{REPOSITORY}/") for path in git_host.paths
    ), git_host.paths
    admission = _admission("thread_git", git_socket=socket_name)
    # The socket is all that the guest sees of the proxy, read-only.
    listed = coding.terminal(admission, "ls -A /run/git | tr '\\n' ' '")
    assert _last_line(listed) == "git.sock", listed["text"]
    wrote = coding.terminal(
        admission, "touch /run/git/x 2>/dev/null && echo wrote || echo refused"
    )
    assert _last_line(wrote) == "refused", wrote["text"]
    # The session's branch, made from main, with its upstream; git's own push sends it.
    branch = coding.terminal(
        admission, "cd /workspace && git rev-parse --abbrev-ref HEAD"
    )
    assert _last_line(branch) == BRANCH, branch["text"]
    before = len(git_host.paths)
    pushed = coding.terminal(
        admission,
        "cd /workspace && echo change > change.txt && git add change.txt "
        "&& git commit --quiet -m change && git push --quiet origin HEAD 2>/dev/null "
        "&& git rev-parse HEAD || echo push-failed",
    )
    head = _last_line(pushed)
    assert head != "push-failed" and git_host.head(BRANCH) == head, pushed["text"]
    assert any(
        path.endswith("/git-receive-pack") for path in git_host.paths[before:]
    ), git_host.paths
    # The commit carries the operator's agent identity, and git never asked for a credential.
    author = coding.terminal(
        admission, "cd /workspace && git log -1 --format='%an <%ae>'"
    )
    assert _last_line(author) == f"{AUTHOR_NAME} <{AUTHOR_EMAIL}>", author["text"]
    # Another repository's address is not rewritten: it has no way out at all.
    seen = len(git_host.paths)
    other = coding.terminal(
        admission,
        "git ls-remote https://github.com/acme/other >/dev/null 2>&1 "
        "&& echo reached || echo refused",
    )
    assert _last_line(other) == "refused", other["text"]
    assert len(git_host.paths) == seen, git_host.paths
    # Everything else is as without network: no interface but loopback, no resolver.
    assert _last_line(coding.terminal(admission, RAW)) == "refused"
    assert _last_line(coding.terminal(admission, RESOLVE)) == "unresolved"
    interfaces = coding.terminal(
        admission, "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l"
    )
    assert _last_line(interfaces) == "0", interfaces["text"]


def test_a_session_without_git_has_no_git_socket_gvisor(coding, git_host):
    admission = _admission("thread_no_git")
    listed = coding.terminal(admission, "ls -A /run/git | wc -l")
    assert _last_line(listed) == "0", listed["text"]
    configured = coding.terminal(
        admission, "env | grep -c '^GIT_CONFIG_COUNT=' || true"
    )
    assert _last_line(configured) == "0", configured["text"]
    assert not listed["text"].rstrip().endswith(GIT_FOOTER)
    assert git_host.paths == []


def test_a_session_whose_workspace_is_not_the_repositorys_clone_has_no_git_gvisor(
    coding, git_host
):
    # The socket is there, but the thread's workspace was never cloned from the repository.
    admission = _admission("thread_not_cloned", git_socket=git_host.open())
    result = coding.terminal(admission, "ls -A /run/git | wc -l")
    assert result["text"].rstrip().endswith(GIT_FOOTER), result["text"]
    assert _last_line(result) == "0", result["text"]
    fetched = coding.terminal(
        admission,
        "git ls-remote https://github.com/acme/app >/dev/null 2>&1 "
        "&& echo reached || echo refused",
    )
    assert _last_line(fetched) == "refused", fetched["text"]
    assert git_host.paths == []
