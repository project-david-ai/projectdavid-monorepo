"""A coding session's git (spec 016 phase 2c): the sandbox service's side of the git proxy.

The sandbox service never holds a credential and cannot choose a repository. Core's admission
answers the session's GitPolicy: its level (``fetch`` or ``push``), the repository's full name, the
session's branch and the name of the socket that Core opened for it on the git proxy, in the
volume that the proxy writes and this service mounts read-only (research D53), with the
operator's git host (github.com unless the operator names another, tasks T072). The service mounts
that socket's directory alone into the guest at ``/run/git``, starts the guest with gVisor's
``--host-uds=open``, and points git at the guest helper's relay on the guest's loopback for that
one repository only (INV-COD-19). A session whose Run asks for git and that has none says
``[git: not available]`` after each ``terminal`` result; nothing is ever sent another way.
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping, Optional

from sandbox.services.isolation import GIT_GUEST_PATH

DEFAULT_RUN_DIR = "/run/coding-git"
SESSIONS = "sessions"
SESSION_SOCKET = "git.sock"
GUEST_SOCKET = GIT_GUEST_PATH + "/" + SESSION_SOCKET
#: The relay's port on the guest's loopback (the egress relay has 3128).
RELAY_PORT = 3129
TEXT_NOT_AVAILABLE = "[git: not available]"
LEVELS = ("none", "fetch", "push", "unavailable")
SOCKET_NAME = re.compile(r"[0-9a-f]{32}")
FULL_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}")
#: The operator's git host as Core names it: an exact host name of at most 64 characters.
HOST = re.compile(
    r"(?=.{3,64}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
)
DEFAULT_HOST = "github.com"


def valid_host(value: Any) -> bool:
    """The operator's git host as Core's setting allows it: an exact host name of at most 64
    characters, never an IP literal (a numeric last label)."""
    return (
        isinstance(value, str)
        and HOST.fullmatch(value) is not None
        and not value.rsplit(".", 1)[-1].isdigit()
    )


BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,255}")
EMAIL = re.compile(r"[^@\s<>]{1,64}@[^@\s<>]{1,189}")


class GitConfigError(ValueError):
    """The run directory's setting is not valid. Its text names the setting."""


def run_dir_from_env(environ: Mapping[str, str]) -> str:
    """``CODING_GIT_RUN_DIR``, as the git proxy reads it (``gitproxy/settings.py`` in Core)."""
    value = (environ.get("CODING_GIT_RUN_DIR") or "").strip() or DEFAULT_RUN_DIR
    if not value.startswith("/"):
        raise GitConfigError("CODING_GIT_RUN_DIR must be an absolute path.")
    return value.rstrip("/") or "/"


def admission_git(value: Any) -> dict[str, Any]:
    """The session's GitPolicy from Core's answer, checked field by field; anything that is
    not whole is ``none`` when absent and ``unavailable`` when asked for."""
    if not isinstance(value, dict):
        return {"git": "none"}
    level = value.get("level")
    if level not in ("fetch", "push"):
        return {"git": "unavailable" if level == "unavailable" else "none"}
    repository, branch = value.get("repository"), value.get("branch")
    socket, repository_id = value.get("socket"), value.get("repository_id")
    name, email = value.get("author_name"), value.get("author_email")
    host = value.get("host", DEFAULT_HOST)
    if (
        not valid_host(host)
        or not isinstance(repository, str)
        or not FULL_NAME.fullmatch(repository)
        or not isinstance(branch, str)
        or not BRANCH.fullmatch(branch)
        or not isinstance(socket, str)
        or not SOCKET_NAME.fullmatch(socket)
        or isinstance(repository_id, bool)
        or not isinstance(repository_id, int)
        or repository_id <= 0
        or not isinstance(name, str)
        or not 0 < len(name) <= 100
        or not name.isprintable()
        or not isinstance(email, str)
        or not EMAIL.fullmatch(email)
    ):
        return {"git": "unavailable"}
    return {
        "git": level,
        "git_host": host,
        "git_repository": repository,
        "git_repository_id": repository_id,
        "git_branch": branch,
        "git_socket": socket,
        "git_author_name": name,
        "git_author_email": email,
    }


def guest_git_environment(
    repository: str, author_name: str, author_email: str, host: str = DEFAULT_HOST
) -> dict[str, str]:
    """git's own configuration through the environment: the bound repository's addresses on
    the operator's git host go to the relay, and the session's commits carry the operator's
    agent identity. Nothing here is a credential, and git never asks for one."""
    relay = f"http://127.0.0.1:{RELAY_PORT}/{host}/{repository}"
    addresses = [
        f"https://{host}/{repository}",
        f"git@{host}:{repository}",
        f"ssh://git@{host}/{repository}",
    ]
    if host.endswith(".ghe.com"):
        # GHE.com's own SSH user is the enterprise's subdomain.
        addresses.append(f"{host.split('.', 1)[0]}@{host}:{repository}")
    environment = {"GIT_CONFIG_COUNT": str(len(addresses))}
    for index, address in enumerate(addresses):
        environment[f"GIT_CONFIG_KEY_{index}"] = f"url.{relay}.insteadOf"
        environment[f"GIT_CONFIG_VALUE_{index}"] = address
    environment.update(
        {
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return environment


def relay_config() -> dict[str, Any]:
    return {"port": RELAY_PORT, "socket": GUEST_SOCKET}


def policy(admission: Any) -> tuple:
    """The GitPolicy of an admission, in one comparable value: a session whose policy differs
    from the one it opened with closes with ``git_changed`` (contracts/git-push.md, 3).
    """
    level = getattr(admission, "git", "none")
    if level not in ("fetch", "push"):
        return (level if level == "unavailable" else "none",)
    return (
        level,
        getattr(admission, "git_host", DEFAULT_HOST),
        admission.git_repository,
        admission.git_repository_id,
        admission.git_branch,
        admission.git_socket,
    )


class GitRunDir:
    """The git proxy's sessions, as this service sees them: read-only, by name only."""

    def __init__(self, run_dir: str):
        self.run_dir = run_dir

    def directory(self, socket: str) -> Optional[str]:
        """The socket's directory, when the name is well formed and the socket is there."""
        if not SOCKET_NAME.fullmatch(socket or ""):
            return None
        directory = os.path.join(self.run_dir, SESSIONS, socket)
        if not os.path.exists(os.path.join(directory, SESSION_SOCKET)):
            return None
        return directory
