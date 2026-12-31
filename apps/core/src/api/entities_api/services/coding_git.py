"""Git for coding sessions: Core's side (spec 016 phase 2c; contracts/git-push.md).

A coding session may fetch from and push to the one repository that its workspace was cloned
from, through the platform's git proxy, which holds the credential outside the session. Core:

- reads the operator's settings and owner gates when they are used (section 6, Switches); a
  setting that is not valid turns git off for every session and the log names the setting;
- keeps the two facts that a session's git rests on, an owner's linked account and a
  workspace's repository (the tables ``coding_git_links`` and ``coding_workspace_repositories``),
  and answers another owner as if they did not exist (INV-COD-22);
- computes a session's GitPolicy at each admission from the Run's snapshot, the settings, the
  binding and the link as they are then, never from a request or the model (INV-COD-19);
- opens, refreshes and closes the session's socket on the git proxy's control socket, which only
  Core's API and the proxy mount, with a grant whose token it mints after the admission's
  transaction has ended, checked before each mint, and revokes every token that comes back
  (INV-COD-23). A token never reaches the database, a log, the admission's answer or a client;
- opens a pull request from a workspace's own branch at its owner's request, with a token minted
  for that request alone, narrowed to the repository, to its pull requests and to reading its
  contents, and revoked before the answer; no session and no proxy ever holds it (tasks T074;
  INV-COD-25);
- serves the one git host that the operator names (``gitproxy/host.py``, tasks T072): links and
  bindings record the host they were made for and count only for the deployment's host
  (INV-COD-26).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import delete as sql_delete
from sqlalchemy import select

from src.api.entities_api.gitproxy.host import (
    GITHUB_COM,
    GitHost,
    GitHostError,
    host_from_env,
    read_ca,
)
from src.api.entities_api.outbound.hosts import exact_name
from src.api.entities_api.services import github_app
from src.api.entities_api.services.github_app import (
    App,
    GitHubApp,
    GitHubUnavailable,
    NotAvailable,
    PullRequestRefused,
    SignInFailed,
)

try:
    from projectdavid_orm import CodingGitLink, CodingWorkspaceRepository
except ImportError:  # pragma: no cover - an ORM release without the tables of phase 2c
    # Core's image pins the ORM it was built with; until that release carries these tables,
    # git stays off for every session (``tables_present``).
    CodingGitLink = CodingWorkspaceRepository = None

log = logging.getLogger(__name__)

NONE, FETCH, PUSH, UNAVAILABLE = "none", "fetch", "push", "unavailable"
DECLARED_LEVELS = (NONE, FETCH, PUSH)
#: What a session's git is: what the Run asked for and was given, or asked for and not given.
SESSION_LEVELS = (NONE, FETCH, PUSH, UNAVAILABLE)

DEFAULT_BRANCH_PREFIX = "projectdavid/"
DEFAULT_CONTROL_DIR = "/run/coding-git-control"
DEFAULT_LINK_SECONDS = 600
DEFAULT_REFRESH_SECONDS = 1800
DEFAULT_CLONE_SECONDS = 300
CONTROL_SOCKET = "control.sock"
CONTROL_SECONDS = 10
CONTROL_LIMIT = 4 * 1024 * 1024
LINK_KEY_PREFIX = "coding_git_link:"
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"", "0", "false", "no", "off"})

# -- the fixed texts (contracts/git-push.md, sections 3 and 8) -----------------------------------

TEXT_NOT_ENABLED = "Git for coding sessions is not enabled."
TEXT_BUILD = "The coding tool's git access needs build or approve mode."
#: The declaration's modes whose calls may write, the only ones that git is given in (the same
#: as ``coding_tool.WRITE_MODES``, which imports this module): build, and approve mode, whose
#: every command, ``git push`` included, waits for its owner's yes (INV-COD-27).
GIT_MODES = ("build", "approve")
TEXT_SIGN_IN = "The sign-in could not be completed; start it again."
TEXT_LINK_FIRST = "Link a GitHub account first."
TEXT_LINK_MISSING = "Git account link not found"
TEXT_INVALID = "The repository or branch name is not valid."
TEXT_OTHER_HOST = "The repository is not on this deployment's git host."
TEXT_DEFAULT_BRANCH = "The session's branch cannot be the repository's default branch."
TEXT_REPOSITORY = (
    "The repository is not available: install the app on it and check that your linked "
    "account can read it."
)
TEXT_CLONE = "The repository could not be cloned."
TEXT_TOO_LARGE = "The workspace would be larger than this deployment allows."
TEXT_CLONE_TIME = "The repository took too long to clone."
TEXT_UNAVAILABLE = "Git for coding sessions is not available."
# Pull requests from a workspace's branch (tasks T074; contracts/git-push.md, section 10).
TEXT_NOT_BOUND = "The thread's workspace was not cloned from a repository."
TEXT_REPOSITORY_WRITE = (
    "The repository is not available: install the app on it and check that your linked "
    "account can write to it."
)
TEXT_TITLE = "A pull request needs a title."
TEXT_PULL_BASE = "A pull request goes into another branch of the repository."
TEXT_PULL_REQUESTS = (
    "The deployment's GitHub App cannot open pull requests on this repository."
)
TEXT_NOT_PUSHED = "The session's branch is not on GitHub yet."
TEXT_NO_BASE = "The base branch does not exist."
TEXT_NO_COMMITS = "The session's branch has no commits that the base lacks."
TEXT_PULL_EXISTS = (
    "A pull request from the session's branch into the base is already open."
)
TEXT_PULL_REFUSED = "GitHub refused the pull request."
#: GitHub's own limits for a pull request's title and text.
MAX_TITLE_CHARS = 256
MAX_BODY_CHARS = 65536
#: A refusal's kind (``github_app.PullRequestRefused``) and what the owner is told.
PULL_REFUSALS = {
    "head": (409, TEXT_NOT_PUSHED),
    "base": (422, TEXT_NO_BASE),
    "commits": (409, TEXT_NO_COMMITS),
    "exists": (409, TEXT_PULL_EXISTS),
}

# -- names (section 2) ---------------------------------------------------------------------------

REPOSITORY = re.compile(
    r"([A-Za-z0-9.-]{3,253})/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})"
)
_REF_CHARACTERS = re.compile(r"[A-Za-z0-9._/-]+")
MAX_BRANCH_CHARS = 100
MAX_REF_CHARS = 255
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{1,100}")
_EMAIL = re.compile(r"[^@\s<>]{1,64}@[^@\s<>]{1,189}")


class GitConfigError(ValueError):
    """A git setting that is not valid. Its text names the setting, never a value."""


class GitFailure(Exception):
    """A refusal or a failure of a git route, with its status and fixed text."""

    def __init__(self, status_code: int, text: str):
        super().__init__(text)
        self.status_code = status_code
        self.text = text


def valid_ref_name(name: Any, limit: int = MAX_BRANCH_CHARS) -> bool:
    """A branch name as section 2 allows it (a strict subset of git's own rules)."""
    return (
        isinstance(name, str)
        and 0 < len(name) <= limit
        and _REF_CHARACTERS.fullmatch(name) is not None
        and ".." not in name
        and "//" not in name
        and "@{" not in name
        and "/." not in name
        and ".lock/" not in name
        and not name.startswith(("-", ".", "/"))
        and not name.endswith(("/", ".", ".lock"))
    )


def parse_repository(value: Any) -> Optional[tuple[str, str, str]]:
    """``<host>/<owner>/<name>`` as GitHub spells names: the host's exact name (in lower case),
    the owner and the name; None for anything else. Whether the host is the deployment's is
    the caller's check (INV-COD-26)."""
    if not isinstance(value, str):
        return None
    match = REPOSITORY.fullmatch(value)
    if match is None:
        return None
    host, owner, name = match.group(1).lower(), match.group(2), match.group(3)
    if not exact_name(host) or name in (".", "..") or name.lower().endswith(".git"):
        return None
    return host, owner, name


def default_branch_name(thread_id: str) -> str:
    """``thread-<thread id>``, or a digest of the id when the id has other characters."""
    name = f"thread-{thread_id}"
    if valid_ref_name(name):
        return name
    return "thread-" + hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:24]


def owner_hash(owner_id: str) -> str:
    """The owner as the git proxy knows it and logs it: never the id itself."""
    return hashlib.sha256(owner_id.encode("utf-8")).hexdigest()


def _key_part(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def run_prefix(run_id: str) -> str:
    return _key_part(run_id) + ":"


def attempt_key(run_id: str, attempt_id: str) -> str:
    """The git proxy's key of an attempt's sessions: one socket per key."""
    return run_prefix(run_id) + _key_part(attempt_id)


def iso(moment: float) -> str:
    return (
        datetime.fromtimestamp(int(moment), tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


# -- the operator's settings (section 6) ---------------------------------------------------------


@dataclass(frozen=True)
class GitConfig:
    enabled: bool = False
    owners: frozenset[str] = frozenset()
    every_owner: bool = False
    denied_owners: frozenset[str] = frozenset()
    branch_prefix: str = DEFAULT_BRANCH_PREFIX
    app: Optional[App] = field(default=None, repr=False)
    author_name: str = ""
    author_email: str = ""
    control_dir: str = DEFAULT_CONTROL_DIR
    link_seconds: int = DEFAULT_LINK_SECONDS
    refresh_seconds: int = DEFAULT_REFRESH_SECONDS
    clone_seconds: int = DEFAULT_CLONE_SECONDS
    #: The operator's git host (INV-COD-26); the app's own, with its CA, when git is on.
    host: GitHost = GITHUB_COM


OFF = GitConfig()


def switch_from_env(environ: Mapping[str, str]) -> bool:
    value = (environ.get("CODING_GIT_ENABLED") or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise GitConfigError("CODING_GIT_ENABLED must be true or false.")


def _owners(raw: Optional[str], setting: str) -> tuple[frozenset[str], bool]:
    items = [item for item in re.split(r"[\s,]+", (raw or "").strip()) if item]
    every = "*" in items
    names = frozenset(item for item in items if item != "*")
    if any(len(name) > 256 or not name.isprintable() for name in names):
        raise GitConfigError(f"{setting} holds an entry that is not an owner id.")
    return names, every


def _seconds(
    environ: Mapping[str, str], setting: str, default: int, *, maximum: int
) -> int:
    raw = (environ.get(setting) or "").strip()
    if not raw:
        return default
    if not raw.isdecimal() or not 0 < int(raw) <= maximum:
        # 0 never means unlimited.
        raise GitConfigError(f"{setting} must be an integer from 1 to {maximum}.")
    return int(raw)


def _secret_file(environ: Mapping[str, str], setting: str) -> str:
    path = (environ.get(setting) or "").strip()
    if not path.startswith("/"):
        raise GitConfigError(f"{setting} must be the absolute path of a file.")
    try:
        with open(path, encoding="utf-8") as handle:
            value = handle.read(65536).strip()
    except (OSError, UnicodeDecodeError):
        raise GitConfigError(f"{setting} names a file that cannot be read.") from None
    if not value:
        raise GitConfigError(f"{setting} names an empty file.")
    return value


def _git_host(environ: Mapping[str, str]) -> GitHost:
    try:
        return host_from_env(environ)
    except GitHostError as error:
        raise GitConfigError(str(error)) from None


def configured_host(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """The name of the deployment's git host, as links and bindings record it; None when the
    setting is not valid (git is off then, and no link or binding counts, INV-COD-26).
    """
    try:
        return host_from_env(os.environ if environ is None else environ).host
    except GitHostError:
        return None


def app_from_env(environ: Mapping[str, str]) -> App:
    """The operator's app on the operator's git host; its key, its client secret and a server's
    CA are read from their files."""
    app_id = (environ.get("CODING_GIT_GITHUB_APP_ID") or "").strip()
    if not app_id.isdecimal():
        raise GitConfigError("CODING_GIT_GITHUB_APP_ID must be the app's numeric id.")
    slug = (environ.get("CODING_GIT_GITHUB_APP_SLUG") or "").strip()
    if not _SLUG.fullmatch(slug):
        raise GitConfigError("CODING_GIT_GITHUB_APP_SLUG must be the app's slug.")
    client_id = (environ.get("CODING_GIT_GITHUB_CLIENT_ID") or "").strip()
    if not _CLIENT_ID.fullmatch(client_id):
        raise GitConfigError("CODING_GIT_GITHUB_CLIENT_ID must be the app's client id.")
    private_key = _secret_file(environ, "CODING_GIT_GITHUB_PRIVATE_KEY_FILE")
    if "PRIVATE KEY" not in private_key:
        raise GitConfigError(
            "CODING_GIT_GITHUB_PRIVATE_KEY_FILE does not hold a private key."
        )
    client_secret = _secret_file(environ, "CODING_GIT_GITHUB_CLIENT_SECRET_FILE")
    try:
        host = read_ca(_git_host(environ))
    except GitHostError as error:
        raise GitConfigError(str(error)) from None
    return App(
        app_id=app_id,
        client_id=client_id,
        slug=slug,
        private_key=private_key,
        client_secret=client_secret,
        host=host,
    )


def git_config_from_env(environ: Mapping[str, str]) -> GitConfig:
    """The settings, each read by its own name. Raises ``GitConfigError``."""
    enabled = switch_from_env(environ)
    host = _git_host(environ)
    owners, every_owner = _owners(environ.get("CODING_GIT_OWNERS"), "CODING_GIT_OWNERS")
    denied, _every = _owners(
        environ.get("CODING_GIT_DENIED_OWNERS"), "CODING_GIT_DENIED_OWNERS"
    )
    prefix = (environ.get("CODING_GIT_BRANCH_PREFIX") or "").strip()
    prefix = prefix or DEFAULT_BRANCH_PREFIX
    if not prefix.endswith("/") or not valid_ref_name(prefix[:-1]):
        raise GitConfigError(
            "CODING_GIT_BRANCH_PREFIX must be a branch path that ends with '/'."
        )
    control_dir = (environ.get("CODING_GIT_CONTROL_DIR") or "").strip()
    control_dir = control_dir or DEFAULT_CONTROL_DIR
    if not control_dir.startswith("/"):
        raise GitConfigError("CODING_GIT_CONTROL_DIR must be an absolute path.")
    link_seconds = _seconds(
        environ, "CODING_GIT_LINK_SECONDS", DEFAULT_LINK_SECONDS, maximum=3600
    )
    refresh_seconds = _seconds(
        environ,
        "CODING_GIT_TOKEN_REFRESH_SECONDS",
        DEFAULT_REFRESH_SECONDS,
        maximum=3000,  # always before GitHub's hour
    )
    clone_seconds = _seconds(
        environ, "CODING_GIT_CLONE_SECONDS", DEFAULT_CLONE_SECONDS, maximum=3600
    )
    app = None
    author_name = author_email = ""
    if enabled:
        app = app_from_env(environ)
        author_name = (environ.get("CODING_GIT_AUTHOR_NAME") or "").strip()
        if (
            not author_name
            or len(author_name) > 100
            or not author_name.isprintable()
            or any(c in author_name for c in "<>")
        ):
            raise GitConfigError("CODING_GIT_AUTHOR_NAME must be a name.")
        author_email = (environ.get("CODING_GIT_AUTHOR_EMAIL") or "").strip()
        if not _EMAIL.fullmatch(author_email):
            raise GitConfigError("CODING_GIT_AUTHOR_EMAIL must be an email address.")
    return GitConfig(
        enabled=enabled,
        owners=owners,
        every_owner=every_owner,
        denied_owners=denied,
        branch_prefix=prefix,
        app=app,
        author_name=author_name,
        author_email=author_email,
        control_dir=control_dir.rstrip("/") or "/",
        link_seconds=link_seconds,
        refresh_seconds=refresh_seconds,
        clone_seconds=clone_seconds,
        host=app.host if app is not None else host,
    )


def git_config(environ: Optional[Mapping[str, str]] = None) -> GitConfig:
    """The settings, or git off for everyone when one of them is not valid."""
    try:
        return git_config_from_env(os.environ if environ is None else environ)
    except GitConfigError as error:
        log.error("Git for coding sessions is off: %s", error)
        return OFF


def tables_present() -> bool:
    return CodingGitLink is not None and CodingWorkspaceRepository is not None


def owner_permitted(config: GitConfig, owner_id: Any) -> bool:
    """The switch is on, the settings are whole, and the owner may use git."""
    if (
        not config.enabled
        or config.app is None
        or not tables_present()
        or not isinstance(owner_id, str)
        or not owner_id
    ):
        return False
    if owner_id in config.denied_owners:
        return False
    return config.every_owner or owner_id in config.owners


def declaration_refusal(
    entry: Mapping[str, Any], *, owner_id: Any, config: GitConfig
) -> Optional[str]:
    """The fixed text that refuses a declaration's ``git`` field, or None (section 3)."""
    level = entry.get("git", NONE)
    if level not in DECLARED_LEVELS:
        return TEXT_NOT_ENABLED
    if level == NONE:
        return None
    if not owner_permitted(config, owner_id):
        return TEXT_NOT_ENABLED
    if entry.get("mode") not in GIT_MODES:
        return TEXT_BUILD
    return None


def declared_level(entry: Mapping[str, Any]) -> str:
    """The stored declaration's git level: ``fetch`` or ``push`` in build or approve mode, else
    none."""
    level = entry.get("git", NONE)
    if level in (FETCH, PUSH) and entry.get("mode") in GIT_MODES:
        return level
    return NONE


# -- the facts: links and bindings (INV-COD-22) ---------------------------------------------------


def link_of(db: Any, owner_id: str, host: Optional[str]) -> Any:
    """The owner's link on the git host ``host`` (the deployment's), or None (INV-COD-26)."""
    if not tables_present() or not owner_id or not host:
        return None
    return db.execute(
        select(CodingGitLink).where(
            CodingGitLink.owner_id == owner_id, CodingGitLink.host == host
        )
    ).scalar_one_or_none()


def binding_of(db: Any, thread_id: str, owner_id: str, host: Optional[str]) -> Any:
    """The thread's binding, only for its owner: another owner gets None (principle I), and so
    does a binding made for another git host than ``host``, the deployment's (INV-COD-26).
    """
    if not tables_present() or not thread_id or not owner_id or not host:
        return None
    binding = db.get(CodingWorkspaceRepository, thread_id)
    if binding is None or binding.owner_id != owner_id:
        return None
    if binding.host != host:
        return None
    return binding


def delete_binding(db: Any, thread_id: str, owner_id: Optional[str] = None) -> bool:
    """In the caller's transaction: the binding goes with its workspace and its thread. With an
    owner only theirs does. Whether there was one."""
    if not tables_present():
        return False
    named = [CodingWorkspaceRepository.thread_id == thread_id]
    if owner_id is not None:
        named.append(CodingWorkspaceRepository.owner_id == owner_id)
    return bool(
        db.execute(sql_delete(CodingWorkspaceRepository).where(*named)).rowcount
    )


def delete_owner_facts(db: Any, owner_id: str) -> None:
    """In the erasure's transaction: the owner's link and bindings."""
    if tables_present():
        db.execute(
            sql_delete(CodingWorkspaceRepository).where(
                CodingWorkspaceRepository.owner_id == owner_id
            )
        )
        db.execute(sql_delete(CodingGitLink).where(CodingGitLink.owner_id == owner_id))


def link_answer(link: Any) -> dict[str, Any]:
    return {
        "host": link.host,
        "account_id": int(link.account_id),
        "login": link.login,
        "linked_at": iso(link.linked_at),
    }


def binding_fields(binding: Any) -> dict[str, Any]:
    """The workspace status's repository fields (``null`` without a binding)."""
    if binding is None:
        return {"repository": None, "branch": None, "base_commit": None}
    return {
        "repository": f"{binding.host}/{binding.full_name}",
        "branch": binding.branch,
        "base_commit": binding.base_commit,
    }


# -- the git proxy's control socket (research D53) -------------------------------------------------


class GitControl:
    """One JSON line each way per request, on the socket that only the API and the proxy
    mount. ``ask`` answers None when the proxy cannot be reached or answers nonsense."""

    def __init__(self, control_dir: str):
        self.path = os.path.join(control_dir, CONTROL_SOCKET)

    def present(self) -> bool:
        return os.path.exists(self.path)

    def ask(self, request: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        data = b""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(CONTROL_SECONDS)
                conn.connect(self.path)
                conn.sendall(
                    (json.dumps(dict(request), separators=(",", ":")) + "\n").encode()
                )
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > CONTROL_LIMIT:
                        return None
            answer = json.loads(data)
        except (OSError, ValueError):
            return None
        return answer if isinstance(answer, dict) else None


def _tokens(answer: Optional[Mapping[str, Any]]) -> list[str]:
    values = (answer or {}).get("revoke")
    return (
        [token for token in values if isinstance(token, str) and token]
        if isinstance(values, list)
        else []
    )


def revoke(app: Optional[App], tokens: Iterable[str]) -> bool:
    """Revoke the tokens that the proxy gave back; bounded retries, never logged."""
    tokens = [token for token in tokens if token]
    if not tokens:
        return True
    if app is None:
        log.warning("Git tokens could not be revoked: the app is not configured.")
        return False
    from src.api.entities_api.services import coding_egress

    client = GitHubApp(app)
    all_ok = True
    for token in tokens:
        revoked = False
        for attempt in range(coding_egress.FORGET_TRIES):
            if client.revoke(token):
                revoked = True
                break
            if attempt < len(coding_egress.FORGET_PAUSES):
                coding_egress._sleep(coding_egress.FORGET_PAUSES[attempt])
        if not revoked:
            all_ok = False
    return all_ok


def _app_for_revocation(environ: Optional[Mapping[str, str]] = None) -> Optional[App]:
    """The app, also when the switch is off: tokens still need revoking then."""
    try:
        return app_from_env(os.environ if environ is None else environ)
    except GitConfigError:
        return None


def _close(control: GitControl, request: Mapping[str, Any], app: Optional[App]) -> dict:
    answer = control.ask(request)
    revoke(app, _tokens(answer))
    return answer or {}


def close_owner_result(
    owner_hash_hex: str,
    *,
    config: Optional[GitConfig] = None,
    require_proxy_when_enabled: bool = False,
) -> tuple[bool, Optional[str]]:
    """Close every git socket for ``owner_hash_hex`` with bounded retries.

    Returns ``(ok, error_code)`` using fixed sanitised codes.
    """
    if not owner_hash_hex:
        return True, None
    from src.api.entities_api.services import coding_egress

    config = config or git_config()
    control = GitControl(config.control_dir)
    if not control.present():
        if require_proxy_when_enabled and config.enabled:
            return False, "proxy_missing"
        return True, None
    app = config.app or _app_for_revocation()
    request = {"op": "close_owner", "owner": owner_hash_hex}
    refused = False
    for attempt in range(coding_egress.FORGET_TRIES):
        answer = control.ask(request)
        if answer is not None:
            if answer.get("ok") is True:
                revoke(app, _tokens(answer))
                return True, None
            refused = True
            break
        if attempt < len(coding_egress.FORGET_PAUSES):
            coding_egress._sleep(coding_egress.FORGET_PAUSES[attempt])
    log.warning("The git proxy could not be told to close an owner's sessions.")
    return False, "proxy_refused" if refused else "proxy_unreachable"


def close_owner(owner_id: str, config: Optional[GitConfig] = None) -> bool:
    """Close the git sockets of the owner's sessions at once, which revokes their tokens
    (the link deleted or replaced, the owner's erasure)."""
    if not owner_id:
        return True
    ok, _ = close_owner_result(
        owner_hash(owner_id), config=config, require_proxy_when_enabled=False
    )
    return ok


def close_owner_later(owner_id: str) -> None:
    threading.Thread(target=close_owner, args=(owner_id,), daemon=True).start()


def close_attempt(run_id: str, attempt_id: Optional[str] = None) -> None:
    """The attempt (or the whole Run) ended: its git sockets close and their tokens go."""
    config = git_config()
    control = GitControl(config.control_dir)
    if not run_id or not control.present():
        return
    app = config.app or _app_for_revocation()
    if attempt_id is None:
        _close(control, {"op": "close_prefix", "prefix": run_prefix(run_id)}, app)
    else:
        _close(
            control, {"op": "close_key", "key": attempt_key(run_id, attempt_id)}, app
        )


def close_all_when_off() -> None:
    """With the switch off, Core closes every git socket, which revokes every token. With it
    on and an ORM without the tables of phase 2c, the log says why git stays off."""
    config = git_config()
    if config.enabled:
        if not tables_present():
            log.error(
                "Git for coding sessions is off: the ORM release that this image pins has "
                "no tables for it."
            )
        return
    control = GitControl(config.control_dir)
    if control.present():
        _close(control, {"op": "close_all"}, _app_for_revocation())


GIT_TOTALS = {
    "requests": "git_requests",
    "refused": "git_refused",
    "pushes": "git_pushes",
    "bytes_in": "git_bytes_in",
    "bytes_out": "git_bytes_out",
}


def close_socket(run_id: str, attempt_id: str, session: str) -> dict[str, int]:
    """A session closed in the sandbox: its git socket closes (when it is still this
    attempt's), its token is revoked, and its counts join the session's closing event.
    """
    config = git_config()
    control = GitControl(config.control_dir)
    if not control.present():
        return {}
    answer = _close(
        control,
        {"op": "close", "key": attempt_key(run_id, attempt_id), "session": session},
        config.app or _app_for_revocation(),
    )
    totals = answer.get("totals") if answer.get("ok") is True else None
    result: dict[str, int] = {}
    for key, name in GIT_TOTALS.items():
        value = (totals or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            result[name] = value
    return result


PUSH_OUTCOMES = frozenset({"pushed", "refused", "rejected", "failed"})
_COMMIT = re.compile(r"[0-9a-f]{40}")
MAX_PUSHES_PER_CALL = 64


def clean_push(record: Any) -> Optional[dict[str, Any]]:
    """A push record of the proxy, checked field by field: it is data."""
    if not isinstance(record, dict) or record.get("outcome") not in PUSH_OUTCOMES:
        return None
    push: dict[str, Any] = {"outcome": record["outcome"]}
    code = record.get("refusal_code")
    if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,32}", code):
        push["refusal_code"] = code
    for name in ("old_commit", "new_commit"):
        value = record.get(name)
        if isinstance(value, str) and _COMMIT.fullmatch(value):
            push[name] = value
    for name in ("pack_bytes", "duration_ms"):
        value = record.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            push[name] = value
    branch = record.get("branch")
    if isinstance(branch, str) and valid_ref_name(branch, MAX_REF_CHARS):
        push["branch"] = branch
    return push


def take_pushes(run_id: str, attempt_id: str) -> list[dict[str, Any]]:
    """The pushes that the attempt's session made since the last read (at a call's end)."""
    config = git_config()
    control = GitControl(config.control_dir)
    if not run_id or not attempt_id or not control.present():
        return []
    answer = control.ask({"op": "take", "key": attempt_key(run_id, attempt_id)})
    if not answer or answer.get("ok") is not True:
        return []
    records = answer.get("pushes")
    pushes = [
        push
        for push in (
            clean_push(r) for r in (records if isinstance(records, list) else [])
        )
        if push is not None
    ]
    return pushes[-MAX_PUSHES_PER_CALL:]


# -- a session's GitPolicy and its token (sections 3 and 6) ---------------------------------------


def admission_want(
    db: Any,
    coding: Optional[Mapping[str, Any]],
    *,
    owner_id: str,
    thread_id: str,
    config: GitConfig,
) -> dict[str, Any]:
    """In the admission's transaction: what the Run asks for and the facts it rests on."""
    level = (coding or {}).get("git", NONE)
    if level not in (FETCH, PUSH):
        return {"git": NONE}
    if not owner_permitted(config, owner_id):
        return {"git": UNAVAILABLE}
    binding = binding_of(db, thread_id, owner_id, config.host.host)
    link = link_of(db, owner_id, config.host.host)
    if binding is None or link is None:
        return {"git": UNAVAILABLE}
    return {
        "git": level,
        "repository_id": int(binding.repository_id),
        "full_name": binding.full_name,
        "branch": binding.branch,
        "login": link.login,
        "account_id": int(link.account_id),
    }


def _checked_token(
    client: GitHubApp, want: Mapping[str, Any], level: str
) -> github_app.InstallationToken:
    """Check the installation and the account's access, then mint; nothing is minted when
    the check fails (NotAvailable)."""
    installation = client.installation_id(want["full_name"])
    access = client.access(
        installation,
        want["login"],
        account_id=want["account_id"],
        repository_id=want["repository_id"],
        full_name=want["full_name"],
    )
    if not access.allows(level):
        raise NotAvailable()
    return client.mint(
        installation,
        {"contents": "write" if level == PUSH else "read"},
        repository_id=want["repository_id"],
    )


def _session_answer(
    config: GitConfig, want: Mapping[str, Any], session: str
) -> dict[str, Any]:
    return {
        "level": want["git"],
        "host": config.host.host,
        "repository": want["full_name"],
        "repository_id": want["repository_id"],
        "branch": want["branch"],
        "socket": session,
        "author_name": config.author_name,
        "author_email": config.author_email,
    }


def session_git(
    want: Mapping[str, Any],
    *,
    owner_id: str,
    run_id: str,
    attempt_id: str,
    config: Optional[GitConfig] = None,
    client: Optional[GitHubApp] = None,
) -> dict[str, Any]:
    """After the admission's transaction: the GitPolicy that the sandbox service gets (the
    socket's name, never the token), with the attempt's socket opened, kept, refreshed or
    closed to match it."""
    level = want.get("git", NONE)
    if level == NONE:
        return {"level": NONE}
    config = config or git_config()
    control = GitControl(config.control_dir)
    key = attempt_key(run_id, attempt_id)
    if level == UNAVAILABLE or config.app is None:
        if control.present():
            # The switch off or the access gone: the attempt's socket closes and its token is
            # revoked with the app's own key, which the API still reads (INV-COD-23).
            _close(
                control,
                {"op": "close_key", "key": key},
                config.app or _app_for_revocation(),
            )
        return {"level": UNAVAILABLE}
    if not control.present():
        log.warning("A coding session asked for git; no git proxy answers.")
        return {"level": UNAVAILABLE}
    found = control.ask({"op": "find", "key": key})
    if not found or found.get("ok") is not True:
        return {"level": UNAVAILABLE}
    session = found.get("session")
    same = (
        isinstance(session, str)
        and found.get("level") == level
        and found.get("repository_id") == want["repository_id"]
        and found.get("branch") == want["branch"]
    )
    age = found.get("age")
    if same and isinstance(age, (int, float)) and age < config.refresh_seconds:
        return _session_answer(config, want, session)
    client = client or GitHubApp(config.app)
    try:
        token = _checked_token(client, want, level)
    except NotAvailable:
        # The installation or the account's access is gone: nothing is minted, and the
        # session's socket closes, which revokes its token.
        _close(control, {"op": "close_key", "key": key}, config.app)
        return {"level": UNAVAILABLE}
    except GitHubUnavailable:
        if same:
            # Checked within the hour; the token's own expiry still bounds it.
            return _session_answer(config, want, session)
        return {"level": UNAVAILABLE}
    if same:
        answer = control.ask(
            {
                "op": "replace",
                "key": key,
                "session": session,
                "token": token.token,
                "expires_at": token.expires_at,
                "upstream_name": token.full_name,
            }
        )
    else:
        answer = control.ask(
            {
                "op": "open",
                "key": key,
                "owner": owner_hash(owner_id),
                "grant": {
                    "level": level,
                    "repository_id": want["repository_id"],
                    "full_name": want["full_name"],
                    "upstream_name": token.full_name,
                    "branch": want["branch"],
                    "token": token.token,
                    "expires_at": token.expires_at,
                },
            }
        )
    revoke(config.app, _tokens(answer))
    if not answer or answer.get("ok") is not True:
        revoke(config.app, [token.token])
        return {"level": UNAVAILABLE}
    return _session_answer(config, want, session if same else answer.get("session"))


def instruction_access(
    db: Any, coding: Optional[Mapping[str, Any]], *, owner_id: str, thread_id: str
) -> dict[str, Any]:
    """What the instruction block says of git: the level, and the repository and branch."""
    level = (coding or {}).get("git", NONE)
    if level not in (FETCH, PUSH):
        return {"git": NONE}
    config = git_config()
    if not owner_permitted(config, owner_id):
        return {"git": UNAVAILABLE}
    binding = binding_of(db, thread_id, owner_id, config.host.host)
    if binding is None:
        return {"git": UNAVAILABLE, "bound": False}
    if link_of(db, owner_id, config.host.host) is None:
        return {"git": UNAVAILABLE}
    return {
        "git": level,
        "repository": f"{binding.host}/{binding.full_name}",
        "branch": binding.branch,
    }


# -- an owner's link (section 2) ------------------------------------------------------------------


def require_enabled(owner_id: str) -> GitConfig:
    """The settings, when git is on and the owner is permitted; else the fixed 403."""
    config = git_config()
    if not owner_permitted(config, owner_id):
        raise GitFailure(403, TEXT_NOT_ENABLED)
    return config


_usable = require_enabled


def start_link(owner_id: str) -> tuple[str, str, int, dict[str, Any]]:
    """A sign-in for the owner: the Redis key, its value and its lifetime, and the answer."""
    config = _usable(owner_id)
    assert config.app is not None
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    expires_at = time.time() + config.link_seconds
    record = json.dumps(
        {"owner": owner_id, "verifier": verifier, "expires_at": expires_at}
    )
    answer = {
        "authorize_url": GitHubApp(config.app).authorize_url(state, verifier),
        "expires_at": iso(expires_at),
    }
    return link_key(state), record, config.link_seconds, answer


def link_key(state: str) -> str:
    return LINK_KEY_PREFIX + hashlib.sha256(state.encode("utf-8")).hexdigest()


def state_verifier(record: Optional[str], owner_id: str) -> str:
    """The verifier of a state issued to this owner, unused and unexpired; one text for all
    three refusals."""
    try:
        value = json.loads(record) if record else None
    except ValueError:
        value = None
    if (
        not isinstance(value, dict)
        or value.get("owner") != owner_id
        or not isinstance(value.get("verifier"), str)
        or not isinstance(value.get("expires_at"), (int, float))
        or value["expires_at"] <= time.time()
    ):
        raise GitFailure(400, TEXT_SIGN_IN)
    return value["verifier"]


def complete_link(
    db: Any,
    owner_id: str,
    code: str,
    verifier: str,
    *,
    client: Optional[GitHubApp] = None,
) -> dict[str, Any]:
    """Exchange the code with the state's verifier, read the account, delete the user token
    at once and store the link (a new link replaces the old one)."""
    config = _usable(owner_id)
    assert config.app is not None
    client = client or GitHubApp(config.app)
    try:
        user_token = client.exchange(code, verifier)
    except SignInFailed:
        raise GitFailure(400, TEXT_SIGN_IN) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    try:
        account_id, login = client.account(user_token)
    except SignInFailed:
        raise GitFailure(400, TEXT_SIGN_IN) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    finally:
        client.delete_user_token(user_token)
    host = config.host.host
    replaced = link_of(db, owner_id, host) is not None
    db.execute(
        sql_delete(CodingGitLink).where(
            CodingGitLink.owner_id == owner_id, CodingGitLink.host == host
        )
    )
    link = CodingGitLink(
        id="gitlink_" + secrets.token_hex(12),
        owner_id=owner_id,
        host=host,
        account_id=account_id,
        login=login,
        linked_at=int(time.time()),
    )
    db.add(link)
    revocation_id = _record_close(db, owner_id) if replaced else None
    db.commit()
    if replaced:
        # Sessions were checked against the old account: their tokens go now.
        _close_recorded(owner_id, revocation_id, config)
    return link_answer(link)


def read_link(db: Any, owner_id: str) -> dict[str, Any]:
    link = link_of(db, owner_id, configured_host())
    if link is None:
        raise GitFailure(404, TEXT_LINK_MISSING)
    return link_answer(link)


def _record_close(db: Any, owner_id: str) -> str:
    """Stage the closing of the owner's git sockets in the caller's transaction: the change that
    ends their sessions' access is not committed without the record that repeats the closing.
    """
    from src.api.entities_api.services import coding_revocations

    return coding_revocations.enqueue(
        db, kind=coding_revocations.KIND_GIT_OWNER, owner_id=owner_id
    )


def _close_recorded(
    owner_id: str, revocation_id: Optional[str], config: Optional[GitConfig] = None
) -> None:
    """Close the owner's git sockets now. A closing that the proxy did not confirm stays on
    record, and ``daemons/reconcile_coding_revocations.py`` repeats it until the proxy does.
    """
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.services import coding_revocations

    ok, err = close_owner_result(
        owner_hash(owner_id), config=config, require_proxy_when_enabled=True
    )
    if revocation_id is None:
        return
    if ok:
        coding_revocations.mark_confirmed(SessionLocal, revocation_id)
    else:
        coding_revocations.record_failure(
            SessionLocal, revocation_id, error_code=err or "proxy_unreachable"
        )


def delete_link(db: Any, owner_id: str) -> None:
    """The owner's link goes, with any link of theirs to an earlier git host of the
    deployment, and the git sockets of their sessions close at once, which revokes their
    tokens. The bindings stay, unusable until a new link. Deleting a link that does not exist
    changes nothing and is not an error."""
    revocation_id: Optional[str] = None
    if tables_present():
        db.execute(sql_delete(CodingGitLink).where(CodingGitLink.owner_id == owner_id))
        revocation_id = _record_close(db, owner_id)
        db.commit()
    _close_recorded(owner_id, revocation_id)


# -- a workspace from a repository (section 2) ----------------------------------------------------


def prepare_binding(
    db: Any,
    owner_id: str,
    thread_id: str,
    repository: Any,
    branch: Any,
    base: Any,
    *,
    client: Optional[GitHubApp] = None,
) -> tuple[GitConfig, Any, Any, str, Optional[str], GitHubApp]:
    """The checks of a binding, in the contract's order, each with its fixed text."""
    config = _usable(owner_id)
    assert config.app is not None
    parsed = parse_repository(repository)
    name = default_branch_name(thread_id) if branch is None else branch
    if (
        parsed is None
        or not valid_ref_name(name)
        or len(config.branch_prefix + name) > MAX_REF_CHARS
        or (base is not None and not valid_ref_name(base, MAX_REF_CHARS))
    ):
        raise GitFailure(422, TEXT_INVALID)
    if parsed[0] != config.host.host:
        raise GitFailure(422, TEXT_OTHER_HOST)
    link = link_of(db, owner_id, config.host.host)
    if link is None:
        raise GitFailure(409, TEXT_LINK_FIRST)
    client = client or GitHubApp(config.app)
    full_name = f"{parsed[1]}/{parsed[2]}"
    try:
        installation = client.installation_id(full_name)
        access = client.access(
            installation,
            link.login,
            account_id=int(link.account_id),
            full_name=full_name,
        )
    except NotAvailable:
        raise GitFailure(422, TEXT_REPOSITORY) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    if not access.allows(FETCH):
        raise GitFailure(422, TEXT_REPOSITORY)
    full_branch = config.branch_prefix + name
    if full_branch == access.repository.default_branch:
        raise GitFailure(422, TEXT_DEFAULT_BRANCH)
    return config, installation, access.repository, full_branch, base, client


def open_clone_socket(
    config: GitConfig,
    client: GitHubApp,
    installation: int,
    repository: github_app.Repository,
    owner_id: str,
    branch: str,
) -> tuple[str, str]:
    """A read token for the clone, on a socket of its own: the socket's name and its key."""
    control = GitControl(config.control_dir)
    if not control.present():
        raise GitFailure(503, TEXT_UNAVAILABLE)
    try:
        token = client.mint(
            installation, {"contents": "read"}, repository_id=repository.id
        )
    except NotAvailable:
        raise GitFailure(422, TEXT_REPOSITORY) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    key = "clone-" + secrets.token_hex(16)
    answer = control.ask(
        {
            "op": "open",
            "key": key,
            "owner": owner_hash(owner_id),
            "grant": {
                "level": FETCH,
                "repository_id": repository.id,
                "full_name": repository.full_name,
                "upstream_name": token.full_name,
                "branch": branch,
                "token": token.token,
                "expires_at": token.expires_at,
            },
        }
    )
    if not answer or answer.get("ok") is not True or not answer.get("session"):
        revoke(config.app, [token.token, *_tokens(answer)])
        raise GitFailure(503, TEXT_UNAVAILABLE)
    return answer["session"], key


def close_clone_socket(config: GitConfig, key: str) -> None:
    """The clone ended: its socket closes and its token is revoked at once."""
    _close(GitControl(config.control_dir), {"op": "close_key", "key": key}, config.app)


def store_binding(
    db: Any,
    owner_id: str,
    thread_id: str,
    repository: github_app.Repository,
    branch: str,
    base_commit: str,
    *,
    host: str,
) -> Any:
    delete_binding(db, thread_id)
    binding = CodingWorkspaceRepository(
        thread_id=thread_id,
        owner_id=owner_id,
        host=host,
        repository_id=repository.id,
        full_name=repository.full_name,
        branch=branch,
        base_commit=base_commit,
        created_at=int(time.time()),
    )
    db.add(binding)
    db.commit()
    return binding


# -- pull requests from a workspace's branch (tasks T074; contracts/git-push.md, section 10) -------


def open_pull_request(
    db: Any,
    owner_id: str,
    thread_id: str,
    *,
    title: Any,
    body: Any = None,
    base: Any = None,
    draft: bool = False,
    client: Optional[GitHubApp] = None,
) -> dict[str, Any]:
    """A pull request from the workspace's own branch into ``base`` (the repository's default
    branch when it is left out), at the owner's request; an open one from that branch into that
    base is answered instead of a second one (``created`` false), also when another request
    opened it in between or when GitHub's answer to the opening was lost, so that a request can
    be repeated safely after a crash or a retry: ``created`` is true only when GitHub answered
    this request's opening.

    The checks run in the contract's order, each with its fixed text: git on and the owner
    permitted, the title and the base, the workspace's binding, the owner's link, the app's
    installation and the linked account's write access to the repository, a base other than the
    branch. Only then is a token minted, for this request alone, narrowed to the repository, to
    ``pull_requests`` (write) and to ``contents`` (read); it never reaches the git proxy, a
    session or the database, and it is revoked before the answer (INV-COD-25). The head is
    always the binding's branch: no request names another.
    """
    config = _usable(owner_id)
    assert config.app is not None
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title) > MAX_TITLE_CHARS
        or (
            body is not None
            and (not isinstance(body, str) or len(body) > MAX_BODY_CHARS)
        )
        or not isinstance(draft, bool)
    ):
        raise GitFailure(422, TEXT_TITLE)
    if base is not None and not valid_ref_name(base, MAX_REF_CHARS):
        raise GitFailure(422, TEXT_INVALID)
    binding = binding_of(db, thread_id, owner_id, config.host.host)
    if binding is None:
        raise GitFailure(409, TEXT_NOT_BOUND)
    link = link_of(db, owner_id, config.host.host)
    if link is None:
        raise GitFailure(409, TEXT_LINK_FIRST)
    client = client or GitHubApp(config.app)
    try:
        installation = client.installation_id(binding.full_name)
        access = client.access(
            installation,
            link.login,
            account_id=int(link.account_id),
            repository_id=binding.repository_id,
            full_name=binding.full_name,
        )
    except NotAvailable:
        raise GitFailure(422, TEXT_REPOSITORY_WRITE) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    if not access.allows(PUSH):
        raise GitFailure(422, TEXT_REPOSITORY_WRITE)
    head = binding.branch
    target = access.repository.default_branch if base is None else base
    if target == head:
        raise GitFailure(422, TEXT_PULL_BASE)
    try:
        # GitHub opens a pull request only for a token that can read its two branches: without
        # ``contents`` it refuses every one in a private repository (GAP-79).
        token = client.mint(
            installation,
            {"contents": "read", "pull_requests": "write"},
            repository_id=binding.repository_id,
        )
    except NotAvailable:
        # The installation covers the repository (the check above), so the app lacks the
        # permission, or the installation went in between.
        raise GitFailure(409, TEXT_PULL_REQUESTS) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    created = False
    try:
        found = client.find_pull_request(token.full_name, head, target, token.token)
        if found is None:
            try:
                found = client.open_pull_request(
                    token.full_name,
                    head=head,
                    base=target,
                    title=title,
                    body=body,
                    draft=draft,
                    token=token.token,
                )
                created = True
            except (PullRequestRefused, GitHubUnavailable) as failure:
                # Another request opened one from the branch since the look above (GitHub
                # refuses a second), or GitHub's answer to this one was lost after it may have
                # opened it: the one that is open is the answer, so that asking again never
                # opens a second pull request nor refuses the open one (INV-COD-25).
                if isinstance(failure, PullRequestRefused) and failure.kind != "exists":
                    raise
                found = client.find_pull_request(
                    token.full_name, head, target, token.token
                )
                if found is None:
                    raise
    except PullRequestRefused as refusal:
        status, text = PULL_REFUSALS.get(refusal.kind, (422, TEXT_PULL_REFUSED))
        raise GitFailure(status, text) from None
    except NotAvailable:
        raise GitFailure(422, TEXT_REPOSITORY_WRITE) from None
    except GitHubUnavailable:
        raise GitFailure(503, TEXT_UNAVAILABLE) from None
    finally:
        client.revoke(token.token)
    return {
        "number": found.number,
        "url": found.url,
        "head": found.head,
        "base": found.base,
        "draft": found.draft,
        "created": created,
    }
