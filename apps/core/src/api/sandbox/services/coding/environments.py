"""The environments of coding sessions (spec 016, contracts/workspace-session.md, section 5).

An environment is a prepared, read-only root filesystem that the operator lists in
``CODING_ENVIRONMENTS``: a JSON object from a name to ``{"root": ..., "workspace_path": ...}``.
Unset, it is the coding toolset that the sandbox image builds (``standard``). Nothing is pulled
when a session starts. Each root is checked when the service starts, and a root that is missing,
that the service could write, that holds a socket file or that lacks what a session needs is
refused, with fixed words, so that no session ever starts in it.

An environment adds no network, no credential and no host path: the guest sees its root
read-only, its workspace, a private ``/tmp`` (which holds ``HOME``) and its own ``/proc``.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from typing import Mapping

from sandbox.services.isolation import HOSTS_GUEST_PATH

from .settings import CodingConfigError

DEFAULT_ENVIRONMENTS = {
    "standard": {
        "root": "/opt/coding-environments/standard",
        "workspace_path": "/workspace",
    }
}
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
GUEST_PATH = re.compile(r"^/[A-Za-z0-9._/-]{1,200}$")
#: Where an environment's interpreter and shell are looked for, inside the root.
PYTHONS = ("/usr/local/bin/python3", "/usr/bin/python3")
SHELLS = ("/bin/bash", "/usr/bin/bash")
#: What a guest needs to find as directories in a read-only root: the mounts go there.
MOUNT_POINTS = ("/proc", "/dev", "/tmp")  # nosec B108 - paths inside the guest
#: Where a session that can change its workspace finds the state that its thread began with: the
#: first of these folders that the root has and that is empty there (INV-COD-42).
START_PLACES = ("/mnt", "/srv", "/media")
#: Our own hosts file. It gives `localhost` one address, 127.0.0.1, so that a server that listens on
#: that name is also found at that number, and the session's own name (`sandbox`) the same.
OUR_HOSTS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "hosts")
#: A bound on the start-up walk, so that a huge root cannot hold the service's start.
WALK_LIMIT = 2_000_000


@dataclass(frozen=True)
class CodingEnvironment:
    name: str
    root: str
    workspace_path: str = "/workspace"
    python: str = ""
    shell: str = ""
    start_path: str = ""
    #: What a session mounts over the root's hosts file: ours where that file names no `localhost`,
    #: as in a root that was exported from an image, and nothing (``""``) where it does. ``None``:
    #: the root has no such file, so nothing can be mounted there.
    hosts: str | None = ""


def parse_environments(environ: Mapping[str, str]) -> dict[str, CodingEnvironment]:
    """The environments that the operator names; none (``{}``) keeps the coding tool off."""
    raw = (environ.get("CODING_ENVIRONMENTS") or "").strip()
    try:
        document = json.loads(raw) if raw else DEFAULT_ENVIRONMENTS
    except ValueError:
        raise CodingConfigError("CODING_ENVIRONMENTS must be a JSON object.") from None
    if not isinstance(document, dict):
        raise CodingConfigError("CODING_ENVIRONMENTS must be a JSON object.")
    found: dict[str, CodingEnvironment] = {}
    for name, entry in document.items():
        if not isinstance(name, str) or not NAME.match(name):
            raise CodingConfigError("CODING_ENVIRONMENTS has a name that is not valid.")
        if not isinstance(entry, dict) or set(entry) - {"root", "workspace_path"}:
            raise CodingConfigError(
                "CODING_ENVIRONMENTS has an entry that is not valid."
            )
        root = entry.get("root")
        workspace_path = entry.get("workspace_path", "/workspace")
        if not isinstance(root, str) or not root.startswith("/"):
            raise CodingConfigError(
                "CODING_ENVIRONMENTS has a root that is not absolute."
            )
        if (
            not isinstance(workspace_path, str)
            or not GUEST_PATH.match(workspace_path)
            or ".." in workspace_path.split("/")
            or workspace_path.rstrip("/")
            in ("", "/proc", "/dev", "/tmp", "/sys")  # nosec B108 - guest paths
        ):
            raise CodingConfigError(
                "CODING_ENVIRONMENTS has a workspace path that is not valid."
            )
        found[name] = CodingEnvironment(
            name=name,
            root=os.path.normpath(root),
            workspace_path=workspace_path.rstrip("/"),
        )
    return found


def _inside(root: str, guest_path: str) -> str:
    return os.path.join(root, guest_path.lstrip("/"))


def _first(root: str, candidates: tuple[str, ...]) -> str:
    for candidate in candidates:
        if os.path.lexists(_inside(root, candidate)):
            return candidate
    return ""


def _empty(root: str, candidates: tuple[str, ...], taken: str) -> str:
    """The first of these folders that the root has, that is empty and that is not ``taken``."""
    for candidate in candidates:
        path = _inside(root, candidate)
        try:
            real = stat.S_ISDIR(os.lstat(path).st_mode)
            if real and candidate != taken and not os.listdir(path):
                return candidate
        except OSError:
            continue
    return ""


def _hosts(root: str) -> str | None:
    """``CodingEnvironment.hosts`` for this root."""
    path = _inside(root, HOSTS_GUEST_PATH)
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = [line.split("#")[0].split() for line in handle]
    except OSError:
        return None
    return "" if any("localhost" in names[1:] for names in lines) else OUR_HOSTS


def check_environment(
    environment: CodingEnvironment, *, euid: int | None = None
) -> tuple[CodingEnvironment | None, str | None]:
    """The environment ready for sessions, or ``None`` and the fixed words of its refusal."""
    euid = os.geteuid() if euid is None else euid
    root = environment.root
    try:
        info = os.lstat(root)
    except OSError:
        return None, "the root is missing"
    if not stat.S_ISDIR(info.st_mode):
        return None, "the root is not a directory"
    if info.st_mode & 0o022 or (euid != 0 and info.st_uid == euid):
        return None, "the root is writable by the sandbox service"
    if euid != 0 and os.access(root, os.W_OK):
        return None, "the root is writable by the sandbox service"
    for mount_point in MOUNT_POINTS + (environment.workspace_path,):
        try:
            if not stat.S_ISDIR(os.lstat(_inside(root, mount_point)).st_mode):
                return None, "the root lacks a mount point that a session needs"
        except OSError:
            return None, "the root lacks a mount point that a session needs"
    python = _first(root, PYTHONS)
    shell = _first(root, SHELLS)
    if not python:
        return None, "the root has no Python interpreter"
    if not shell:
        return None, "the root has no bash"
    start_path = _empty(root, START_PLACES, environment.workspace_path)
    if not start_path:
        return None, "the root has no empty /mnt, /srv or /media"
    # A socket in the root would be a way out of the session (section 5): refuse the root.
    seen = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if seen > WALK_LIMIT:
                        return None, "the root is too large to check"
                    try:
                        mode = entry.stat(follow_symlinks=False).st_mode
                    except OSError:
                        continue
                    if stat.S_ISSOCK(mode):
                        return None, "the root holds a socket file"
                    if stat.S_ISDIR(mode):
                        stack.append(entry.path)
        except OSError:
            continue
    return (
        CodingEnvironment(
            name=environment.name,
            root=root,
            workspace_path=environment.workspace_path,
            python=python,
            shell=shell,  # nosec B604 - the path of the guest's bash, no shell is run
            start_path=start_path,
            hosts=_hosts(root),
        ),
        None,
    )
