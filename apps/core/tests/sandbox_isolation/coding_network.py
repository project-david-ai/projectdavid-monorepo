"""Network for coding sessions on a real Docker engine and the real internet (spec 016, phase 2b).

The invariant suite proves the egress proxy's decisions offline, over a table of requests, and
``test_coding_sessions.py`` proves the session's path in real gVisor with a stand-in proxy. This
script shows the whole of it where it runs: the compose file's egress service and sandbox, a
coding session started by the sandbox service in its own container, and real hosts. Run it from
apps/core on a machine with Docker and internet access, once the sandbox image exists (the
``image`` job of the sandbox-isolation workflow runs it):

    python tests/sandbox_isolation/coding_network.py [--file FILE] [--egress-image IMAGE]

It checks that

* Core opens each attempt's socket on the proxy's control socket for Core, in a volume that the
  sandbox service does not mount, and the sandbox service's own control socket refuses to open
  one (tasks T059);
* a session whose Run declares an allow-list downloads a package from PyPI with pip and clones a
  public repository from GitHub with git, in both of its protocol versions and then the rest of
  its history, through the proxy and nothing else;
* the proxy refuses a host off the list, an IP literal, the metadata address, a name of the stack,
  an upload, a request with a body that is not git's fetch, a credential in a header or in the
  query and a git push, and the terminal result says which hosts it refused;
* the guest still has no interface but loopback and no resolver, so no request goes around the
  proxy, and a session without network has no socket and no proxy settings at all;
* the session's closing event carries the proxy's totals;
* the proxy runs as an unprivileged user with no capability, on a network of its own, cannot
  reach private, link-local or metadata addresses nor resolve a name of the stack;
* its log lines name the host and never a path, a query or a header's value.

It also measures, without judging, what a common install (``pip download`` of a few large
packages) and a full clone of a mid-sized repository cost a session against the proxy's default
bounds: the seconds, the requests and the bytes each way (spec 016, T038).

The egress service runs Core's API image in a deployment. Building that image is not part of the
image job, so ``--egress-image`` stands the sandbox image in for it, with Core's source mounted
read-only (the proxy needs only Python, h11, cryptography and certifi, which both images have).
Everything else is the compose file's own: the service's user, capabilities, read-only root, DNS,
volumes and network. Core's API is not started either: Core's own code opens the attempts' sockets
from the proxy's container, which mounts the control volume where the API does. The containers and
volumes it starts are removed at the end. Run it in CI or on a test machine, never on a host where
the stack serves.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EGRESS = "coding-egress"
SANDBOX = "sandbox"
EGRESS_NETWORK = "coding_egress_network"
#: A value that must never reach a log line (sent as a credential and in a path).
CANARY = "egress-canary-not-a-credential-5c1e"
HOSTS = ("pypi.org", "files.pythonhosted.org", "github.com", "codeload.github.com")
#: Small, public and long-lived: GitHub's own sample repository, and a pure-Python wheel.
REPOSITORY = "https://github.com/octocat/Hello-World.git"
NEGOTIATION = "application/x-git-upload-pack-request"
PACKAGE = "six==1.17.0"
READY = "The egress proxy of coding sessions is ready."
OWNER = "owner_network_probe"
#: The attempts that get a socket, and the variable that hands their names to the sandbox side.
ONLINE = ("network", "measure")
SOCKETS_VARIABLE = "CODING_NETWORK_SOCKETS"
#: Where Core's API mounts the proxy's control volume (the sandbox service never does).
CORE_CONTROL_DIR = "/run/coding-egress-control"
#: What the measurement downloads: wheels of a few large, common packages with their
#: dependencies, and a repository with a few thousand commits.
MEASURED_PACKAGES = "'numpy==2.1.3' 'pandas==2.2.3' 'requests==2.32.3'"
MEASURED_REPOSITORY = "https://github.com/psf/requests.git"
#: The proxy's default bounds per session (settings.py), to compare the measurement with.
DEFAULT_BOUNDS = {
    "requests_per_minute": 600,
    "bytes_in": 2 * 1024**3,
    "bytes_out": 64 * 1024**2,
    "request_seconds": 300,
}


# --- inside the sandbox container ----------------------------------------------------------------


def _urlopen(url: str, *, data: str = "", headers: dict[str, str] | None = None) -> str:
    """A one-line Python fetch in the guest: prints the status, or ``refused <code>``."""
    request = f"urllib.request.Request({url!r}"
    if data:
        request += f", data={data!r}.encode()"
    if headers:
        request += f", headers={headers!r}"
    request += ")"
    return (
        'python3 -c "import sys, urllib.request, urllib.error; '
        "sys.excepthook = lambda kind, error, trace: print('refused', "
        "getattr(error, 'code', None) or ('403' if '403' in str(error) else 'failed')); "
        f"print('status', urllib.request.urlopen({request}, timeout=20).status)\""
    )


def inside() -> int:
    import asyncio

    from sandbox.services.coding.service import CallAdmission, CodingService
    from sandbox.services.isolation.selection import create_runtime

    events: list[tuple[str, str, dict]] = []

    async def sink(kind, session, details):
        events.append((kind, session.run_id, dict(details)))

    service = CodingService.from_env(
        os.environ, create_runtime(os.environ), events=sink
    )
    status = service.status()
    print("coding sessions:", json.dumps(status))
    if not service.ready or status["network"] != "ready":
        print("FAIL coding sessions or their network are not ready")
        return 1

    # The sockets that Core opened for the attempts, before their calls, on the host side.
    sockets = json.loads(os.environ.get(SOCKETS_VARIABLE) or "{}")

    def admission(name: str, hosts: tuple[str, ...]) -> CallAdmission:
        return CallAdmission(
            owner_id=OWNER,
            thread_id=f"thread_{name}",
            run_id=f"run_{name}",
            attempt_id=f"ep_{name}",
            action_id="act_network_probe",
            mode="build",
            environment="standard",
            network="allowlist" if hosts else "none",
            hosts=hosts,
            egress_socket=sockets.get(name, "") if hosts else "",
        )

    online, offline = admission("network", HOSTS), admission("no_network", ())
    failures: list[str] = []

    async def quiet(_text):
        return None

    def output(result: dict) -> list[str]:
        return [
            line.strip()
            for line in result["text"].splitlines()
            if line.strip() and not line.startswith(("[exit code:", "[network:"))
        ]

    async def check(
        name, session, command, *, last=None, ending=(), contains=(), refused=()
    ):
        result = await service.call(session, "terminal", {"command": command}, quiet)
        lines = output(result)
        problems = []
        if last is not None and not (lines and lines[-1].startswith(last)):
            problems.append(f"last line is not {last!r}")
        if ending and lines[-len(ending) :] != list(ending):
            problems.append(f"the output does not end with {list(ending)!r}")
        problems += [f"no {text!r}" for text in contains if text not in result["text"]]
        for host, reason in refused:
            if f"{host} ({reason})" not in result["text"]:
                problems.append(
                    f"the result does not say that {host} was refused ({reason})"
                )
            if host not in (result.get("refused_hosts") or []):
                problems.append(f"{host} is not among the refused hosts")
        print(("FAIL " if problems else "ok   ") + name)
        if problems:
            print("     " + "; ".join(problems))
            print("     " + result["text"].replace("\n", "\n     "))
            failures.append(name)
        return result

    def verdict(name: str, problems: list[str]) -> None:
        print(("FAIL " if problems else "ok   ") + name)
        if problems:
            print("     " + "; ".join(problems))
            failures.append(name)

    async def scenario():
        # The sandbox service only reads and closes sockets (T059): its control socket refuses
        # to open one, and the control socket where Core opens them is not in its container.
        assert service.egress is not None
        forged = "f" * 32
        problems = []
        if await service.egress.ask({"op": "status"}) is None:
            problems.append("its control socket does not answer")
        opened = await service.egress.ask(
            {"op": "open", "session": forged, "owner": "0" * 64, "hosts": list(HOSTS)}
        )
        if opened is not None or os.path.exists(service.egress.directory(forged)):
            problems.append("its control socket opened a socket")
        if os.path.exists(CORE_CONTROL_DIR):
            problems.append(f"{CORE_CONTROL_DIR} is in the sandbox's container")
        if sorted(sockets) != sorted(ONLINE) or not all(
            os.path.isdir(service.egress.directory(name)) for name in sockets.values()
        ):
            problems.append(
                f"the sockets that Core opened are not all there: {sockets}"
            )
        verdict(
            "only Core opens a session's socket, on a control socket the sandbox cannot reach",
            problems,
        )
        started = time.monotonic()
        await check(
            "pip downloads a package from PyPI through the proxy",
            online,
            f"pip download --no-deps --no-cache-dir --disable-pip-version-check --dest /tmp/dl "
            f"'{PACKAGE}' > /tmp/pip.log 2>&1; tail -3 /tmp/pip.log; ls /tmp/dl",
            last="six-1.17.0",
        )
        await check(
            "git clones a public repository from GitHub through the proxy",
            online,
            f"git clone --quiet --depth 1 {REPOSITORY} /tmp/clone 2>&1 | tail -3; "
            "git -C /tmp/clone rev-parse --is-inside-work-tree",
            last="true",
        )
        await check(
            "git clones it in protocol version 0 too, and fetches the rest of its history",
            online,
            f"git -c protocol.version=0 clone --quiet --depth 1 {REPOSITORY} /tmp/older 2>&1 "
            "| tail -3; git -C /tmp/older rev-list --count HEAD; "
            "git -C /tmp/older -c protocol.version=0 fetch --quiet --unshallow 2>&1 | tail -3; "
            "test $(git -C /tmp/older rev-list --count HEAD) -gt 1 && echo whole",
            ending=("1", "whole"),
        )
        print(f"     (both took {time.monotonic() - started:.1f} s)")
        await check(
            "a host off the allow-list is refused",
            online,
            _urlopen("https://example.com/"),
            last="refused 403",
            refused=[("example.com", "not on the allow-list")],
        )
        await check(
            "an IP literal and the metadata address are refused",
            online,
            _urlopen("https://1.1.1.1/")
            + "; "
            + _urlopen("http://169.254.169.254/latest/meta-data/"),
            last="refused 403",
            refused=[
                ("1.1.1.1", "not on the allow-list"),
                ("169.254.169.254", "not on the allow-list"),
            ],
        )
        await check(
            "a name of the stack is refused",
            online,
            _urlopen("https://api:9000/") + "; " + _urlopen("https://sandbox/"),
            last="refused 403",
            refused=[("sandbox", "not on the allow-list")],
        )
        await check(
            "an upload is refused",
            online,
            _urlopen("https://pypi.org/legacy/", data=CANARY),
            last="refused 403",
            refused=[("pypi.org", "not a download")],
        )
        await check(
            "a request with a body that is not git's fetch is refused, whatever it says it is",
            online,
            _urlopen(
                f"{REPOSITORY}/git-upload-pack",
                data=CANARY,
                headers={"Content-Type": NEGOTIATION},
            ),
            last="refused 403",
            refused=[("github.com", "not a download")],
        )
        await check(
            "a credential is refused, in a header or in the query",
            online,
            "; ".join(
                _urlopen(url, headers=headers)
                for url, headers in (
                    (
                        f"https://pypi.org/simple/{CANARY}/",
                        {"Authorization": f"Bearer {CANARY}"},
                    ),
                    ("https://pypi.org/simple/six/", {"Private-Token": CANARY}),
                    (f"https://pypi.org/simple/six/?private_token={CANARY}", None),
                )
            ),
            ending=("refused 403",) * 3,
            refused=[("pypi.org", "credential refused")],
        )
        await check(
            "git push is refused before it reaches GitHub",
            online,
            "cd /tmp && git init --quiet push && cd push && "
            "git -c user.email=probe@example.invalid -c user.name=probe "
            "commit --quiet --allow-empty -m probe && "
            f"git push {REPOSITORY} HEAD:refs/heads/{CANARY} 2>&1 | tail -3; cd /workspace",
            contains=("Only downloads are allowed from a coding session.",),
            refused=[("github.com", "not a download")],
        )
        await check(
            "nothing goes around the proxy: no address, no UDP, no resolver",
            online,
            "python3 -c \"import socket; targets = [(socket.SOCK_STREAM, ('1.1.1.1', 443)), "
            "(socket.SOCK_DGRAM, ('8.8.8.8', 53))]; sockets = [socket.socket(socket.AF_INET, "
            "kind) for kind, _ in targets]; [s.settimeout(3) for s in sockets]; "
            "print(*['reached' if s.connect_ex(address) == 0 else 'refused' "
            'for s, (_, address) in zip(sockets, targets)])"; '
            "python3 -c \"import socket; socket.getaddrinfo('pypi.org', 443)\" 2>/dev/null "
            "&& echo resolved || echo unresolved; "
            "ls /sys/class/net 2>/dev/null | grep -v '^lo$' | wc -l",
            ending=("refused refused", "unresolved", "0"),
        )
        await check(
            "a session without network has no socket and no proxy settings",
            offline,
            "ls -A /run/egress | wc -l; env | grep -ci proxy; "
            "pip download --no-deps --retries 0 --timeout 5 --dest /tmp/dl six "
            "> /dev/null 2>&1 && echo downloaded || echo failed",
            ending=("0", "0", "failed"),
        )
        await service.close_run(online.run_id, "run_ended")
        await service.close_run(offline.run_id, "run_ended")

    async def measure() -> dict:
        # Not a check: the numbers go to the log, to compare with the default bounds.
        session = admission("measure", HOSTS)
        steps: dict = {}
        for name, command in (
            (
                "pip",
                "pip download --no-cache-dir --disable-pip-version-check --progress-bar off "
                f"--dest /tmp/measure {MEASURED_PACKAGES} 2>&1 "
                "| sed -u -n 's/^Saved .*[/]/saved /p'; "
                "echo files $(ls /tmp/measure | wc -l) kib $(du -sk /tmp/measure | cut -f1)",
            ),
            (
                "git",
                f"git clone --quiet {MEASURED_REPOSITORY} /tmp/measure-clone 2>&1 | tail -2; "
                "echo commits $(git -C /tmp/measure-clone rev-list --count HEAD) "
                "kib $(du -sk /tmp/measure-clone | cut -f1)",
            ),
        ):
            started = time.monotonic()
            result = await service.call(
                session, "terminal", {"command": command, "timeout": 600}, quiet
            )
            last = (output(result) or [""])[-1]
            # The terminal returns after 30 s without new output, as it does to a model; like a
            # model, the measurement then reads on until the command ends (10 minutes at most).
            while (
                last.startswith("[still running") and time.monotonic() - started < 600
            ):
                result = await service.call(
                    session, "terminal", {"command": "", "timeout": 600}, quiet
                )
                last = (output(result) or [""])[-1]
            steps[name] = {
                "seconds": round(time.monotonic() - started, 1),
                "result": last,
            }
        await service.close_run(session.run_id, "run_ended")
        return steps

    asyncio.run(scenario())
    try:
        steps = asyncio.run(measure())
    except Exception as error:  # the measurement never fails the check
        steps = {"error": type(error).__name__}
    closed = {
        run_id: details
        for kind, run_id, details in events
        if kind == "coding_session_closed"
    }
    print("closing events:", json.dumps(closed, sort_keys=True))
    spent = closed.get("run_measure") or {}
    seconds = sum(
        step.get("seconds", 0) for step in steps.values() if isinstance(step, dict)
    )
    requests = spent.get("egress_requests", 0)
    print(
        "measured (not a check):",
        json.dumps(
            {
                "steps": steps,
                "requests": requests,
                "requests_per_minute": (
                    round(requests * 60 / seconds, 1) if seconds else None
                ),
                "bytes_in": spent.get("egress_bytes_in"),
                "bytes_out": spent.get("egress_bytes_out"),
                "refused": spent.get("egress_refused"),
                "default_bounds": DEFAULT_BOUNDS,
            },
            sort_keys=True,
        ),
    )
    totals = closed.get(online.run_id) or {}
    if not (
        totals.get("egress_requests", 0) >= 20
        and totals.get("egress_refused", 0) >= 10
        and totals.get("egress_bytes_in", 0) >= 10_000
        and totals.get("egress_bytes_out", 0) > 0
    ):
        failures.append(
            "the closing event of the session with network carries its totals"
        )
        print("FAIL the closing event of the session with network carries its totals")
    if "egress_requests" in (closed.get(offline.run_id) or {"egress_requests": 1}):
        failures.append("the session without network has no proxy totals")
        print("FAIL the session without network has no proxy totals")
    return 1 if failures else 0


# --- on the host -----------------------------------------------------------------------------------

#: Core's side, run in the proxy's container, which mounts the control volume where Core's API
#: does: each attempt's socket, opened the way Core opens it after an admission (T059).
CORE_SIDE = r"""
import json, sys
from src.api.entities_api.services.coding_egress import session_egress
owner, hosts, names = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
answers = {
    name: session_egress(
        {"network": "allowlist", "hosts": hosts},
        owner_id=owner,
        run_id=f"run_{name}",
        attempt_id=f"ep_{name}",
    )
    for name in names
}
print(json.dumps({name: answer.get("socket", "") for name, answer in answers.items()}))
"""

PROXY_SIDE = r"""
import json, socket, time
from src.api.entities_api.outbound.wall import REFUSED_NETWORKS, refused, verify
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
# A public name gets a few tries: a resolver's passing failure says nothing of the wall. The
# stack's names get one, and the error says whether the name is unknown or the lookup failed.
for name, tries in (("pypi.org", 5), ("api", 1), ("sandbox", 1), ("db", 1), ("redis", 1)):
    for attempt in range(1, tries + 1):
        try:
            socket.getaddrinfo(name, 443)
            names[name] = "resolved"
            break
        except OSError as error:
            names[name] = f"unresolved ({error})"
            if attempt < tries:
                result.setdefault("failed_tries", {}).setdefault(name, []).append(str(error))
                time.sleep(1)
result["names"] = names
if names["pypi.org"] != "resolved":
    result["resolver"] = [
        line.strip() for line in open("/etc/resolv.conf") if line.strip()[:1] not in ("", "#")
    ]
print(json.dumps(result))
"""


class Stack:
    def __init__(self, compose_file: str, project: str, egress_image: str | None):
        self.files = ["-f", compose_file]
        self.project = project
        self.scratch = Path(tempfile.mkdtemp(prefix="coding-network-"))
        override = self.scratch / "egress.override.yml"
        lines = [
            "services:",
            f"  {EGRESS}:",
            "    environment:",
            "      - CODING_EGRESS_ENABLED=true",
        ]
        if egress_image:
            source = (Path.cwd() / "src").resolve()
            lines += [
                f"    image: {egress_image}",
                "    build: !reset null",
                "    pull_policy: never",
                "    working_dir: /egress",
                "    volumes:",
                f"      - {source}:/egress/src:ro",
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

    def logs(self) -> str:
        return self.compose(
            "logs", "--no-color", "--no-log-prefix", EGRESS, check=False
        ).stdout

    def close(self) -> None:
        self.compose("rm", "--stop", "--force", EGRESS, check=False)
        for volume in ("coding_egress", "coding_egress_control", "coding_egress_ca"):
            subprocess.run(
                ["docker", "volume", "rm", "--force", f"{self.project}_{volume}"],
                capture_output=True,
            )


def host(arguments: argparse.Namespace) -> int:
    stack = Stack(arguments.file, arguments.project_name, arguments.egress_image)
    failures: list[str] = []

    def verdict(name: str, good: bool, detail: object = "") -> None:
        print(
            ("ok   " if good else "FAIL ") + name + (f": {detail}" if not good else "")
        )
        if not good:
            failures.append(name)

    try:
        stack.compose("up", "--detach", "--no-deps", EGRESS)
        deadline = time.monotonic() + 90
        while READY not in stack.logs():
            state = stack.compose("ps", "--all", "--format", "json", EGRESS).stdout
            if '"exited"' in state or time.monotonic() > deadline:
                print(stack.logs())
                raise SystemExit("the egress proxy did not start")
            time.sleep(1)
        print("the egress proxy is ready")

        core = stack.compose(
            "exec",
            "-T",
            EGRESS,
            "python",
            "-c",
            CORE_SIDE,
            OWNER,
            json.dumps(HOSTS),
            json.dumps(ONLINE),
            check=False,
        )
        sockets = (
            json.loads(core.stdout.strip().splitlines()[-1])
            if core.returncode == 0 and core.stdout.strip()
            else {}
        )
        verdict(
            "Core opens the attempts' sockets on the proxy's control socket for Core",
            sorted(sockets) == sorted(ONLINE) and all(sockets.values()),
            (core.stdout + core.stderr).strip(),
        )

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
            "--env",
            f"{SOCKETS_VARIABLE}={json.dumps(sockets)}",
            "--entrypoint",
            "python",
            SANDBOX,
            "tests/sandbox_isolation/coding_network.py",
            "inside",
            check=False,
        )
        print(inner.stdout + inner.stderr)
        verdict(
            "the sessions' checks inside the sandbox container", inner.returncode == 0
        )

        side = stack.compose(
            "exec", "-T", EGRESS, "python", "-c", PROXY_SIDE, check=False
        )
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
            "it resolves public names and none of the stack's",
            names.get("pypi.org") == "resolved"
            and all(
                str(names.get(name)).startswith("unresolved")
                for name in ("api", "sandbox", "db", "redis")
            ),
            names,
        )
        container = stack.compose("ps", "--quiet", EGRESS).stdout.split()[0]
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
            sorted(networks) == [f"{stack.project}_{EGRESS_NETWORK}"],
            sorted(networks),
        )

        log = stack.logs()
        requests = []
        for line in log.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(record, dict)
                and record.get("event") == "coding_egress_request"
            ):
                requests.append(record)
        hosts = {record.get("host") for record in requests}
        verdict(
            "its log has a line for each request, with the host",
            {"pypi.org", "files.pythonhosted.org", "github.com", "example.com"}
            <= hosts,
            sorted(map(str, hosts)),
        )
        leaked = [
            text
            for text in (
                CANARY,
                "/simple",
                "Hello-World",
                "six-1.17.0",
                "service=git",
                "Bearer",
            )
            if text in log
        ]
        verdict(
            "no log line holds a path, a query or a header's value", not leaked, leaked
        )
    finally:
        stack.close()
    print(f"{len(failures)} failed" if failures else "every check passed")
    return 1 if failures else 0


def main() -> int:
    if sys.argv[1:] == ["inside"]:
        return inside()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", default="docker-compose.dev.example.yml")
    parser.add_argument(
        "--project-name", default=os.environ.get("COMPOSE_PROJECT_NAME") or "codingnet"
    )
    parser.add_argument(
        "--egress-image",
        help="an image to run the proxy from instead of the API image (with the source mounted)",
    )
    return host(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
