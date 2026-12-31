"""gVisor (``runsc``) runtime: one user-space kernel per execution.

Each execution gets its own sentry, and so does each computer shell session.
The code sees a minimal read-only root filesystem, the interpreter's read-only
files, its own workspace and a private ``/tmp``. There is no network
(``--network=none``), no host ``/proc``, no other tenant's files and no
service credentials. System calls are served by the sentry, not the host
kernel.

The module has two layers. The builders (``build_oci_spec``,
``runsc_command``, ``guest_environment``, ``create_rootfs``) are pure and are
unit tested without gVisor. ``GVisorRuntime`` starts ``runsc run`` and is
covered by the real-runtime isolation suite in ``tests/sandbox-isolation``.

Privileges: the runtime runs rootless (``--rootless``) when the service is not
root, which is how the sandbox container runs. The guest process is uid 0 with
an empty capability set and ``noNewPrivileges``; in rootless mode that uid is
the service's own uid on the host, so the guest owns nothing else.

Bandit notes accepted here: subprocess calls (B404, B603) pass argument lists
built in this module and never a shell; ``/tmp``, ``/dev/shm`` and the passwd
text (B108, B105) are guest paths and guest file contents, not host temporary
files or credentials.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import socket
import stat
import subprocess  # nosec B404
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .base import (
    EGRESS_GUEST_PATH,
    GIT_GUEST_PATH,
    HOSTS_GUEST_PATH,
    SHELL_COMMAND,
    Launched,
    LaunchRequest,
    SandboxRuntime,
    SessionLaunchRequest,
)
from .policy import (
    IsolationConfigError,
    IsolationUnavailable,
    ResourceLimits,
    address_space_bytes,
)
from .watchdog import first_to_go
from .workspace import remove_tree

PLATFORMS = ("systrap", "ptrace", "kvm")
GUEST_WORKSPACE = "/workspace"
GUEST_TMP = "/tmp"  # nosec B108
#: The namespaces of every guest, an execution's or a coding session's: its own network
#: namespace with no interface but loopback (and ``--network=none`` on the command line).
GUEST_NAMESPACES = ("pid", "ipc", "uts", "mount", "network")
DEFAULT_TMP_BYTES = 256 * 1024 * 1024
SHM_BYTES = 64 * 1024 * 1024
#: The longest line a coding session's first process may write (an editor result).
SESSION_LINE_BYTES = 16 * 1024 * 1024
SKELETON_VERSION = 1

#: Host paths that must never be mounted into the guest, whatever the
#: operator configures: they hold other tenants' data, credentials or the
#: service itself.
FORBIDDEN_RO_ROOTS = (
    "/",
    "/app",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/proc",
    "/root",
    "/run",
    "/srv",
    "/sys",
    "/tmp",  # nosec B108
    "/var",
    "/workspace",
)

_GUEST_ENV_PASSTHROUGH = frozenset({"PATH", "LANG", "LD_LIBRARY_PATH", "VIRTUAL_ENV"})
_DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"

_PASSWD = (  # nosec B105
    "root:x:0:0:root:/workspace:/bin/sh\n"
    "nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n"
)
_GROUP = "root:x:0:\nnogroup:x:65534:\n"
_HOSTS = "127.0.0.1 localhost\n::1 localhost ip6-localhost ip6-loopback\n"
_NSSWITCH = "passwd: files\ngroup: files\nhosts: files\n"

SELFTEST_SCRIPT = """\
import json, os, socket
result = {{}}
result["host_file_visible"] = os.path.exists({canary!r})
sock = socket.socket()
sock.settimeout(2)
try:
    sock.connect(("127.0.0.1", {port}))
    result["host_listener_reachable"] = True
except OSError:
    result["host_listener_reachable"] = False
result["secret_in_environment"] = any("SBX_SECRET" in key for key in os.environ)
result["pids"] = len([p for p in os.listdir("/proc") if p.isdigit()])
print(json.dumps(result))
"""


@dataclass(frozen=True)
class Bind:
    """A read-only host path made visible at the same path in the guest."""

    path: str
    kind: str  # "dir" or "file"


@dataclass(frozen=True)
class GVisorSettings:
    runsc: str = "runsc"
    platform: str = "systrap"
    state_dir: str = ""
    use_cgroups: bool = False
    extra_ro_paths: tuple[str, ...] = ()
    pythonpath: str | None = None
    #: A directory for runsc's own debug logs. Empty (the default) writes none: the logs are
    #: large and belong to a diagnosis, which the doctor's --debug starts and stops.
    debug_log: str = ""


def default_state_dir() -> str:
    return os.path.join(tempfile.gettempdir(), f"sandbox-gvisor-{os.geteuid()}")


def validate_ro_path(path: str, *, strict: bool = True) -> str:
    """Reject a read-only mount that would expose the service or other tenants.

    ``strict`` (operator supplied paths) also refuses anything below a
    forbidden root. The interpreter's own prefix is checked without it, since
    a virtualenv may legitimately live under /home or /opt.
    """
    if not os.path.isabs(path):
        raise IsolationConfigError("gVisor read-only paths must be absolute.")
    normal = os.path.normpath(path)
    real = os.path.realpath(normal)
    for candidate in {normal, real}:
        for forbidden in FORBIDDEN_RO_ROOTS:
            below = forbidden != "/" and candidate.startswith(forbidden + "/")
            if candidate == forbidden or (strict and below):
                raise IsolationConfigError(
                    f"gVisor read-only path {path!r} may not expose {forbidden}."
                )
    if not os.path.exists(normal):
        raise IsolationConfigError(f"gVisor read-only path {path!r} does not exist.")
    return normal


def gvisor_settings_from_env(environ: Mapping[str, str]) -> GVisorSettings:
    platform = (environ.get("SANDBOX_GVISOR_PLATFORM") or "systrap").strip().lower()
    if platform not in PLATFORMS:
        raise IsolationConfigError(
            "SANDBOX_GVISOR_PLATFORM must be one of: " + ", ".join(PLATFORMS) + "."
        )
    extras = tuple(
        validate_ro_path(item)
        for item in (environ.get("SANDBOX_GVISOR_RO_PATHS") or "").split(":")
        if item.strip()
    )
    debug_log = (environ.get("SANDBOX_GVISOR_DEBUG_LOG") or "").strip()
    if debug_log and not os.path.isabs(debug_log):
        raise IsolationConfigError(
            "SANDBOX_GVISOR_DEBUG_LOG must be an absolute directory path."
        )
    return GVisorSettings(
        runsc=(environ.get("SANDBOX_GVISOR_RUNSC") or "runsc").strip(),
        platform=platform,
        state_dir=(environ.get("SANDBOX_GVISOR_STATE_DIR") or default_state_dir()),
        use_cgroups=(environ.get("SANDBOX_GVISOR_CGROUPS") or "").lower() == "true",
        extra_ro_paths=extras,
        pythonpath=environ.get("SANDBOX_GVISOR_PYTHONPATH") or None,
        debug_log=debug_log,
    )


# ───────────────────────────── pure builders ─────────────────────────────


def guest_environment(
    host_env: Mapping[str, str], *, pythonpath: str | None = None
) -> dict[str, str]:
    """Environment of the guest process: an allowlist, never the host's."""
    env = {
        key: value
        for key, value in host_env.items()
        if key in _GUEST_ENV_PASSTHROUGH or key.startswith("LC_")
    }
    env.setdefault("PATH", _DEFAULT_PATH)
    env.update(
        HOME=GUEST_WORKSPACE,
        PWD=GUEST_WORKSPACE,
        TMPDIR=GUEST_TMP,
        MPLCONFIGDIR=f"{GUEST_TMP}/matplotlib",
        PYTHONDONTWRITEBYTECODE="1",
    )
    if pythonpath:
        env["PYTHONPATH"] = pythonpath
    return env


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def find_python(env: Mapping[str, str]) -> str:
    path = env.get("PATH") or _DEFAULT_PATH
    found = shutil.which("python3", path=path)
    if found is None:
        raise IsolationUnavailable("python3 is not on the sandbox PATH.")
    return found


def interpreter_roots(python: str, env: Mapping[str, str]) -> list[str]:
    """Extra read-only roots the interpreter needs outside ``/usr``.

    A virtualenv is found by its ``pyvenv.cfg`` next to the executable as
    invoked (not as resolved), the same way Python itself finds it.
    """
    candidates: list[str] = []
    bin_dir = os.path.dirname(python)
    prefix = os.path.dirname(bin_dir)
    if os.path.exists(os.path.join(bin_dir, "pyvenv.cfg")) or os.path.exists(
        os.path.join(prefix, "pyvenv.cfg")
    ):
        candidates.append(prefix)
    # The standard library lives next to the interpreter it was built with,
    # which for a virtualenv is the base installation the executable links to.
    real = os.path.realpath(python)
    candidates.append(os.path.dirname(os.path.dirname(real)))
    if env.get("VIRTUAL_ENV"):
        candidates.append(env["VIRTUAL_ENV"])
    roots: list[str] = []
    for candidate in candidates:
        candidate = os.path.normpath(candidate)
        if candidate and not _under(candidate, "/usr") and candidate not in roots:
            roots.append(validate_ro_path(candidate, strict=False))
    return roots


def read_only_binds(
    settings: GVisorSettings, python: str, env: Mapping[str, str], host_root: str = "/"
) -> list[Bind]:
    """Everything visible in the guest apart from /proc, /dev, /tmp and the workspace."""
    binds = [Bind("/usr", "dir")]
    for link in ("bin", "sbin", "lib", "lib64"):
        path = os.path.join(host_root, link)
        if os.path.isdir(path) and not os.path.islink(path):
            binds.append(Bind(f"/{link}", "dir"))
    for path, kind in (("/etc/fonts", "dir"), ("/etc/ld.so.cache", "file")):
        if os.path.exists(os.path.join(host_root, path.lstrip("/"))):
            binds.append(Bind(path, kind))
    for root in interpreter_roots(python, env):
        binds.append(Bind(root, "dir"))
    for root in settings.extra_ro_paths:
        binds.append(Bind(root, "dir" if os.path.isdir(root) else "file"))
    seen: set[str] = set()
    unique = []
    for bind in binds:
        if bind.path not in seen:
            seen.add(bind.path)
            unique.append(bind)
    return unique


def guest_mounts(limits: ResourceLimits) -> list[dict[str, Any]]:
    """What every guest has of its own and never shares with the host: ``/proc``, ``/dev``,
    ``/dev/shm`` and a private ``/tmp`` of bounded size (an execution's and a session's).
    """
    tmp_bytes = limits.tmp_bytes if limits.tmp_bytes is not None else DEFAULT_TMP_BYTES
    return [
        {"destination": "/proc", "type": "proc", "source": "proc"},
        {
            "destination": "/dev",
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "mode=755"],
        },
        {
            "destination": "/dev/shm",  # nosec B108
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "nodev", "noexec", f"size={SHM_BYTES}", "mode=1777"],
        },
        {
            "destination": GUEST_TMP,
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "nodev", f"size={tmp_bytes}", "mode=1777"],
        },
    ]


def guest_rlimits(
    limits: ResourceLimits, *extra: tuple[str, int | None]
) -> list[dict[str, Any]]:
    """No core dumps, and the limits of every guest process (``extra`` adds an execution's)."""
    rlimits = [{"type": "RLIMIT_CORE", "hard": 0, "soft": 0}]
    for rlimit, value in (
        ("RLIMIT_NOFILE", limits.open_files),
        ("RLIMIT_NPROC", limits.processes),
        ("RLIMIT_FSIZE", limits.file_size_bytes),
        *extra,
    ):
        if value is not None:
            rlimits.append({"type": rlimit, "hard": value, "soft": value})
    return rlimits


def guest_process(
    *,
    args: Sequence[str],
    env: Mapping[str, str],
    cwd: str,
    rlimits: list[dict[str, Any]],
) -> dict[str, Any]:
    """The guest's first process: root of its own user namespace, with no capability and
    no way to gain a privilege."""
    return {
        "terminal": False,
        "user": {"uid": 0, "gid": 0},
        "args": list(args),
        "env": [f"{key}={value}" for key, value in env.items()],
        "cwd": cwd,
        "rlimits": rlimits,
        "noNewPrivileges": True,
        "capabilities": {
            kind: []
            for kind in (
                "bounding",
                "effective",
                "inheritable",
                "permitted",
                "ambient",
            )
        },
    }


def build_oci_spec(
    *,
    rootfs: str,
    workspace: str,
    script_name: str,
    python: str,
    guest_env: Mapping[str, str],
    limits: ResourceLimits,
    binds: Sequence[Bind],
    use_cgroups: bool = False,
    command: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The OCI runtime spec for one execution. Pure: no filesystem access.

    The guest runs ``python -u <script>`` from the workspace, or ``command``
    when one is given (the computer shell), with its errors on its output.
    """
    read_only = ["rbind", "ro", "nosuid", "nodev"]
    mounts = guest_mounts(limits)
    for bind in binds:
        mounts.append(
            {
                "destination": bind.path,
                "type": "bind",
                "source": bind.path,
                "options": list(read_only),
            }
        )
    mounts.append(
        {
            "destination": GUEST_WORKSPACE,
            "type": "bind",
            "source": workspace,
            "options": ["rbind", "rw", "nosuid", "nodev"],
        }
    )

    rlimits = guest_rlimits(
        limits,
        ("RLIMIT_CPU", limits.cpu_seconds),
        ("RLIMIT_AS", address_space_bytes(limits)),
    )

    linux: dict[str, Any] = {
        "namespaces": [{"type": kind} for kind in GUEST_NAMESPACES]
    }
    if use_cgroups and limits.memory_bytes is not None:
        # A hard backstop above the watchdog's soft limit; the sentry itself
        # needs headroom. Only honoured when the host delegates a cgroup.
        ceiling = limits.memory_bytes + limits.memory_bytes // 4
        linux["resources"] = {"memory": {"limit": ceiling, "swap": ceiling}}

    if command is None:
        command = [python, "-u", f"{GUEST_WORKSPACE}/{script_name}"]

    return {
        "ociVersion": "1.0.0",
        "process": guest_process(
            args=["/bin/sh", "-c", 'exec "$@" 2>&1', "sh", *command],
            env=guest_env,
            cwd=GUEST_WORKSPACE,
            rlimits=rlimits,
        ),
        "root": {"path": rootfs, "readonly": True},
        "hostname": "sandbox",
        "mounts": mounts,
        "linux": linux,
    }


def build_session_spec(
    *,
    request: SessionLaunchRequest,
    use_cgroups: bool = False,
) -> dict[str, Any]:
    """The OCI runtime spec of a coding session (spec 016). Pure: no filesystem access.

    The root is the environment's prepared root, read-only; the guest sees it, its workspace
    (read-only in plan mode), a private ``/tmp`` and its own ``/proc`` and ``/dev``, and
    nothing else of the host. No capability, no new privilege and, with ``--network=none``
    on the command line, no network.
    """
    limits = request.limits
    mounts = guest_mounts(limits)
    mounts.append(
        {
            "destination": request.workspace_path,
            "type": "bind",
            "source": request.workspace,
            "options": [
                "rbind",
                "ro" if request.read_only else "rw",
                "nosuid",
                "nodev",
            ],
        }
    )
    if request.start_dir is not None:
        # What the workspace was at the start of its thread: the session can read it and
        # nothing in it can change it (INV-COD-42).
        mounts.append(
            {
                "destination": request.start_path,
                "type": "bind",
                "source": request.start_dir,
                "options": ["rbind", "ro", "nosuid", "nodev"],
            }
        )
    if request.hosts is not None:
        mounts.append(
            {
                "destination": HOSTS_GUEST_PATH,
                "type": "bind",
                "source": request.hosts,
                "options": ["rbind", "ro", "nosuid", "nodev", "noexec"],
            }
        )
    if request.egress_dir is not None:
        # A session with network (phase 2b): its own socket and the CA's certificate, alone
        # and read-only; runsc gets --host-uds=open for this session only (runsc_command).
        mounts.append(
            {
                "destination": EGRESS_GUEST_PATH,
                "type": "bind",
                "source": request.egress_dir,
                "options": ["rbind", "ro", "nosuid", "nodev", "noexec"],
            }
        )
    if request.git_dir is not None:
        # A session with git (phase 2c): its own socket of the git proxy, alone and
        # read-only; runsc gets --host-uds=open for this session only (runsc_command).
        mounts.append(
            {
                "destination": GIT_GUEST_PATH,
                "type": "bind",
                "source": request.git_dir,
                "options": ["rbind", "ro", "nosuid", "nodev", "noexec"],
            }
        )
    linux: dict[str, Any] = {
        "namespaces": [{"type": kind} for kind in GUEST_NAMESPACES]
    }
    if use_cgroups:
        resources: dict[str, Any] = {}
        if limits.memory_bytes is not None:
            ceiling = limits.memory_bytes + limits.memory_bytes // 4
            resources["memory"] = {"limit": ceiling, "swap": ceiling}
        if request.cpus:
            resources["cpu"] = {"quota": 100_000 * request.cpus, "period": 100_000}
        if limits.processes is not None:
            resources["pids"] = {"limit": limits.processes}
        if resources:
            linux["resources"] = resources
    return {
        "ociVersion": "1.0.0",
        "process": guest_process(
            args=request.command,
            env=request.env,
            cwd=request.workspace_path,
            rlimits=guest_rlimits(limits),
        ),
        "root": {"path": request.root, "readonly": True},
        "hostname": "sandbox",
        "mounts": mounts,
        "linux": linux,
    }


def runsc_command(
    settings: GVisorSettings,
    *,
    bundle: str,
    container_id: str,
    rootless: bool,
    action: str = "run",
    host_uds: bool = False,
) -> list[str]:
    command = [
        settings.runsc,
        "--root",
        os.path.join(settings.state_dir, "runsc"),
        "--network=none",
        f"--platform={settings.platform}",
        "--overlay2=none",
        "--host-settings=ignore",
    ]
    if host_uds:
        # Only a coding session with network or git: the guest may connect to a host socket
        # that is mounted into it, and its mounts hold only its own (INV-COD-14, INV-COD-19).
        # It keeps --network=none: no interface but loopback, no resolver.
        command.append("--host-uds=open")
    if settings.debug_log:
        command += ["--debug", f"--debug-log={settings.debug_log.rstrip('/')}/"]
    if not settings.use_cgroups:
        command.append("--ignore-cgroups")
    if rootless:
        command.append("--rootless")
    if action == "delete":
        return command + ["delete", "--force", container_id]
    return command + ["run", "--bundle", bundle, container_id]


def host_environment(settings: GVisorSettings) -> dict[str, str]:
    """Environment of ``runsc`` itself: no service credentials."""
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": settings.state_dir,
        "TMPDIR": os.path.join(settings.state_dir, "tmp"),
    }


def rootfs_fingerprint(binds: Sequence[Bind], links: Mapping[str, str]) -> str:
    payload = json.dumps(
        {
            "version": SKELETON_VERSION,
            "binds": sorted((b.path, b.kind) for b in binds),
            "links": sorted(links.items()),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def usr_links(host_root: str = "/") -> dict[str, str]:
    """Top level symlinks (``/bin`` to ``usr/bin``) that the guest recreates."""
    links = {}
    for name in ("bin", "sbin", "lib", "lib64"):
        path = os.path.join(host_root, name)
        if os.path.islink(path):
            links[name] = os.readlink(path)
    return links


def create_rootfs(path: str, binds: Sequence[Bind], links: Mapping[str, str]) -> None:
    """Build the skeleton root: mount points and four tiny files, no host data."""
    for directory in ("proc", "sys", "dev", "tmp", "workspace", "etc", "usr", "run"):
        os.makedirs(os.path.join(path, directory), exist_ok=True)
    for name, target in links.items():
        os.symlink(target, os.path.join(path, name))
    for name, body in (
        ("passwd", _PASSWD),
        ("group", _GROUP),
        ("hosts", _HOSTS),
        ("nsswitch.conf", _NSSWITCH),
    ):
        with open(os.path.join(path, "etc", name), "w", encoding="ascii") as handle:
            handle.write(body)
    for bind in binds:
        target = os.path.join(path, bind.path.lstrip("/"))
        if bind.kind == "dir":
            os.makedirs(target, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            open(target, "a").close()


def ensure_rootfs(state_dir: str, binds: Sequence[Bind], host_root: str = "/") -> str:
    """Return the shared, read-only skeleton for this set of mounts."""
    links = usr_links(host_root)
    final = os.path.join(state_dir, "rootfs", rootfs_fingerprint(binds, links))
    marker = final + ".complete"
    if os.path.isfile(marker) and os.path.isdir(final):
        return final
    os.makedirs(os.path.join(state_dir, "rootfs"), mode=0o700, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".build-", dir=os.path.join(state_dir, "rootfs"))
    try:
        create_rootfs(staging, binds, links)
        try:
            os.rename(staging, final)
        except OSError:
            if not os.path.isdir(final):
                raise
        with open(marker, "w") as handle:
            handle.write(str(SKELETON_VERSION))
    finally:
        if os.path.exists(staging):
            remove_tree(staging)
    return final


def prepare_state_dir(state_dir: str) -> None:
    """Create the private state directory; refuse one that is not ours."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    info = os.lstat(state_dir)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise IsolationUnavailable(
            "The gVisor state directory must be a private directory owned by "
            "the service user."
        )
    for sub in ("runsc", "bundles", "tmp", "rootfs"):
        os.makedirs(os.path.join(state_dir, sub), mode=0o700, exist_ok=True)


def prepare_debug_log(settings: GVisorSettings) -> None:
    """Create the directory for runsc's debug logs, when a diagnosis asked for them."""
    if settings.debug_log:
        os.makedirs(settings.debug_log, mode=0o700, exist_ok=True)


# ─────────────────────────────── the runtime ───────────────────────────────


def _tail(path: str, limit: int = 600) -> str:
    try:
        with open(path, "rb") as handle:
            data = handle.read()[-limit:]
        return data.decode(errors="replace").strip()
    except OSError:
        return ""


class GVisorRuntime(SandboxRuntime):
    name = "gvisor"
    isolating = True
    tenant_isolated = True
    host_isolated = True

    def __init__(self, limits: ResourceLimits, settings: GVisorSettings | None = None):
        super().__init__(limits)
        self.settings = settings or GVisorSettings(state_dir=default_state_dir())
        if not self.settings.state_dir:
            self.settings = GVisorSettings(
                **{**self.settings.__dict__, "state_dir": default_state_dir()}
            )

    # -- preparation (synchronous, a few file operations) --

    def _rootless(self) -> bool:
        return os.geteuid() != 0

    def _command(self, **kwargs: Any) -> list[str]:
        """The runsc command line, started by the path that the start-up check found.

        A bare name is looked up on the PATH of this process, as ``preflight`` does,
        and then used as a path: runsc itself is started with a small environment of
        its own (``host_environment``), whose PATH would not find a binary that lives
        anywhere else.
        """
        command = runsc_command(self.settings, rootless=self._rootless(), **kwargs)
        command[0] = shutil.which(self.settings.runsc) or self.settings.runsc
        return command

    def _prepare(self, request: LaunchRequest) -> tuple[str, str, list[str]]:
        settings = self.settings
        prepare_state_dir(settings.state_dir)
        prepare_debug_log(settings)
        python = find_python(request.env)
        binds = read_only_binds(settings, python, request.env)
        rootfs = ensure_rootfs(settings.state_dir, binds)
        workspace = os.path.realpath(request.workspace)
        if request.shell:
            script_name, guest_command = "", list(SHELL_COMMAND)
        else:
            script = os.path.realpath(request.script)
            if os.path.dirname(script) != workspace:
                raise IsolationUnavailable("The script must be inside the workspace.")
            script_name, guest_command = os.path.basename(script), None
        return self._bundle(
            "sbx-",
            lambda: build_oci_spec(
                rootfs=rootfs,
                workspace=workspace,
                script_name=script_name,
                python=python,
                guest_env=guest_environment(
                    request.env, pythonpath=settings.pythonpath
                ),
                limits=request.limits,
                binds=binds,
                use_cgroups=settings.use_cgroups,
                command=guest_command,
            ),
        )

    def _bundle(
        self,
        prefix: str,
        build: Callable[[], dict[str, Any]],
        *,
        host_uds: bool = False,
    ) -> tuple[str, str, list[str]]:
        """A private bundle holding the spec that ``build`` returns, and its runsc command."""
        container_id = prefix + secrets.token_hex(8)
        bundle = os.path.join(self.settings.state_dir, "bundles", container_id)
        os.makedirs(bundle, mode=0o700)
        try:
            spec = build()
            # For the host's processes that hold the guest: they go before the service does.
            spec["process"]["oomScoreAdj"] = first_to_go()
            config = os.path.join(bundle, "config.json")
            descriptor = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                json.dump(spec, handle)
        except BaseException:
            remove_tree(bundle)
            raise
        command = self._command(
            bundle=bundle, container_id=container_id, host_uds=host_uds
        )
        return container_id, bundle, command

    async def _delete(self, container_id: str) -> None:
        command = self._command(bundle="", container_id=container_id, action="delete")
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=host_environment(self.settings),
                start_new_session=True,
            )
            await asyncio.wait_for(process.wait(), timeout=15)
        except (OSError, asyncio.TimeoutError):
            pass

    async def launch(self, request: LaunchRequest) -> Launched:
        prepared = await asyncio.get_running_loop().run_in_executor(
            None, self._prepare, request
        )
        # runsc hands its standard input to the guest: the shell's commands.
        return await self._start(
            prepared,
            stdin=(
                asyncio.subprocess.PIPE if request.shell else asyncio.subprocess.DEVNULL
            ),
        )

    async def _start(
        self,
        prepared: tuple[str, str, list[str]],
        *,
        stdin: int,
        **options: Any,
    ) -> Launched:
        """Start runsc on a prepared bundle; ``cleanup`` deletes the container and bundle."""
        container_id, bundle, command = prepared
        stderr_path = os.path.join(bundle, "runsc.stderr")
        try:
            with open(stderr_path, "wb") as stderr_file:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdin=stdin,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=stderr_file,
                    cwd=bundle,
                    env=host_environment(self.settings),
                    start_new_session=True,
                    **options,
                )
        except BaseException:
            remove_tree(bundle)
            raise

        async def cleanup() -> None:
            await self._delete(container_id)
            remove_tree(bundle)

        return Launched(
            process=process,
            runtime=self.name,
            cleanup=cleanup,
            accounting_pid=process.pid,
            notes={
                "container_id": container_id,
                "runsc_stderr": lambda: _tail(stderr_path),
            },
        )

    def _prepare_session(
        self, request: SessionLaunchRequest
    ) -> tuple[str, str, list[str]]:
        settings = self.settings
        prepare_state_dir(settings.state_dir)
        prepare_debug_log(settings)
        return self._bundle(
            "cod-",
            lambda: build_session_spec(
                request=SessionLaunchRequest(
                    root=os.path.realpath(request.root),
                    workspace=os.path.realpath(request.workspace),
                    workspace_path=request.workspace_path,
                    read_only=request.read_only,
                    command=tuple(request.command),
                    env=dict(request.env),
                    limits=request.limits,
                    cpus=request.cpus,
                    egress_dir=(
                        os.path.realpath(request.egress_dir)
                        if request.egress_dir is not None
                        else None
                    ),
                    git_dir=(
                        os.path.realpath(request.git_dir)
                        if request.git_dir is not None
                        else None
                    ),
                    start_dir=(
                        os.path.realpath(request.start_dir)
                        if request.start_dir is not None
                        else None
                    ),
                    start_path=request.start_path,
                    hosts=request.hosts,
                ),
                use_cgroups=settings.use_cgroups,
            ),
            host_uds=request.egress_dir is not None or request.git_dir is not None,
        )

    async def launch_session(self, request: SessionLaunchRequest) -> Launched:
        """Start a coding session: the sentry lives until the session is closed."""
        prepared = await asyncio.get_running_loop().run_in_executor(
            None, self._prepare_session, request
        )
        return await self._start(
            prepared, stdin=asyncio.subprocess.PIPE, limit=SESSION_LINE_BYTES
        )

    # -- startup check --

    def preflight(self, selftest: bool = True) -> dict[str, Any]:
        settings = self.settings
        binary = shutil.which(settings.runsc)
        if binary is None:
            raise IsolationUnavailable(f"{settings.runsc!r} (runsc) was not found.")
        try:
            version = subprocess.run(  # nosec B603
                [binary, "--version"], capture_output=True, text=True, timeout=15
            ).stdout.splitlines()
        except (OSError, subprocess.TimeoutExpired) as error:
            raise IsolationUnavailable(f"runsc did not answer: {error}") from error
        report: dict[str, Any] = {
            "runtime": self.name,
            "runsc": binary,
            "version": version[0] if version else "unknown",
            "platform": settings.platform,
            "rootless": self._rootless(),
            "cgroups": settings.use_cgroups,
            "state_dir": settings.state_dir,
        }
        if selftest:
            report["selftest"] = self._selftest()
        return report

    def _selftest(self) -> dict[str, Any]:
        """Start one sandbox and prove it is closed. Fail rather than serve open."""
        settings = self.settings
        prepare_state_dir(settings.state_dir)
        prepare_debug_log(settings)
        host_secret = "SBX_SECRET_" + secrets.token_hex(4)
        with tempfile.TemporaryDirectory(
            prefix="selftest-", dir=os.path.join(settings.state_dir, "tmp")
        ) as scratch:
            workspace = os.path.join(scratch, "workspace")
            os.mkdir(workspace, 0o700)
            canary = os.path.join(scratch, "host-canary")
            open(canary, "w").close()
            script = os.path.join(workspace, "selftest.py")
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                port = listener.getsockname()[1]
                with open(script, "w") as handle:
                    handle.write(SELFTEST_SCRIPT.format(canary=canary, port=port))
                container_id, bundle, command = self._prepare(
                    LaunchRequest(
                        workspace=workspace,
                        script=script,
                        env={"PATH": os.environ.get("PATH", _DEFAULT_PATH)},
                        limits=self.limits,
                    )
                )
                # The secret is in the host environment of runsc only.
                host_env = {**host_environment(settings), host_secret: "x"}
                started = time.monotonic()
                try:
                    result = subprocess.run(  # nosec B603
                        command,
                        capture_output=True,
                        text=True,
                        timeout=60,
                        env=host_env,
                        stdin=subprocess.DEVNULL,
                        cwd=bundle,
                    )
                except subprocess.TimeoutExpired as error:
                    raise IsolationUnavailable("gVisor self-test timed out.") from error
                except OSError as error:
                    raise IsolationUnavailable(
                        f"runsc could not be started: {error}"
                    ) from error
                finally:
                    try:
                        subprocess.run(  # nosec B603
                            self._command(
                                bundle=bundle,
                                container_id=container_id,
                                action="delete",
                            ),
                            capture_output=True,
                            timeout=30,
                            env=host_environment(settings),
                        )
                    except (OSError, subprocess.TimeoutExpired):
                        pass  # best effort: the bundle is removed either way
                    remove_tree(bundle)
                elapsed = time.monotonic() - started
        if result.returncode != 0:
            tail = (result.stderr or result.stdout).strip().splitlines()
            raise IsolationUnavailable(
                "gVisor could not start a sandbox: "
                + (tail[-1][:300] if tail else f"exit status {result.returncode}")
            )
        try:
            findings = json.loads(result.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError) as error:
            raise IsolationUnavailable("gVisor self-test gave no result.") from error
        failures = [
            name
            for name in (
                "host_file_visible",
                "host_listener_reachable",
                "secret_in_environment",
            )
            if findings.get(name) is not False
        ]
        if failures:
            raise IsolationUnavailable(
                "gVisor self-test found the sandbox open: " + ", ".join(failures)
            )
        findings["seconds"] = round(elapsed, 3)
        return findings
