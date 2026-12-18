"""The two runtimes that do not separate tenants: no isolation, and Firejail.

They are kept for local development and are selectable only with the explicit
acknowledgement in ``selection`` (``SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE``).
``none`` runs code with the sandbox service's own privileges and is not
isolation. ``firejail`` applies a seccomp filter, drops capabilities and denies
the network, but runs every tenant as the service user over the host's
filesystem view (GAP-22, GAP-23). Both start from the same hardened limits as
gVisor (GAP-24); each enforces what it can and the start-up check lists what it
cannot.

Every subprocess call here passes a fixed argument list and never a shell, so
the bandit notes (B404, B603) on them are accepted.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess  # nosec B404
import tempfile
from typing import Sequence

from .base import SHELL_COMMAND, Launched, LaunchRequest, SandboxRuntime
from .policy import IsolationUnavailable, ResourceLimits, address_space_bytes


def python_command(script: str) -> list[str]:
    return ["python3", "-u", script]


def program_command(request: LaunchRequest) -> list[str]:
    """What the runtime starts: the script, or the computer shell."""
    if request.shell:
        return list(SHELL_COMMAND)
    return python_command(request.script)


def firejail_options(workspace: str, limits: ResourceLimits) -> list[str]:
    """The Firejail options, without the program to run.

    ``--net=none`` and the missing ``--env=PYTHONPATH`` are repairs: Firejail
    0.9.72 rejects a bare ``--net`` and a bare ``--env`` ("invalid --net
    command line option", "invalid --env setting"), so the previous argument
    list could not start any code. The environment is filtered by the caller
    and Firejail passes it through unchanged. ``--quiet`` keeps Firejail's own
    banner out of the output stream that the model reads.
    """
    options = [
        "--quiet",
        f"--private={workspace}",
        "--noprofile",
        "--nogroups",
        "--nosound",
        "--notv",
        "--seccomp",
        "--caps.drop=all",
        "--net=none",
    ]
    address_space = address_space_bytes(limits)
    if address_space is not None:
        options.append(f"--rlimit-as={address_space}")
    if limits.cpu_seconds is not None:
        options.append(f"--rlimit-cpu={limits.cpu_seconds}")
    if limits.processes is not None:
        options.append(f"--rlimit-nproc={limits.processes}")
    if limits.file_size_bytes is not None:
        options.append(f"--rlimit-fsize={limits.file_size_bytes}")
    if limits.open_files is not None:
        options.append(f"--rlimit-nofile={limits.open_files}")
    return options


def firejail_argv(
    workspace: str, command: Sequence[str], limits: ResourceLimits
) -> list[str]:
    return ["firejail", *firejail_options(workspace, limits), *command]


async def _spawn(argv: Sequence[str], request: LaunchRequest):
    # Called through the shared asyncio module on purpose: tests replace
    # ``asyncio.create_subprocess_exec`` to inspect the environment.
    return await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if request.shell else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=request.workspace,
        env=dict(request.env),
        start_new_session=True,
    )


class NoIsolationRuntime(SandboxRuntime):
    name = "none"
    isolating = False

    async def launch(self, request: LaunchRequest) -> Launched:
        process = await _spawn(program_command(request), request)
        return Launched(
            process=process,
            runtime=self.name,
            accounting_pid=getattr(process, "pid", None),
        )


class FirejailRuntime(SandboxRuntime):
    name = "firejail"
    isolating = True
    # ``--private=<dir>`` uses the workspace as the home directory and writes
    # the shell skeleton and Firejail's own ``.inputrc`` into it.
    workspace_noise = frozenset({".bashrc", ".inputrc", ".profile", ".bash_logout"})

    def preflight(self) -> dict:
        binary = shutil.which("firejail")
        if binary is None:
            raise IsolationUnavailable("The firejail binary is not installed.")
        version = subprocess.run(  # nosec B603
            [binary, "--version"], capture_output=True, text=True, timeout=10
        ).stdout.splitlines()
        # Run the real option list once. A version that rejects an option
        # (as 0.9.72 rejected the old --net) must fail here, not on a request.
        with tempfile.TemporaryDirectory(prefix="firejail-preflight-") as scratch:
            result = subprocess.run(  # nosec B603
                firejail_argv(scratch, ["true"], self.limits),
                capture_output=True,
                text=True,
                timeout=20,
                cwd=scratch,
            )
        if result.returncode != 0:
            reason = (result.stderr or result.stdout).strip().splitlines()
            raise IsolationUnavailable(
                "Firejail rejected its launch options: "
                + (reason[-1] if reason else f"exit status {result.returncode}")
            )
        return {
            "runtime": self.name,
            "version": version[0] if version else "unknown",
            "binary": binary,
        }

    async def launch(self, request: LaunchRequest) -> Launched:
        argv = firejail_argv(
            request.workspace, program_command(request), request.limits
        )
        process = await _spawn(argv, request)
        return Launched(
            process=process,
            runtime=self.name,
            accounting_pid=getattr(process, "pid", None),
        )
