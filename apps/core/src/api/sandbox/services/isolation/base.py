"""The seam between the execution service and an isolation runtime."""

from __future__ import annotations

import abc
import os
import signal
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping

from .policy import ResourceLimits

#: The program a runtime starts for the computer shell: bash without the files that a login or
#: an interactive shell would read, taking its commands from its standard input.
SHELL_COMMAND = ("/bin/bash", "--noprofile", "--norc")


@dataclass(frozen=True)
class LaunchRequest:
    """Everything a runtime needs to start one untrusted program.

    ``workspace`` is the only host directory the code may write to and
    ``script`` is a file inside it, the Python program to run. With ``shell``
    set there is no script: the runtime starts ``SHELL_COMMAND`` instead, with
    its standard input open for commands (the computer shell), in the same
    sandbox that a script would get. ``env`` is the already filtered
    environment: a runtime never adds service credentials to it.
    """

    workspace: str
    script: str
    env: Mapping[str, str]
    limits: ResourceLimits
    shell: bool = False


@dataclass(frozen=True)
class SessionLaunchRequest:
    """A coding session (spec 016): a long-lived sandbox with an interactive first process.

    ``root`` is a prepared, read-only root filesystem (an environment); ``workspace`` is the
    host directory mounted at ``workspace_path`` in the guest, read-only when ``read_only`` is
    set (plan mode). ``command`` is the guest's first process, which reads its requests on its
    standard input and answers on its standard output. ``env`` is the whole guest environment:
    a runtime adds nothing to it. Closing the session kills every process in it.

    ``egress_dir`` is set only for a session with network (spec 016 phase 2b): the host
    directory that holds the session's own socket of the egress proxy and the CA's
    certificate, mounted alone and read-only at ``EGRESS_GUEST_PATH``. The guest may connect
    to that socket and to no other host socket; without it, a session has no host socket at
    all and no network (INV-COD-14).

    ``git_dir`` is set only for a session with git (spec 016 phase 2c): the host directory that
    holds the session's own socket of the git proxy, mounted alone and read-only at
    ``GIT_GUEST_PATH``, beside the egress socket or without it (INV-COD-19).

    ``start_dir`` is the workspace's baseline, mounted alone and read-only at ``start_path`` in a
    session that can change the workspace: the look at the end of a Run compares the workspace
    with what was there before, running nothing of the project (INV-COD-42).

    ``hosts`` is mounted alone and read-only over the root's ``/etc/hosts``, where that names no
    ``localhost``: a session has no resolver, so nothing else gives that name an address.

    Each mount goes to a folder or file that the root has: one that it lacks would be made in the
    root, which may itself be mounted read-only.
    """

    root: str
    workspace: str
    workspace_path: str
    read_only: bool
    command: tuple[str, ...]
    env: Mapping[str, str]
    limits: ResourceLimits
    cpus: int | None = None
    egress_dir: str | None = None
    git_dir: str | None = None
    start_dir: str | None = None
    start_path: str | None = None
    hosts: str | None = None


#: Where a session with network finds its egress socket and the CA's certificate.
EGRESS_GUEST_PATH = "/run/egress"
#: Where a session with git finds its own socket of the git proxy (phase 2c).
GIT_GUEST_PATH = "/run/git"
#: What gives `localhost` its address in a session.
HOSTS_GUEST_PATH = "/etc/hosts"


@dataclass
class Launched:
    """A running execution.

    ``process`` follows the ``asyncio.subprocess.Process`` interface: merged
    stdout and stderr on ``stdout``, ``wait``, ``kill`` and ``returncode``, and
    for a shell its commands on ``stdin``.
    Killing it ends the whole sandbox. ``cleanup`` must run after the process
    is reaped, whatever the outcome, and removes the runtime's own state.
    """

    process: Any
    runtime: str
    cleanup: Callable[[], Awaitable[None]] | None = None
    #: pid whose process tree is the sandbox, for the memory watchdog.
    accounting_pid: int | None = None
    notes: dict[str, Any] = field(default_factory=dict)


class SandboxRuntime(abc.ABC):
    """One way of running untrusted code. Implementations are stateless."""

    #: Short name used in configuration, logs and the doctor report.
    name: str = ""
    #: Whether the runtime applies any process, filesystem or network boundary.
    isolating: bool = False
    #: Whether one tenant's code is kept from the other tenants' files and from
    #: the scratch space they share. Firejail as used here is not: it shares the
    #: service's uid, /tmp and the workspaces of every tenant.
    tenant_isolated: bool = False
    #: Whether the code is kept from the host: its files, its process table and
    #: the service's own environment. ``none`` runs as the service user and
    #: Firejail as used here shares the host's filesystem view.
    host_isolated: bool = False
    #: Files the runtime itself writes into the workspace. They are not output
    #: of the code, so they are never uploaded as artifacts.
    workspace_noise: frozenset[str] = frozenset()

    def __init__(self, limits: ResourceLimits):
        self.limits = limits

    def preflight(self) -> dict[str, Any]:
        """Return a capability report or raise ``IsolationUnavailable``."""
        return {"runtime": self.name}

    @abc.abstractmethod
    async def launch(self, request: LaunchRequest) -> Launched:
        """Start the script and return immediately."""

    async def launch_session(self, request: SessionLaunchRequest) -> Launched:
        """Start a coding session. Only a runtime that separates tenants and hides the host
        has one (INV-COD-02); every other runtime refuses, and nothing falls back."""
        from .policy import IsolationUnavailable

        raise IsolationUnavailable("This runtime cannot run a coding session.")


def terminate_process(process: Any) -> None:
    """Kill a launched process and everything in its process group.

    Every runtime starts its front-end process in a new session, so the group
    holds the sandbox and any helper it started. Killing the group first means
    nothing outlives the request.
    """
    pid = getattr(process, "pid", None)
    if isinstance(pid, int) and pid > 1:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process.kill()
    except ProcessLookupError:
        pass
