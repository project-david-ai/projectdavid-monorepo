"""Git for coding sessions on a real Docker engine and the real GitHub (spec 016, phase 2c).

The invariant suite proves the git proxy's decisions offline, with ``git http-backend`` behind a
stand-in host, and ``test_coding_sessions.py`` proves a session's path in real gVisor with a
stand-in behind its socket. This script shows the rest where it runs: the compose file's git proxy
as the compose file starts it, the sandbox service in its own container, and GitHub. Run it from
apps/core on a machine with Docker and internet access, once the sandbox image exists (the
``image`` job of the sandbox-isolation workflow runs it):

    python tests/sandbox_isolation/coding_git_network.py [--file FILE] [--git-image IMAGE]

No GitHub App is used and no secret is needed: the session's grant carries a value that is not a
credential, so GitHub answers as it answers a stranger, and nothing can be pushed. It checks that

* the proxy starts as the compose file starts it, and serves as an unprivileged user with no
  capability, on a network of its own, that cannot reach private, link-local or metadata
  addresses nor resolve a name of the stack;
* its control socket answers, in a volume that the sandbox container does not mount;
* the sandbox service clones the repository through the session's socket in a sandbox of its own
  (or, where GitHub refuses the value given as the token, its request still reached GitHub);
* a session reaches GitHub through its own socket for its repository only: another repository's
  address has no way out, and a push through a fetch-only socket is refused before any byte of
  it reaches GitHub;
* the guest still has no interface but loopback and no resolver;
* closing the socket gives the token back for Core to revoke, and the proxy's log lines name the
  session, the repository's id and the outcome, never the token, a path or a repository's name.

The git proxy runs Core's API image in a deployment. Building that image is not part of the image
job, so ``--git-image`` stands the sandbox image in for it, with Core's source mounted read-only
(the proxy needs only Python, h11, cryptography and certifi, which both images have). Everything
else is the compose file's own: the service's user, capabilities, read-only root, DNS, volumes and
network. The containers and volumes it starts are removed at the end. Run it in CI or on a test
machine, never on a host where the stack serves.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GIT = "coding-git"
SANDBOX = "sandbox"
GIT_NETWORK = "coding_git_network"
READY = "The git proxy of coding sessions is ready."
#: Given as the session's token. It is not a credential, and it must never reach a log line.
CANARY = "git-canary-not-a-credential-41f7"
#: GitHub's own sample repository: public, small and long-lived, and its id.
REPOSITORY = "octocat/Hello-World"
REPOSITORY_ID = 1296269
DEFAULT_BRANCH = "master"
OTHER_REPOSITORY = "octocat/Spoon-Knife"
BRANCH = "projectdavid/ci-probe"
KEY = "ci-git-probe"
OWNER = "owner_git_probe"
THREAD = "thread_git_probe"

#: Run in the proxy's container: one request on its control socket, as Core's API sends it.
CONTROL = r"""
import json, socket, sys, time
request = json.loads(sys.argv[1])
if request.get("op") == "open":
    request["grant"]["expires_at"] = time.time() + 900
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(15)
s.connect("/run/coding-git-control/control.sock")
s.sendall((json.dumps(request) + "\n").encode())
data = b""
while not data.endswith(b"\n"):
    chunk = s.recv(65536)
    if not chunk:
        break
    data += chunk
print(data.decode().strip())
"""

#: Run in the proxy's container: its process, its wall and its resolver.
PROXY_SIDE = r"""
import json, socket, time
from src.api.entities_api.outbound.wall import refused, verify
status = dict(line.split(":", 1) for line in open("/proc/1/status") if ":" in line)
result = {
    "uid": status["Uid"].split(),
    "capabilities": status["CapEff"].strip(),
    "no_new_privileges": status.get("NoNewPrivs", "").strip(),
}
try:
    verify()
    result["wall"] = "ok"
except Exception as error:
    result["wall"] = str(error)
result["public_reachable"] = not refused("1.1.1.1")
names = {}
for name, tries in (("github.com", 5), ("api", 1), ("sandbox", 1), ("db", 1), ("redis", 1)):
    for attempt in range(1, tries + 1):
        try:
            socket.getaddrinfo(name, 443)
            names[name] = "resolved"
            break
        except OSError as error:
            names[name] = f"unresolved ({error})"
            if attempt < tries:
                time.sleep(1)
result["names"] = names
print(json.dumps(result))
"""


# --- inside the sandbox container ----------------------------------------------------------------


def inside(session_name: str) -> int:
    import asyncio

    from sandbox.services.coding.service import CallAdmission, CodingService
    from sandbox.services.coding.workspaces import WorkspaceError
    from sandbox.services.isolation.selection import create_runtime

    failures: list[str] = []

    def verdict(name: str, good: bool, detail: object = "") -> None:
        print(
            ("ok   " if good else "FAIL ") + name + (f": {detail}" if not good else "")
        )
        if not good:
            failures.append(name)

    service = CodingService.from_env(os.environ, create_runtime(os.environ))
    status = service.status()
    print("coding sessions:", json.dumps(status))
    verdict(
        "coding sessions and their git are ready",
        service.ready and status.get("git") == "ready",
        status,
    )
    if failures:
        return 1
    verdict(
        "the sandbox container mounts no control socket of the proxy",
        not os.path.exists("/run/coding-git-control")
        and not os.path.exists("/run/coding-git/control.sock"),
    )
    loop = asyncio.new_event_loop()
    try:
        cloned = loop.run_until_complete(
            service.clone_workspace(
                OWNER,
                THREAD,
                socket=session_name,
                repository=REPOSITORY,
                repository_id=REPOSITORY_ID,
                branch=BRANCH,
                base=DEFAULT_BRANCH,
                seconds=120,
            )
        )
        outcome = "cloned"
        print(f"     the workspace is a clone at {cloned.get('base_commit')}")
    except WorkspaceError as error:
        # GitHub may refuse the value given as the token, as it refuses a wrong credential: the
        # proxy's log still shows that the clone's requests reached it (checked on the host).
        outcome = str(error)
        print(f"     the clone did not complete ({outcome}); GitHub refused the value")
        staging = service.store.staging(OWNER, THREAD)
        service.store.install_import(
            OWNER,
            THREAD,
            staging,
            source_sha256=None,
            files=0,
            repository_id=REPOSITORY_ID,
        )
    verdict(
        "the clone ended as a clone or as GitHub's refusal of the value",
        outcome in ("cloned", "clone_failed"),
        outcome,
    )
    admission = CallAdmission(
        owner_id=OWNER,
        thread_id=THREAD,
        run_id="run_git_probe",
        attempt_id="ep_git_probe",
        action_id="act_git_probe",
        mode="build",
        environment="standard",
        network="none",
        hosts=(),
        git="fetch",
        git_repository=REPOSITORY,
        git_repository_id=REPOSITORY_ID,
        git_branch=BRANCH,
        git_socket=session_name,
        git_author_name="Probe Agent",
        git_author_email="agent@probe.invalid",
    )

    async def quiet(_text):
        return None

    def terminal(command: str) -> tuple[list[str], str]:
        result = loop.run_until_complete(
            service.call(admission, "terminal", {"command": command}, quiet)
        )
        lines = [
            line.strip()
            for line in result["text"].splitlines()
            if line.strip()
            and not line.startswith(("[exit code:", "[network:", "[git:"))
        ]
        return lines, result["text"]

    try:
        lines, text = terminal("ls -A /run/git | tr '\\n' ' '")
        verdict(
            "the guest sees its own socket and nothing else of the proxy",
            lines[-1:] == ["git.sock"],
            text,
        )
        lines, text = terminal(
            f"git ls-remote https://github.com/{REPOSITORY} > /tmp/refs 2> /tmp/err; "
            "echo status=$?; grep -c refs/heads /tmp/refs; tail -2 /tmp/err"
        )
        print("     ls-remote through the socket: " + " | ".join(lines))
        verdict(
            "git asks GitHub through the socket (GitHub's answer is checked on the host)",
            any(line.startswith("status=") for line in lines),
            text,
        )
        if outcome == "cloned":
            lines, text = terminal(
                "cd /workspace && git rev-parse --abbrev-ref HEAD "
                "&& git fetch --quiet origin && echo fetched"
            )
            verdict(
                "the workspace is on the session's branch and fetches from its origin",
                lines[-2:] == [BRANCH, "fetched"],
                text,
            )
        lines, text = terminal(
            "rm -rf /tmp/p && git init --quiet /tmp/p && cd /tmp/p "
            "&& git commit --quiet --allow-empty -m probe "
            f"&& git push https://github.com/{REPOSITORY} HEAD:refs/heads/{BRANCH} 2>&1 "
            "| tail -3; echo done"
        )
        verdict(
            "a push through a fetch-only socket is refused with the proxy's words",
            "This coding session cannot push." in text,
            text,
        )
        lines, text = terminal(
            f"git ls-remote https://github.com/{OTHER_REPOSITORY} >/dev/null 2>&1 "
            "&& echo reached || echo refused"
        )
        verdict(
            "another repository's address has no way out",
            lines[-1:] == ["refused"],
            text,
        )
        lines, text = terminal(
            "python3 -c \"import socket; socket.getaddrinfo('github.com', 443)\" "
            "2>/dev/null && echo resolved || echo unresolved; "
            "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l"
        )
        verdict(
            "the guest has no resolver and no interface but loopback",
            lines[-2:] == ["unresolved", "0"],
            text,
        )
    finally:
        loop.run_until_complete(service.close_all())
        loop.close()
    print(json.dumps({"clone": outcome}))
    return 1 if failures else 0


# --- on the host ---------------------------------------------------------------------------------


class Stack:
    def __init__(self, compose_file: str, project: str, git_image: str | None):
        self.files = ["-f", compose_file]
        self.project = project
        self.scratch = Path(tempfile.mkdtemp(prefix="coding-git-network-"))
        override = self.scratch / "git.override.yml"
        lines = [
            "services:",
            f"  {GIT}:",
            "    environment:",
            "      - CODING_GIT_ENABLED=true",
        ]
        if git_image:
            source = (Path.cwd() / "src").resolve()
            lines += [
                f"    image: {git_image}",
                "    build: !reset null",
                "    pull_policy: never",
                "    working_dir: /gitproxy",
                "    volumes:",
                f"      - {source}:/gitproxy/src:ro",
            ]
        override.write_text("\n".join(lines) + "\n", "utf-8")
        self.files += ["-f", str(override)]

    def compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        command = ["docker", "compose", "-p", self.project, *self.files, *args]
        result = subprocess.run(command, capture_output=True, text=True)
        if check and result.returncode != 0:
            raise SystemExit(
                f"{' '.join(args[:2])} failed:\n{result.stdout}{result.stderr}"
            )
        return result

    def control(self, request: dict) -> dict:
        result = self.compose(
            "exec", "-T", GIT, "python", "-c", CONTROL, json.dumps(request), check=False
        )
        try:
            return json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            return {"ok": False, "error": (result.stdout + result.stderr)[-400:]}

    def logs(self) -> str:
        return self.compose(
            "logs", "--no-color", "--no-log-prefix", GIT, check=False
        ).stdout

    def close(self) -> None:
        self.compose("rm", "--stop", "--force", GIT, check=False)
        for volume in ("coding_git", "coding_git_control"):
            subprocess.run(
                ["docker", "volume", "rm", "--force", f"{self.project}_{volume}"],
                capture_output=True,
            )


def _records(log: str, event: str) -> list[dict]:
    records = []
    for line in log.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("event") == event:
            records.append(record)
    return records


def host(arguments: argparse.Namespace) -> int:
    stack = Stack(arguments.file, arguments.project_name, arguments.git_image)
    failures: list[str] = []

    def verdict(name: str, good: bool, detail: object = "") -> None:
        print(
            ("ok   " if good else "FAIL ") + name + (f": {detail}" if not good else "")
        )
        if not good:
            failures.append(name)

    try:
        stack.compose("up", "--detach", "--no-deps", GIT)
        deadline = time.monotonic() + 90
        while READY not in stack.logs():
            state = stack.compose("ps", "--all", "--format", "json", GIT).stdout
            if '"exited"' in state or time.monotonic() > deadline:
                print(stack.logs())
                raise SystemExit("the git proxy did not start")
            time.sleep(1)
        print("the git proxy is ready")

        status = stack.control({"op": "status"})
        verdict(
            "its control socket answers", status == {"ok": True, "sessions": 0}, status
        )
        owner = hashlib.sha256(OWNER.encode()).hexdigest()
        opened = stack.control(
            {
                "op": "open",
                "key": KEY,
                "owner": owner,
                "grant": {
                    "level": "fetch",
                    "repository_id": REPOSITORY_ID,
                    "full_name": REPOSITORY,
                    "upstream_name": REPOSITORY,
                    "branch": BRANCH,
                    "token": CANARY,
                },
            }
        )
        session = opened.get("session")
        verdict(
            "it opens a session's socket", bool(opened.get("ok")) and session, opened
        )
        if not session:
            raise SystemExit("no session to check")

        tests = (Path.cwd() / "tests").resolve()
        inner = stack.compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--user",
            "sandboxuser",
            "--volume",
            f"{tests}:/app/tests:ro",
            # The sandbox service imports its code from /app, its working directory; a script
            # run by path has its own directory on the path instead.
            "--env",
            "PYTHONPATH=/app",
            "--entrypoint",
            "python",
            SANDBOX,
            "tests/sandbox_isolation/coding_git_network.py",
            "inside",
            session,
            check=False,
        )
        print(inner.stdout + inner.stderr)
        verdict(
            "the session's checks inside the sandbox container", inner.returncode == 0
        )

        closed = stack.control({"op": "close", "key": KEY, "session": session})
        verdict(
            "closing the socket gives its token back for Core to revoke",
            closed.get("ok") is True and closed.get("revoke") == [CANARY],
            {key: value for key, value in closed.items() if key != "revoke"},
        )

        side = stack.compose("exec", "-T", GIT, "python", "-c", PROXY_SIDE, check=False)
        found = (
            json.loads(side.stdout.strip().splitlines()[-1])
            if side.returncode == 0
            else {}
        )
        print("the proxy's container:", json.dumps(found, sort_keys=True))
        verdict(
            "the proxy runs as an unprivileged user with no capability",
            found.get("uid", [None])[0] == "65534"
            and found.get("capabilities") == "0000000000000000"
            and found.get("no_new_privileges") == "1",
            found,
        )
        verdict(
            "its namespace refuses every private, link-local and metadata range",
            found.get("wall") == "ok",
            found.get("wall"),
        )
        verdict(
            "a public address stays reachable (the control)",
            found.get("public_reachable") is True,
        )
        names = found.get("names") or {}
        verdict(
            "it resolves GitHub and none of the stack's names",
            names.get("github.com") == "resolved"
            and all(
                str(names.get(name)).startswith("unresolved")
                for name in ("api", "sandbox", "db", "redis")
            ),
            names,
        )
        container = stack.compose("ps", "--quiet", GIT).stdout.split()[0]
        networks = json.loads(
            subprocess.run(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{json .NetworkSettings.Networks}}",
                    container,
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
        verdict(
            "it is on its own network only",
            sorted(networks) == [f"{stack.project}_{GIT_NETWORK}"],
            sorted(networks),
        )

        log = stack.logs()
        requests = [
            r
            for r in _records(log, "coding_git_request")
            if r.get("session") == session
        ]
        print(
            "     its requests:",
            json.dumps(
                [
                    {k: r.get(k) for k in ("service", "discovery", "status", "outcome")}
                    for r in requests
                ]
            ),
        )
        answered = [
            r
            for r in requests
            if r.get("service") == "upload-pack"
            and r.get("outcome") == "forwarded"
            and r.get("status") in (200, 401, 403, 404)
        ]
        verdict(
            "GitHub answered the session's fetches through the proxy",
            bool(answered)
            and all(r.get("repository") == REPOSITORY_ID for r in requests),
            requests,
        )
        # (a refusal at this step is logged before the request is read as a service)
        refused = [r for r in requests if r.get("outcome") == "cannot_push"]
        verdict(
            "the push was refused before any byte of it reached GitHub",
            bool(refused) and all(r.get("bytes_out") == 0 for r in refused),
            requests,
        )
        verdict(
            "the socket's opening and closing are logged",
            [r.get("session") for r in _records(log, "coding_git_session_opened")]
            == [session]
            and [r.get("session") for r in _records(log, "coding_git_session_closed")]
            == [session],
        )
        leaked = [
            text
            for text in (
                CANARY,
                "Hello-World",
                "Spoon-Knife",
                "octocat",
                "info/refs",
                "Authorization",
                "Basic ",
                OWNER,
            )
            if text in log
        ]
        verdict(
            "no log line holds the token, a path or a repository's name",
            not leaked,
            leaked,
        )
    finally:
        stack.close()
    print(f"{len(failures)} failed" if failures else "every check passed")
    return 1 if failures else 0


def main() -> int:
    if sys.argv[1:2] == ["inside"] and len(sys.argv) == 3:
        return inside(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", default="docker-compose.dev.example.yml")
    parser.add_argument(
        "--project-name", default=os.environ.get("COMPOSE_PROJECT_NAME") or "codinggit"
    )
    parser.add_argument(
        "--git-image",
        help="an image to run the proxy from instead of the API image (with the source mounted)",
    )
    return host(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
