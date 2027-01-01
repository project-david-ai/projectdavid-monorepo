"""``projectdavid-code``: the reference command-line client of the coding agent.

A thin layer over the SDK (spec 016, contracts/clients-and-self-hosting.md, sections 2, 3 and 5;
research D34). It packs the repository that it starts in, imports it as the workspace of a thread,
starts a coding Run on Core and shows the Run's coding events as they arrive: each command and its
output, each edit as a diff, and the model's text. At the end it exports the workspace's diff,
shows its summary and applies it to the local checkout with ``git apply`` only after the user
confirms. It never commits or pushes. With ``--push`` the session itself pushes its own branch on
GitHub (phase 2c), and the CLI prints that branch instead of applying a diff; with
``--pull-request`` as well, it then asks the platform to open a pull request from that branch
(tasks T074). With ``--approve`` the Run waits before each command and each change: the CLI
shows what the call would do, asks, and tells the platform the answer (tasks T045). In a terminal,
a line typed while the Run works is a message to the agent, which reads it after its current step
(steering, tasks T079); messages that came too late for the Run are offered as the next request.
With ``--explore`` the agent may send read-only explorers to answer questions about the code in
parallel (tasks T081); the CLI shows what each explorer runs, marked with its number. With
``--allow-host`` the owner adds an exact host to the session's allow-list, and with
``--credential`` the platform's egress proxy adds the owner's stored credential for that host to
the session's requests for it (tasks T047): the credential is stored apart (``client.
network_credentials``), never typed here, and the session never holds it.

The work runs in Core's session sandbox, never on this machine. The same command works against
the hosted platform and a self-hosted Core: the base URL and the key are the SDK's settings
(``ENTITIES_BASE_URL``, ``ENTITIES_API_KEY``), from the environment that the command was started
with and never from a ``.env`` file. It starts in ``projectdavid_code``, which sees to that.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import io
import itertools
import json
import logging
import os
import queue
import re
import shutil
import signal
import stat
import subprocess  # nosec B404 - git runs with fixed argument lists, never through a shell
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    AsyncGenerator,
    Callable,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    TextIO,
    Tuple,
    TypeVar,
    Union,
)

import httpx

from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid.clients.workspaces_client import WorkspaceTooLarge
from projectdavid.entity import Entity, MissingAPIKeyError
from projectdavid.events import (
    CodingApprovalEvent,
    CodingCallEvent,
    CodingEditEvent,
    CodingExploreEvent,
    CodingOutputEvent,
    CodingResultEvent,
    CodingSteeringEvent,
    CodingStreamEvent,
    CodingTasksEvent,
    ContentEvent,
    StreamEvent,
    WebStatusEvent,
)

PROG = "projectdavid-code"
#: What the command's Assistants are called on the platform, before the name of their declaration.
AGENT_NAME = "Weaver-SDK"
#: The metadata that tells the command's Assistants from their owner's other ones, whatever their
#: name: the command looks for its own by it, and another client can leave them out of its lists.
MADE_BY = {"created_by": PROG}
#: The model when ``--model`` is left out (else the one last used with the deployment).
MODEL_ENV = "PROJECTDAVID_CODE_MODEL"
#: Where the CLI keeps what it remembers; default ``$XDG_STATE_HOME/projectdavid-code``.
HOME_ENV = "PROJECTDAVID_CODE_HOME"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130
#: A pull request's title and text as the platform takes them (contracts/git-push.md, section 10).
PULL_TITLE_CHARS = 256
PULL_BODY_CHARS = 65536

#: Core sends a keepalive on a Run's stream every 15 seconds: a longer silence is a lost
#: connection, which the SDK's transport reports after this many seconds.
STREAM_TIMEOUT = 600.0
#: A Run's status and its workspace may still be settling for a moment after the stream ends.
SETTLE_SECONDS = 15.0
SETTLE_STEP = 0.5

INSTRUCTIONS = (
    "You work on the user's repository, which is your coding workspace. Do what the user asks "
    "and check your work with the project's own tests where it has them. End with a short "
    "summary for the user."
)

#: The workspace's directory in Core's coding sessions (the default coding environment's).
WORKSPACE = "/workspace"
#: The arguments of a call to an MCP server that its line shows; a question shows all of them.
SHOWN_ARGUMENTS = 200
#: The skills that the line about them names.
SHOWN_SKILLS = 10
#: How a task of the model's list stands, as the terminal marks it.
TASK_MARKS = {"done": "[x]", "in_progress": "[~]", "todo": "[ ]"}
#: The blank lines in a row that a call shows, and the blanks in a row on a line: of more it says how
#: many there are, because they can push what stands behind them, or above them, out of sight.
SHOWN_BLANK_LINES = 3
SHOWN_BLANKS = 80
#: A question about a call of more lines or characters than these says how many it has.
LONG_LINES = 20
LONG_CHARS = 1500
TEXT_ONE_MODE = "Choose one of --approve and --plan."
TEXT_START = (
    f"start this command as `{PROG}`, the program that pip installs with the SDK."
)
#: How often the lines typed while a Run works are looked for and sent (steering, tasks T079).
TYPED_POLL = 0.1
TEXT_STEERING = (
    "Type a line and press Enter to send it to the agent while it works: it reads it after its "
    "current step."
)
TEXT_STEERING_APPROVE = (
    "At a question, y runs the call; any other answer declines it, and an answer other than n "
    "is also sent to the agent."
)

_RUNNING = frozenset({"queued", "pending", "in_progress", "processing", "retrying"})
_BUSY = "The workspace is in use."
_THREAD_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: A remote of a repository on a GitHub host: github.com, a GHE.com subdomain or a GitHub
#: Enterprise Server (Core says which one the deployment serves; tasks T072).
_GITHUB_REMOTE = re.compile(
    r"""
    (?: https:// (?: [^@/\s]+ @ )? (?P<web> [A-Za-z0-9.-]+ ) /    # a credential is never kept
      | ssh:// [A-Za-z0-9._-]+ @ (?P<ssh> [A-Za-z0-9.-]+ ) (?: : [0-9]{1,5} )? /
      | [A-Za-z0-9._-]+ @ (?P<scp> [A-Za-z0-9.-]+ ) :
    )
    (?P<owner> [A-Za-z0-9][A-Za-z0-9-]{0,38} ) / (?P<name> [A-Za-z0-9._-]{1,100}? )
    (?: \.git )? /?
    """,
    re.VERBOSE,
)
#: The git host of a deployment that names no other.
GITHUB = "github.com"

T = TypeVar("T")


class CodeError(Exception):
    """A failure the CLI reports in one sentence, with the exit code it ends with."""

    def __init__(self, message: str, code: int = EXIT_FAILED) -> None:
        super().__init__(message)
        self.code = code


# -- what the CLI remembers ----------------------------------------------------------------------


def state_home(environ: Mapping[str, str]) -> Path:
    """The directory of the CLI's state: ``PROJECTDAVID_CODE_HOME``, else the XDG state home."""
    chosen = environ.get(HOME_ENV)
    if chosen:
        return Path(chosen)
    base = environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / PROG


class State:
    """What the CLI remembers between runs, in a file of the user's own (mode 0600).

    Per deployment (its base URL with a hash of the key, so that two accounts never share an
    entry): the model last used, the Assistant of each kind of coding declaration, and for each
    local directory the thread that ``--continue`` carries on. Per thread, the last diff that was
    exported and the last one that was applied, under ``diffs/``.

    Each thing is saved as soon as it is remembered, on top of what the file holds by then: runs
    that overlap keep what the others remembered, and a run whose terminal closes loses nothing.
    """

    VERSION = 1

    def __init__(self, home: Path, base_url: str, api_key: str) -> None:
        self.home = home
        self.file = home / "state.json"
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        self.deployment = f"{base_url.rstrip('/')} {digest}"
        # The ACP mode reads and changes the state from more than one thread.
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if (
            not isinstance(data, dict)
            or data.get("version") != self.VERSION
            or not isinstance(data.get("deployments"), dict)
        ):
            return {"version": self.VERSION, "deployments": {}}
        return data

    def _entry(self) -> Dict[str, Any]:
        deployments = self._data["deployments"]
        entry = deployments.get(self.deployment)
        if not isinstance(entry, dict):
            entry = deployments[self.deployment] = {}
        for key in ("assistants", "threads"):
            if not isinstance(entry.get(key), dict):
                entry[key] = {}
        return entry

    def _remember(self, change: Dict[str, str], section: Optional[str] = None) -> None:
        with self._lock:
            self._data = self._load()
            entry = self._entry()
            (entry if section is None else entry[section]).update(change)
            self._save()

    @property
    def model(self) -> Optional[str]:
        with self._lock:
            value = self._entry().get("model")
        return value if isinstance(value, str) and value else None

    def remember_model(self, model: str) -> None:
        self._remember({"model": model})

    def assistant(self, kind: str) -> Optional[str]:
        with self._lock:
            value = self._entry()["assistants"].get(kind)
        return value if isinstance(value, str) and value else None

    def remember_assistant(self, kind: str, assistant_id: str) -> None:
        self._remember({kind: assistant_id}, "assistants")

    def thread(self, directory: Path) -> Optional[str]:
        with self._lock:
            value = self._entry()["threads"].get(str(directory))
        return value if isinstance(value, str) and _THREAD_ID.fullmatch(value) else None

    def remember_thread(self, directory: Path, thread_id: str) -> None:
        if not _THREAD_ID.fullmatch(thread_id):
            raise CodeError(
                f"The deployment answered an unexpected thread id: {thread_id!r}"
            )
        self._remember({str(directory): thread_id}, "threads")

    def diff_file(self, thread_id: str, *, applied: bool = False) -> Path:
        """Where the thread's last exported (or last applied) diff is kept."""
        if not _THREAD_ID.fullmatch(thread_id):
            raise CodeError(f"Not a thread id: {thread_id!r}")
        suffix = ".applied.diff" if applied else ".diff"
        return self.home / "diffs" / f"{thread_id}{suffix}"

    def _save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, scratch = tempfile.mkstemp(
            dir=self.home, prefix=".state-", suffix=".json"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(self._data, out, indent=2, sort_keys=True)
                out.write("\n")
            os.replace(scratch, self.file)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(scratch)
            raise


def write_private(path: Path, content: bytes) -> None:
    """Write ``content`` to ``path``, readable by the user alone, replacing it in one step."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, scratch = tempfile.mkstemp(dir=path.parent, prefix=".diff-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(content)
        os.replace(scratch, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(scratch)
        raise


# -- git on the local checkout -------------------------------------------------------------------


def _git(
    arguments: List[str],
    directory: Path,
    environ: Optional[Mapping[str, str]] = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 B607 - git with a fixed argument list, no shell
        ["git", *arguments],
        cwd=directory,
        capture_output=True,
        check=False,
        env=None if environ is None else dict(environ),
    )


def _out(result: subprocess.CompletedProcess) -> str:
    return os.fsdecode(result.stdout).strip() if result.returncode == 0 else ""


def _err(result: subprocess.CompletedProcess) -> str:
    return os.fsdecode(result.stderr).strip() or f"git exited with {result.returncode}"


def find_root(directory: Path) -> Tuple[Path, bool]:
    """The repository's top directory and True; the directory itself and False outside git."""
    try:
        found = _git(["rev-parse", "--show-toplevel"], directory)
    except OSError:
        return directory, False
    top = _out(found)
    return (Path(top), True) if top else (directory, False)


def github_origin(root: Path) -> Optional[Tuple[str, Optional[str]]]:
    """``<host>/<owner>/<name>`` of the checkout's remote, and the base of the session's branch.

    The remote is the current branch's upstream remote, else ``origin``. The base is the upstream
    branch when there is one; otherwise ``None``, and Core starts from the repository's default
    branch.
    """
    try:
        branch = _out(_git(["symbolic-ref", "--quiet", "--short", "HEAD"], root))
        remote, base = "origin", None
        if branch:
            configured = _out(
                _git(["config", "--get", f"branch.{branch}.remote"], root)
            )
            merge = _out(_git(["config", "--get", f"branch.{branch}.merge"], root))
            if configured and configured != ".":
                remote = configured
                if merge.startswith("refs/heads/"):
                    base = merge[len("refs/heads/") :]
        url = _out(_git(["remote", "get-url", remote], root))
    except OSError:
        return None
    match = _GITHUB_REMOTE.fullmatch(url)
    if not match:
        return None
    host = (match["web"] or match["ssh"] or match["scp"]).lower()
    return f"{host}/{match['owner']}/{match['name']}", base


def diff_summary(root: Path, diff: Path) -> str:
    """``git apply --stat --summary`` of the diff: the files, their lines, created and deleted."""
    try:
        shown = _git(["apply", "--stat", "--summary", str(diff)], root)
    except OSError:
        return ""
    return os.fsdecode(shown.stdout).rstrip() if shown.returncode == 0 else ""


@contextlib.contextmanager
def _on_interrupt(handler: Any) -> Iterator[None]:
    """Ctrl-C goes to ``handler`` until the block is over."""
    try:
        previous = signal.signal(signal.SIGINT, handler)
    except ValueError:  # not the main thread, which alone gets it
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def _uninterrupted() -> contextlib.AbstractContextManager[None]:
    """Ctrl-C waits until the block is over: a diff is never left half taken back."""
    return _on_interrupt(signal.SIG_IGN)


def journal_of(record: Path) -> Path:
    """Where an apply notes the diff that it applies, beside ``record`` (the thread's applied
    diff), until that diff becomes the record."""
    return record.with_name(record.name + ".applying")


def aside_of(record: Path) -> Path:
    """Where the record waits while its diff is taken back and the next one is applied."""
    return record.with_name(record.name + ".taken")


def _dropped(journal: Optional[Path], reason: str) -> str:
    if journal is not None:
        journal.unlink(missing_ok=True)
    return reason


def apply_diff(
    root: Path,
    diff: Path,
    previous: Optional[Path],
    *,
    environ: Optional[Mapping[str, str]] = None,
    record: Optional[Path] = None,
) -> Optional[str]:
    """Apply ``diff`` to the checkout: ``None`` once applied, otherwise why not.

    A workspace's diff holds every change since its import (contracts/workspace-session.md,
    section 2), so a diff of the same thread that was applied before (``previous``) is taken back
    first and put back when the new one does not apply. Each ``git apply`` applies all of its
    patch or none of it, so a refusal leaves the checkout as it was.

    With ``record`` (where the thread's applied diff is kept; ``previous`` is then that record or
    ``None``), applying is safe to repeat after a crash: the diff is noted beside the record
    before anything changes, the record is set aside once its diff is taken back, and the note
    becomes the record in one step once the new diff is applied, all while Ctrl-C waits. What a
    crash between the steps leaves, :func:`settle_apply` works out before the next apply.
    """
    if record is not None and previous is not None and previous != record:
        raise ValueError("previous must be the record")
    journal = None if record is None else journal_of(record)
    aside = None if record is None else aside_of(record)
    with _uninterrupted():
        try:
            if journal is not None:
                write_private(journal, diff.read_bytes())
            if previous is not None:
                check = _git(["apply", "--check", "-R", str(previous)], root, environ)
                if check.returncode != 0:
                    return _dropped(
                        journal,
                        "the files that the last applied diff changed have changed since: "
                        + _err(check),
                    )
                taken = _git(["apply", "-R", str(previous)], root, environ)
                if taken.returncode != 0:
                    return _dropped(journal, _err(taken))
                if aside is not None:
                    os.replace(previous, aside)
                    previous = aside
            for step in (["apply", "--check", str(diff)], ["apply", str(diff)]):
                done = _git(step, root, environ)
                if done.returncode != 0:
                    reason = _err(done)
                    if previous is not None:
                        back = _git(["apply", str(previous)], root, environ)
                        if back.returncode != 0:
                            return (
                                reason
                                + f"; and the diff applied before could not be put "
                                f"back ({_err(back)}): it is at {previous}"
                            )
                        if aside is not None and record is not None:
                            os.replace(aside, record)
                    return _dropped(journal, reason)
            if journal is not None and record is not None:
                os.replace(journal, record)
                if aside is not None:
                    aside.unlink(missing_ok=True)
        except OSError as exc:
            return f"git could not be run: {exc}"
    return None


def settle_apply(
    root: Path, record: Path, *, environ: Optional[Mapping[str, str]] = None
) -> Optional[str]:
    """What an apply that stopped half way left, settled before the next one: a note for the
    user, or ``None`` when there was nothing to settle.

    :func:`apply_diff`'s note beside ``record`` outlives an apply only when it stopped between
    its steps (a crash, or a diff taken back that could not be put back). Where the record is
    tells which steps can have run, and git's checks which did: the noted diff becomes the record
    once it is applied, the record stays while its diff is, and when neither is and the
    recorded diff was taken back, no diff counts as applied, so that the next one applies whole.
    """
    journal, aside = journal_of(record), aside_of(record)
    if not journal.is_file():
        if aside.is_file() and record.is_file():
            aside.unlink()  # the apply ended; only this step was left
        return None

    def applies(*arguments: str) -> bool:
        return _git(["apply", "--check", *arguments], root, environ).returncode == 0

    applied = "the diff it applied counts as applied"
    nothing = "it had changed nothing"
    none = "it had taken back the diff applied before, so none counts as applied"
    with _uninterrupted():
        try:
            if aside.is_file():
                # The record's diff was taken back; the noted one may have been applied since,
                # or the record's put back.
                if applies("-R", str(journal)):
                    os.replace(journal, record)
                    aside.unlink()
                    return applied
                journal.unlink()
                if applies("-R", str(aside)):
                    os.replace(aside, record)
                    return nothing
                if applies(str(aside)):
                    aside.unlink()
                    return none
                # Its files changed since: back as the record, and the next apply says so.
                os.replace(aside, record)
                return None
            if record.is_file():
                # Nothing was applied yet: the record's diff is applied, or was just taken back.
                journal.unlink()
                if applies("-R", str(record)):
                    return nothing
                if applies(str(record)):
                    record.unlink()
                    return none
                return None
            if applies("-R", str(journal)):
                os.replace(journal, record)
                return applied
            journal.unlink()
            return nothing
        except OSError as exc:
            return f"git could not be run: {exc}"


@dataclass(frozen=True)
class FileChange:
    """One file that a diff changes, as :func:`preview_diff` works it out."""

    #: The file's path in the checkout, with ``/`` between its parts.
    path: str
    #: Its bytes before and after (a link's target for a symbolic link); ``None``: no file.
    before: Optional[bytes]
    after: Optional[bytes]
    #: Whether it is a regular file on both sides, its executable bit unchanged.
    plain: bool


def _named(directory: Path, patch: Path, environ: Mapping[str, str]) -> List[str]:
    """The paths that ``patch`` names, both sides of a rename included."""
    listed = _git(["apply", "--numstat", "-z", str(patch)], directory, environ)
    if listed.returncode != 0:
        raise ValueError(_err(listed))
    fields = os.fsdecode(listed.stdout).split("\0")
    names: List[str] = []
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if not entry:
            continue
        counts = entry.split("\t", 2)
        if len(counts) != 3:
            raise ValueError(f"git listed {entry!r}")
        if counts[2]:
            names.append(counts[2])
        else:  # a rename: its two paths follow
            names.extend(fields[index : index + 2])
            index += 2
    return names


def _inside(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return bool(parts) and not PurePosixPath(name).is_absolute() and ".." not in parts


def _file(path: Path) -> Tuple[Optional[bytes], Optional[int]]:
    try:
        status = path.lstat()
    except FileNotFoundError:
        return None, None
    if stat.S_ISLNK(status.st_mode):
        return os.fsencode(os.readlink(path)), status.st_mode
    if not stat.S_ISREG(status.st_mode):
        return None, None
    return path.read_bytes(), status.st_mode


def preview_diff(
    root: Path, diff: Path, previous: Optional[Path]
) -> Tuple[List[FileChange], Optional[str]]:
    """What :func:`apply_diff` would make of each file it touches, worked out on copies.

    Returns the changes and ``None``, or no changes and why the diff would not apply. The
    checkout is only read: the files that the diffs name are copied to a scratch directory, and
    the same ``git apply`` steps run there.
    """
    scratch = Path(tempfile.mkdtemp(prefix=f"{PROG}-"))
    try:
        # git must not take the scratch directory for part of a repository around it.
        environ = dict(
            os.environ, GIT_CEILING_DIRECTORIES=os.path.realpath(scratch.parent)
        )
        names: List[str] = []
        for patch in (diff, previous):
            if patch is not None:
                for name in _named(scratch, patch, environ):
                    if not _inside(name):
                        return [], f"the diff names a path outside the checkout: {name}"
                    if name not in names:
                        names.append(name)
        for name in names:
            source, copy = root / name, scratch / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            if source.is_symlink():
                os.symlink(os.readlink(source), copy)
            elif source.is_file():
                shutil.copy2(source, copy)
        refused = apply_diff(scratch, diff, previous, environ=environ)
        if refused is not None:
            return [], refused
        changes: List[FileChange] = []
        for name in names:
            before, before_mode = _file(root / name)
            after, after_mode = _file(scratch / name)
            if before == after and before_mode == after_mode:
                continue
            modes = [mode for mode in (before_mode, after_mode) if mode is not None]
            plain = all(stat.S_ISREG(mode) for mode in modes) and (
                len({bool(mode & stat.S_IXUSR) for mode in modes}) == 1
                if len(modes) == 2
                else not any(mode & stat.S_IXUSR for mode in modes)
            )
            changes.append(FileChange(name, before, after, plain))
        return changes, None
    except (OSError, ValueError) as exc:
        return [], f"the diff could not be tried on copies of the files: {exc}"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# -- the coding agent on Core ---------------------------------------------------------------------


@dataclass(frozen=True)
class Declaration:
    """The coding tool that the Run's Assistant declares (contracts/coding-tools.md, section 1)."""

    mode: str = "build"
    network: bool = False
    push: bool = False
    explore: bool = False
    #: Exact host names that the owner adds to the session's allow-list (tasks T047).
    hosts: Tuple[str, ...] = ()
    #: Hosts whose requests carry the owner's stored credential, added by the egress proxy.
    credentials: Tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        """The name of this declaration among the CLI's Assistants, such as ``build+network``."""
        parts = [self.mode]
        if self.network:
            parts.append("network")
        if self.push:
            parts.append("push")
        if self.explore:
            parts.append("explore")
        if self.hosts:
            parts.append("hosts-" + _digest(self.hosts))
        if self.credentials:
            parts.append("credentials-" + _digest(self.credentials))
        return "+".join(parts)

    def tool(self) -> Dict[str, Any]:
        tool: Dict[str, Any] = {"type": "coding", "mode": self.mode}
        if self.network:
            tool["network"] = "allowlist"
        if self.hosts:
            tool["allowed_hosts"] = sorted(self.hosts)
        if self.credentials:
            tool["credentials"] = sorted(self.credentials)
        if self.push:
            tool["git"] = "push"
        if self.explore:
            tool["explore"] = True
        return tool

    def declared_by(self, tools: Any) -> bool:
        """Whether ``tools`` (an Assistant's) declare exactly this coding tool."""
        coding = [
            tool
            for tool in (tools if isinstance(tools, list) else [])
            if isinstance(tool, dict) and tool.get("type") == "coding"
        ]
        if len(coding) != 1:
            return False
        tool = coding[0]
        return (
            tool.get("mode") == self.mode
            and (tool.get("network", "none") == "allowlist") == self.network
            and (tool.get("git", "none") == "push") == self.push
            and (tool.get("explore") is True) == self.explore
            and _listed(tool.get("allowed_hosts")) == sorted(self.hosts)
            and _listed(tool.get("credentials")) == sorted(self.credentials)
            and tool.get("environment") in (None, "standard")
        )


def _listed(value: Any) -> Optional[List[str]]:
    """The sorted names of a declared list: ``[]`` when it is absent, ``None`` when it is not a
    list of text (no declaration equals that)."""
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return sorted(value)
    return None


def _digest(names: Tuple[str, ...]) -> str:
    """A short name for a set of hosts, in the name of an Assistant that declares them."""
    return hashlib.sha256(",".join(sorted(names)).encode("utf-8")).hexdigest()[:8]


#: An exact host name, as the platform's allow-list holds one: lower case, at least one dot,
#: labels of letters, digits and hyphens, and a last label that is not a number.
HOST_NAME = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
)


def hosts_of(values: Optional[List[str]], flag: str) -> Tuple[str, ...]:
    """The exact host names that an option was given, lower case, sorted, without repeats.

    A value that is not a host name is refused without being repeated: someone who gives
    ``--credential`` a secret by mistake must not see it echoed.
    """
    names = set()
    for value in values or []:
        name = value.strip().lower() if isinstance(value, str) else ""
        if (
            not HOST_NAME.fullmatch(name)
            or len(name) > 253
            or name.rsplit(".", 1)[-1].isdigit()
        ):
            raise CodeError(
                f"{flag} takes the exact name of a host, such as registry.example.com "
                "(never a secret: store a credential with the SDK's network_credentials).",
                EXIT_USAGE,
            )
        names.add(name)
    return tuple(sorted(names))


def declaration_of(options: argparse.Namespace, mode: str) -> Declaration:
    """The coding tool that the options ask for: its hosts and credentials make it a network
    session, whether or not ``--network`` was given."""
    hosts = hosts_of(getattr(options, "allow_host", None), "--allow-host")
    credentials = hosts_of(getattr(options, "credential", None), "--credential")
    return Declaration(
        mode=mode,
        network=bool(options.network or hosts or credentials),
        push=bool(getattr(options, "push", False)),
        explore=bool(getattr(options, "explore", False)),
        hosts=hosts,
        credentials=credentials,
    )


def _status_of(response: Optional[httpx.Response]) -> Tuple[Optional[int], str]:
    if response is None:
        return None, ""
    detail = ""
    with contextlib.suppress(Exception):
        body = response.json()
        if isinstance(body, dict):
            found = body.get("detail") or body.get("error") or body.get("message")
            if isinstance(found, str):
                detail = found
            elif isinstance(found, dict) and isinstance(found.get("message"), str):
                detail = found["message"]
    return response.status_code, detail


def _busy(exc: httpx.HTTPStatusError) -> bool:
    code, detail = _status_of(exc.response)
    return code == 409 and detail == _BUSY


def _declares(assistant: Any, declaration: Declaration) -> bool:
    """Whether a Run of ``assistant`` works as ``declaration`` says."""
    return bool(assistant.agent_mode) and declaration.declared_by(assistant.tools)


def _by_command(assistant: Any) -> bool:
    """Whether the command made ``assistant``. Its mark says so; an earlier version set none, and
    its Assistants are told by the command's own instructions and their one tool."""
    metadata = assistant.meta_data or {}
    if "created_by" in metadata:
        return metadata["created_by"] == PROG
    return assistant.instructions == INSTRUCTIONS and len(assistant.tools or []) == 1


class CodingAgent:
    """The CLI's work apart from its terminal: the Assistant, the thread and its workspace, the
    Run and its events, and the diff. The CLI's ACP mode (tasks T046) drives the same steps.
    """

    def __init__(
        self,
        client: Entity,
        state: State,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.state = state
        self._sleep = sleep
        self._choosing = threading.Lock()

    def assistant(self, declaration: Declaration, model: str) -> str:
        """The command's Assistant for ``declaration``: one for each declaration and owner.

        The one that this machine remembers serves again. Where it remembers none (a new machine,
        a state folder that is gone), the one that the command made before is looked for among the
        owner's Assistants, and only where there is none is one made. A Run takes its model from
        the request (``model``), so one Assistant serves every model.
        """
        with self._choosing:  # an editor's sessions may begin at the same moment
            known = self.state.assistant(declaration.kind)
            found = self._serving(known, declaration) or self._made_before(declaration)
            if found is None:
                found = self.client.assistants.create_assistant(
                    model=model,
                    name=f"{AGENT_NAME} ({declaration.kind})",
                    instructions=INSTRUCTIONS,
                    tools=[declaration.tool()],
                    meta_data=dict(MADE_BY),
                    agent_mode=True,
                )
            else:
                self._bring_up_to_date(found, declaration)
            if found.id != known:
                self.state.remember_assistant(declaration.kind, found.id)
            return found.id

    def _serving(self, known: Optional[str], declaration: Declaration) -> Any:
        """The Assistant with the id ``known``, while it is there and declares the same tool."""
        if not known:
            return None
        try:
            found = self.client.assistants.retrieve_assistant(known)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            return None
        return found if _declares(found, declaration) else None

    def _made_before(self, declaration: Declaration) -> Any:
        """The newest of the owner's Assistants that the command made for ``declaration``."""
        try:
            owned = self.client.assistants.list()
        except ValueError:
            # The list holds an Assistant that this version of the SDK cannot read.
            return None
        return max(
            (one for one in owned if _declares(one, declaration) and _by_command(one)),
            key=lambda one: (one.created_at, one.id),
            default=None,
        )

    def _bring_up_to_date(self, found: Any, declaration: Declaration) -> None:
        """Give an Assistant of an earlier version the mark, and today's name where it still has
        the one that version gave it: a name that its owner chose stays. It serves without.
        """
        updates: Dict[str, Any] = {}
        metadata = found.meta_data or {}
        if "created_by" not in metadata:
            updates["meta_data"] = {**metadata, **MADE_BY}
        if found.name == f"{PROG} ({declaration.kind})":
            updates["name"] = f"{AGENT_NAME} ({declaration.kind})"
        if updates:
            with contextlib.suppress(Exception):
                self.client.assistants.update_assistant(found.id, **updates)

    def new_thread(
        self,
        directory: Path,
        *,
        repository: Optional[Tuple[str, Optional[str]]] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """A thread whose workspace is ``directory`` packed (or, with ``repository``, a clone).

        ``repository`` is ``(github.com/<owner>/<name>, base)`` for a workspace cloned from
        GitHub (phase 2c), whose session pushes its own branch. The thread is remembered for
        ``--continue`` once its workspace exists.
        """
        thread = self.client.threads.create_thread()
        try:
            if repository is not None:
                name, base = repository
                status = self.client.workspaces.create_from_repository(
                    thread.id, name, base=base
                )
            else:
                status = self.client.workspaces.upload_directory(
                    thread.id, str(directory)
                )
        except Exception:
            # A thread without its workspace is of no use: it goes (best effort) with the error.
            with contextlib.suppress(Exception):
                self.client.threads.delete_thread(thread.id)
            raise
        self.state.remember_thread(directory, thread.id)
        return thread.id, status

    def start_run(
        self, thread_id: str, assistant_id: str, prompt: str, model: str
    ) -> Tuple[str, str]:
        """The user's message on the thread and a Run for it: their ids."""
        message = self.client.messages.create_message(
            thread_id=thread_id, content=prompt, assistant_id=assistant_id, role="user"
        )
        run = self.client.runs.create_run(
            assistant_id=assistant_id, thread_id=thread_id, model=model
        )
        return message.id, run.id

    async def events(
        self,
        *,
        thread_id: str,
        assistant_id: str,
        message_id: str,
        run_id: str,
        model: str,
    ) -> AsyncGenerator[StreamEvent, None]:
        """The Run's stream as the SDK's typed events (those of ``stream_events``).

        The Run keeps running when its stream closes (tasks T080): a lost connection is followed
        again after the last frame read, and closing this generator leaves the Run going. Only
        ``cancel`` stops it.
        """
        mapper = SynchronousInferenceStream(self.client.inference)
        mapper.setup(
            thread_id=thread_id,
            assistant_id=assistant_id,
            message_id=message_id,
            run_id=run_id,
        )
        chunks = self.client.inference.stream_inference_response(
            model=model,
            thread_id=thread_id,
            message_id=message_id,
            run_id=run_id,
            assistant_id=assistant_id,
            timeout=STREAM_TIMEOUT,
            keep_running=True,
        )
        try:
            async for chunk in chunks:
                if not isinstance(chunk, dict) or chunk.get("type") == "call_arguments":
                    continue
                if chunk.get("type") != "web_media":
                    chunk["run_id"] = run_id
                # The same mapping as stream_events: one source of truth for the event types.
                event = mapper._map_chunk_to_event(chunk)
                if event is not None:
                    yield event
        finally:
            await chunks.aclose()

    def cancel(self, run_id: str) -> bool:
        """Cancel the Run (best effort): False when the platform could not be told."""
        try:
            self.client.runs.cancel_run(run_id)
        except httpx.HTTPStatusError as exc:
            # A Run that has ended already is not cancelled again (400).
            return exc.response.status_code == 400
        except httpx.HTTPError:
            return False
        return True

    def outcome(self, run_id: str) -> Tuple[str, Optional[str]]:
        """The Run's final status and its error, once Core has recorded them."""
        waited = 0.0
        while True:
            run = self.client.runs.retrieve_run(run_id)
            status = str(getattr(run.status, "value", run.status))
            if status not in _RUNNING or waited >= SETTLE_SECONDS:
                return status, run.last_error
            self._sleep(SETTLE_STEP)
            waited += SETTLE_STEP

    def settled(self, call: Callable[[], T]) -> T:
        """``call`` retried while the workspace's session is still closing (409, in use)."""
        waited = 0.0
        while True:
            try:
                return call()
            except httpx.HTTPStatusError as exc:
                if not _busy(exc) or waited >= SETTLE_SECONDS:
                    raise
            self._sleep(SETTLE_STEP)
            waited += SETTLE_STEP

    def diff(self, thread_id: str) -> bytes:
        """The workspace's changes since its import, byte for byte."""
        return self.settled(
            lambda: self.client.workspaces.download_diff_bytes(thread_id)
        )

    def workspace(self, thread_id: str) -> Optional[Dict[str, Any]]:
        return self.settled(lambda: self.client.workspaces.retrieve(thread_id))

    def open_pull_request(self, thread_id: str, prompt: str) -> Dict[str, Any]:
        """A pull request from the workspace's own branch into the repository's default branch,
        opened by the platform (or the one already open): its title is the request's first line
        and its text the request.
        """
        title, body = pull_request_text(prompt)
        return self.client.workspaces.open_pull_request(thread_id, title, body=body)

    def decide(self, action_id: str, approve: bool) -> bool:
        """Approve or decline a call that waits for the user (approve mode, tasks T045).

        False when the call no longer waits: its time ran out, or it was decided already.
        """
        try:
            self.client.actions.decide_coding_call(action_id, approve=approve)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (404, 409):
                return False
            raise
        return True

    def steer(self, run_id: str, text: str) -> str:
        """Send the user's message to the Run while it works (tasks T079): its id."""
        return str(self.client.runs.steer(run_id, text)["id"])

    def linked_host(self) -> Optional[str]:
        """The git host of the owner's linked account, which is the deployment's; None without
        a link or when Core cannot say."""
        try:
            link = self.client.git.retrieve_github_link()
        except httpx.HTTPError:
            return None
        host = link.get("host") if isinstance(link, dict) else None
        return host if isinstance(host, str) and host else None


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def pull_request_text(prompt: str) -> Tuple[str, str]:
    """The title and the text of the pull request that ``--pull-request`` opens for ``prompt``."""
    text = prompt.strip()
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return _cut(first, PULL_TITLE_CHARS), _cut(text, PULL_BODY_CHARS)


# -- the terminal ---------------------------------------------------------------------------------


#: What a terminal acts on instead of showing: the control characters other than a tab and a line
#: feed, and the ones that change the order in which text is shown.
_CONTROLS = re.compile(r"\r\n|[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def visible(text: str) -> str:
    """``text`` with what a terminal would act on written out (``\\x1b``).

    The model, a command, a file's name or its text may hold sequences that move the cursor,
    clear a line or hide and reorder text: shown raw, they could change what the user believes to
    be asked or to apply.
    """
    return _CONTROLS.sub(
        lambda found: (
            "\n"
            if found[0] == "\r\n"
            else found[0].encode("unicode_escape").decode("ascii")
        ),
        text,
    )


#: What is shown as nothing, or as a blank, though it counts as printable: the letters, marks and
#: selectors that Unicode lets a program leave out, and the empty Braille pattern.
_UNSEEN = re.compile(
    r"[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    r"\U000e0100-\U000e01ef]"
)
_NOT_ASCII = re.compile(r"[^\t\n\x20-\x7e]")
_BLANKS = re.compile(rf"[ \t]{{{SHOWN_BLANKS + 1},}}")


def _written_out(found: "re.Match[str]") -> str:
    char = found[0]
    if char.isprintable() and not _UNSEEN.match(char):
        return char
    return char.encode("unicode_escape").decode("ascii")


def exact(text: Optional[str]) -> str:
    """``text`` as the user reads it who decides on a call: all of it (contracts/coding-tools.md, 7).

    What nobody would see in it is written out (``\\u200b``, ``\\xa0``, ``\\r``), so that it cannot
    say one thing and do another, and a long blank stretch is named instead of shown.
    """
    lines: List[str] = []
    written = _NOT_ASCII.sub(_written_out, text or "").split("\n")
    for blank, run in itertools.groupby(written, key=lambda line: not line.strip()):
        same = list(run)
        if blank and len(same) > SHOWN_BLANK_LINES:
            same = [f"[{len(same)} blank lines]"]
        lines += same
    return _BLANKS.sub(lambda found: f"[{len(found[0])} blanks]", "\n".join(lines))


def exact_line(text: Optional[str]) -> str:
    """The same for a text that is shown on one line: a path, an address, a name."""
    return exact(text).replace("\n", "\\n")


def unseen(text: str) -> str:
    """The characters of ``text`` that nobody would see in it, each written out once, for a client
    that shows the text itself as it is."""
    found = {_written_out(char) for char in _NOT_ASCII.finditer(text)}
    return ", ".join(sorted(name for name in found if len(name) > 1))


def _short(commit: Optional[str]) -> str:
    return commit[:12] if isinstance(commit, str) and commit else "-"


class Commands:
    """The terminal calls of a Run by the ids of their calls, and which of them runs in the
    background under which number: a later call and its result name nothing else."""

    def __init__(self) -> None:
        self._of: Dict[Optional[str], str] = {}
        self._numbered: Dict[Optional[int], str] = {}

    def add(self, event: CodingCallEvent) -> None:
        words = " ".join((event.command or "").split())
        self._of[event.action_id] = _cut(exact_line(words), 60)

    def number(self, event: CodingResultEvent) -> None:
        for command in event.background:
            self._numbered[command["number"]] = self.named(command["action_id"])

    def named(self, action_id: Optional[str]) -> str:
        return self._of.get(action_id) or "a command"

    def numbered(self, number: Optional[int]) -> str:
        return self._numbered.get(number, "a command")


def arguments_line(event: Union[CodingCallEvent, CodingApprovalEvent]) -> str:
    """The arguments of a call to an MCP server on one line. They are JSON text, which has no line
    break inside of a value, so nothing but its layout is lost."""
    return " ".join(line.strip() for line in (event.arguments or "").split("\n"))


def outside_line(event: Union[CodingCallEvent, CodingApprovalEvent]) -> Optional[str]:
    """The line of a call outside of the session (tasks T144): what it searches for, the page it
    opens or reads in, or the server's tool and what it is given. None for any other call.
    """
    url, query = exact_line(event.url), exact_line(event.query)
    if event.operation == "web_search":
        return f"[web search] {query}"
    if event.operation == "web_read":
        return f"[web page] {url}"
    if event.operation == "web_scroll":
        return f"[web page, part {(event.page or 0) + 1}] {url}"
    if event.operation == "web_find":
        return f"[web page, looking for: {query}] {url}"
    if event.operation == "mcp_call":
        given = exact_line(_cut(arguments_line(event), SHOWN_ARGUMENTS))
        server, name = exact_line(event.server), exact_line(event.name)
        return f"[MCP server {server or '?'}] {name or '?'} {given}"
    return None


def call_line(
    event: Union[CodingCallEvent, CodingApprovalEvent, CodingExploreEvent],
    commands: Commands,
) -> str:
    """The line that shows a call: its command or what it types, in the background or not, the
    operation and its file, or what it asks outside of the session. The further lines of a command
    stand under its first one, so that none of them passes for a line of its own."""
    outside = None if isinstance(event, CodingExploreEvent) else outside_line(event)
    if outside is not None:
        return outside.rstrip()
    if event.operation == "skill":
        return f"[skill] {exact_line(getattr(event, 'name', None))}".rstrip()
    if event.tool != "terminal":
        path = exact_line(event.path)
        return f"[{event.operation or event.tool or '?'}] {path}".rstrip()
    where, end = ("[in the background] " if event.background else ""), "terminal reset"
    if event.background_id:
        beside = f"background {event.background_id}: "
        where = f"[{beside}{commands.numbered(event.background_id)}] "
        end = "stop"
    if event.operation == "reset":
        where += f"[{end}]"
        if not event.command:
            return where
        # A new shell can be given its first command by the same call, and the user has to see it.
        where += " "
    mark = ">" if event.operation == "input" else "$"
    command = exact(event.command).rstrip().replace("\n", "\n  ")
    return f"{where}{mark} {command}".rstrip()


def result_facts(event: CodingResultEvent, commands: Commands) -> List[str]:
    """What is worth showing of a coding call's end: an exit code other than 0, a refusal or a
    failure, output that was cut, the hosts that the egress proxy refused, the session's pushes,
    a session that is new, the repository's file and skills that the model was given, and the
    commands in the background that ended since the last call.
    """
    facts: List[str] = []
    if event.new_session:
        facts.append("new session: nothing of the last one runs any more")
    if event.guide:
        facts.append(f"the model was given {event.guide['file']}")
    if event.skills:
        names = event.skills["names"]
        listed = ", ".join(exact_line(name) for name in names[:SHOWN_SKILLS])
        more = (
            f" and {len(names) - SHOWN_SKILLS} more"
            if len(names) > SHOWN_SKILLS
            else ""
        )
        facts.append(
            f"the model was given {len(names)} skill{'' if len(names) == 1 else 's'}: "
            f"{listed}{more}"
        )
    if event.outcome == "ok":
        if event.exit_code not in (None, 0):
            facts.append(f"exit {event.exit_code}")
    elif event.outcome == "running":
        facts.append("still running")
    elif event.outcome:
        facts.append(event.outcome)
    if event.truncated:
        facts.append("output cut")
    for command in event.background:
        if command["state"] != "running":
            code = command["exit_code"]
            facts.append(
                f"background {command['number']} {command['state']}: "
                + commands.named(command["action_id"])
                + (f", exit {code}" if code is not None else "")
            )
    if event.refused_hosts:
        facts.append("network refused: " + ", ".join(event.refused_hosts))
    for push in event.pushes:
        facts.append(
            f"push {push.get('outcome')}: {push.get('branch') or '?'} "
            f"{_short(push.get('old_commit'))}..{_short(push.get('new_commit'))}"
        )
    return facts


def task_lines(tasks: List[Dict[str, str]]) -> List[str]:
    """The model's task list as it just wrote it: what is done, what it works on, and what is
    left."""
    if not tasks:
        return ["[tasks] the list is empty"]
    done = sum(task["status"] == "done" for task in tasks)
    return [f"[tasks] {done} of {len(tasks)} done"] + [
        f"  {TASK_MARKS[task['status']]} {exact_line(task['title'])}" for task in tasks
    ]


def tasks_at_end(tasks: List[Dict[str, str]]) -> List[str]:
    """What the task list says once the Run has ended: what is done and what is not."""
    if not tasks:
        return []
    left = [task for task in tasks if task["status"] != "done"]
    if not left:
        return [f"Tasks: all {len(tasks)} done."]
    said = f"Tasks: {len(tasks) - len(left)} of {len(tasks)} done. Not done:"
    return [said] + [f"  {exact_line(task['title'])}" for task in left]


def stream_note(event: CodingStreamEvent) -> Optional[str]:
    """What the stream of a Run that keeps running says of itself (tasks T080), in words."""
    if event.status == "lost":
        if event.frames is None:
            return "some of the Run's output was lost"
        return (
            "1 part of the Run's output was lost"
            if event.frames == 1
            else f"{event.frames} parts of the Run's output were lost"
        )
    if event.status == "omitted":
        return f"a part of the Run's output ({event.size or '?'} bytes) was too long to keep"
    if event.status == "worker_lost":
        return "the platform lost the worker that ran the Run"
    if event.status == "ended":
        return "the Run's stream stopped before its end"
    if event.status == "gone":
        return "the Run's stream is gone: it expired, or a newer one replaced it"
    return None


def explore_line(event: CodingExploreEvent) -> Optional[str]:
    """One line for an ``explore`` call of the Run and its explorers (tasks T081), or None."""
    who = f"explorer {event.explorer}" if event.explorer else "explorer"
    if event.event == "started":
        count = event.tasks or 0
        return (
            f"[explore: {count} explorer{'' if count == 1 else 's'} read the workspace]"
        )
    if event.event == "refused":
        return "[explore refused: its tasks were not valid]"
    if event.event == "explorer_call":
        return f"[{who}] {call_line(event, Commands())}"
    if event.event == "explorer_finished":
        outcome = (event.outcome or "?").replace("_", " ")
        if event.outcome == "completed" and event.report_chars:
            return f"[{who} {outcome}: {event.report_chars:,} characters]"
        return f"[{who} {outcome}]"
    if event.event == "finished":
        if event.outcome == "ok":
            return "[explore done]"
        return "[explore: no explorer reported]"
    return None


def _marked(text: Optional[str], mark: str) -> List[str]:
    """Every line of a text that a yes would write, replace or send (FR-077), with its mark."""
    lines = exact(text).removesuffix("\n").split("\n")
    return [f"{mark} {line}".rstrip() for line in lines]


def approval_lines(event: CodingApprovalEvent) -> List[str]:
    """What a file_editor call that waits would change (approve mode), for the user to judge, or
    what a call to an MCP server would send there.

    A terminal call shows its command already, on its call's line, and so does a web search, a
    page and a call to an MCP server with few arguments; a view never waits.
    """
    if event.operation == "mcp_call":
        if len(arguments_line(event)) <= SHOWN_ARGUMENTS:
            return []
        return _marked(event.arguments, " ")
    if event.tool == "terminal":
        return []
    if event.operation == "create":
        return _marked(event.file_text, "+")
    if event.operation == "str_replace":
        return _marked(event.old_str, "-") + _marked(event.new_str, "+")
    if event.operation == "insert":
        where = f"after line {event.insert_line}" if event.insert_line else "at the top"
        return [f"  ({where})"] + _marked(event.new_str, "+")
    if event.operation == "undo_edit":
        return ["  (undo the last edit of this file)"]
    return []


def _size(event: CodingApprovalEvent) -> str:
    """How long the call is that a question is about, where it may be longer than the screen."""
    shown = approval_lines(event) or exact(event.command).split("\n")
    lines, chars = len(shown), sum(len(line) for line in shown)
    if lines <= LONG_LINES and chars <= LONG_CHARS:
        return ""
    return f"{lines:,} line{'' if lines == 1 else 's'}, {chars:,} characters"


def approval_question(event: CodingApprovalEvent) -> str:
    """What the user is asked about a call that waits, in the word for what it would do."""
    facts = [_size(event), f"{event.seconds} s to answer" if event.seconds else ""]
    about = "; ".join(fact for fact in facts if fact)
    seconds = f" ({about})" if about else ""
    outside = {
        "web_search": "Search for it?",
        "web_read": "Open it?",
        "mcp_call": "Make this call?",
    }.get(event.operation)
    if outside is not None:
        return f"{outside}{seconds}"
    if event.tool != "terminal":
        return f"Make this change?{seconds}"
    does = "Run"
    if event.operation == "input":
        does = "Type"
    elif not event.command:
        does = "Wait for"
        if event.operation == "reset":
            does = "Stop" if event.background_id else "Reset"
    return f"{does} it?{seconds}"


class Terminal:
    """The CLI's output: the Run's transcript on ``out``; notices and questions on ``err``. Both
    are written as ``visible`` text."""

    def __init__(
        self, out: TextIO, err: TextIO, stdin: TextIO, *, interactive: bool
    ) -> None:
        self.out = out
        self.err = err
        self.stdin = stdin
        self.interactive = interactive
        #: Whether the user reads the transcript where the questions are asked.
        self.followed = bool(getattr(out, "isatty", lambda: False)())
        self.pushes: List[Dict[str, Optional[str]]] = []
        self._fresh = True
        self._tools: Dict[str, str] = {}
        #: By Action, the last answer of a call that is no command, until its result is known.
        self._answers: Dict[str, str] = {}
        #: The task list of the Run as the model wrote it last.
        self.tasks: List[Dict[str, str]] = []
        self._commands = Commands()
        #: The lines read by ``listen``'s thread, and whether the input has ended.
        self._lines: Optional["queue.Queue[str]"] = None
        self._ended = False

    def listen(self) -> None:
        """Read the terminal's lines from now on in a thread of their own (steering, T079).

        A line typed while no question waits is the user's message to the Run, which ``typed``
        hands over; a question takes the next line (``read_line``). Without a terminal nothing is
        read.
        """
        if self._lines is not None or not self.interactive:
            return
        self._lines = queue.Queue()
        threading.Thread(target=self._read, name=f"{PROG}-input", daemon=True).start()

    def _read(self) -> None:
        lines = self._lines
        assert lines is not None  # nosec B101 - set before the thread starts
        while True:
            try:
                line = self.stdin.readline()
            except (OSError, ValueError):  # the input was closed
                line = ""
            lines.put(line)
            if not line:
                return

    def typed(self) -> List[str]:
        """The lines typed since the last look, without waiting; blank lines are left out."""
        found: List[str] = []
        while self._lines is not None and not self._ended:
            try:
                line = self._lines.get_nowait()
            except queue.Empty:
                break
            if not line:
                self._ended = True
            elif line.strip():
                found.append(line.strip())
        return found

    def read_line(self) -> str:
        """The next line, waiting for it; empty once the input has ended."""
        if self._lines is None:
            return self.stdin.readline()
        if self._ended:
            return ""
        # While a Run streams, Ctrl-C only asks its loop to stop (Python 3.11 and later), and the
        # loop waits for this line: here it interrupts at once.
        with _on_interrupt(signal.default_int_handler):
            line = self._lines.get()
        if not line:
            self._ended = True
        return line

    def write(self, text: str) -> None:
        text = visible(text)
        if text:
            self.out.write(text)
            self.out.flush()
            self._fresh = text.endswith("\n")

    def line(self, text: str) -> None:
        if not self._fresh:
            self.write("\n")
        self.write(text + "\n")

    def note(self, text: str) -> None:
        if not self._fresh:
            self.write("\n")
        self.err.write(visible(text) + "\n")
        self.err.flush()

    def show(self, event: StreamEvent) -> None:
        """One event of the Run: model text, a command and its output, an edit, a result."""
        if isinstance(event, ContentEvent):
            self.write(event.content)
        elif isinstance(event, CodingCallEvent):
            if event.action_id:
                self._tools[event.action_id] = event.tool
            self._commands.add(event)
            if event.note:
                self.line(f"# {event.note}")
            self.line(call_line(event, self._commands))
        elif isinstance(event, CodingOutputEvent):
            # A file's view is the model's to read; the terminal shows commands' output.
            if self._tools.get(event.action_id or "", "terminal") == "terminal":
                self.write(event.content)
            else:
                self._answers[event.action_id or ""] = event.content
        elif isinstance(event, CodingEditEvent):
            if event.diff:
                self.line(event.diff.rstrip("\n"))
        elif isinstance(event, CodingApprovalEvent):
            for line in approval_lines(event):
                self.line(line)
        elif isinstance(event, CodingResultEvent):
            self._result(event)
        elif isinstance(event, CodingStreamEvent):
            said = stream_note(event)
            if said:
                self.note(f"[{said}]")
        elif isinstance(event, CodingExploreEvent):
            shown = explore_line(event)
            if shown:
                self.line(shown)
        elif isinstance(event, CodingTasksEvent):
            if event.tasks != self.tasks:
                self.tasks = list(event.tasks)
                for line in task_lines(self.tasks):
                    self.line(line)
        elif isinstance(event, WebStatusEvent) and event.status == "failed":
            # A web tool's own word on a call: the call's result says how it ended.
            if event.tool_call_id is None:
                self.note(f"error: {event.message}")

    def _result(self, event: CodingResultEvent) -> None:
        self.pushes.extend(event.pushes)
        self._commands.number(event)
        answer = self._answers.pop(event.action_id or "", "")
        if answer and event.outcome == "refused":
            # The user did not refuse it: the platform's own words say why it was not run.
            self.line(answer)
        facts = result_facts(event, self._commands)
        if facts:
            self.line("[" + "] [".join(facts) + "]")

    def confirm(self, question: str, *, assume_yes: bool) -> Optional[bool]:
        """The user's answer; ``None`` when nobody can be asked (no terminal and no ``--yes``)."""
        if assume_yes:
            return True
        if not self.interactive:
            return None
        return self.ask(question).lower() in ("y", "yes")

    def ask_about(self, event: CodingApprovalEvent) -> str:
        """The user's answer about a call that waits, as typed. Where the transcript goes to a file
        or a program, the call that it shows is shown with the question too."""
        if not self.followed:
            for line in [call_line(event, self._commands), *approval_lines(event)]:
                self.note(line)
        return self.ask(approval_question(event))

    def ask(self, question: str) -> str:
        """The user's answer to a yes-or-no question, as typed (empty once the input ended)."""
        if not self._fresh:
            self.write("\n")
        self.err.write(f"{visible(question)} [y/N] ")
        self.err.flush()
        return self.read_line().strip()


class Steering:
    """The user's messages to a working Run (steering, tasks T079).

    Lines typed while the Run streams go to the platform, which hands them to the Run at its next
    turn boundary; the Run's ``CodingSteeringEvent`` says which it took in. Those that it did not
    take in before it ended, and those that the platform no longer took, are ``left``.
    """

    def __init__(self, agent: "CodingAgent", run_id: str, ui: Terminal) -> None:
        self.agent = agent
        self.run_id = run_id
        self.ui = ui
        #: The messages sent and not yet taken in, by their ids, in the order sent.
        self.sent: Dict[str, str] = {}
        self.kept: List[str] = []
        #: Lines taken from the terminal and not sent yet.
        self.unsent: List[str] = []
        #: What the Run said of an id before its send returned: the Run can take a message in
        #: before the platform's answer to the send reaches this side.
        self.early: Dict[str, str] = {}
        #: Sends run in a thread of their own while the stream is read: both touch ``sent``.
        self._lock = threading.Lock()

    def send(self, text: str) -> None:
        """Send one message; one that the platform does not take is kept for later."""
        try:
            message_id = self.agent.steer(self.run_id, text)
        except httpx.HTTPStatusError as exc:
            status, detail = _status_of(exc.response)
            self.kept.append(text)
            if status != 409 or "has not ended" not in detail:
                self.ui.note(f"Not sent ({detail or status}): kept for later.")
            return
        except httpx.HTTPError as exc:
            self.kept.append(text)
            self.ui.note(
                f"Not sent ({str(exc) or type(exc).__name__}): kept for later."
            )
            return
        with self._lock:
            named = self.early.pop(message_id, None)
            if named is None:
                self.sent[message_id] = text
        self.ui.note("[sent: the agent reads it after its current step]")
        if named is not None:
            self._named(named, [text])

    def flush(self) -> None:
        """Send what was typed so far."""
        self.unsent.extend(self.ui.typed())
        while self.unsent:
            self.send(self.unsent.pop(0))

    async def pump(self) -> None:
        """Send what is typed while the Run streams, until cancelled.

        A cancel lets the send in flight end, so that its line is sent or kept; the lines not sent
        yet stay in ``unsent`` for ``left``.
        """
        while True:
            self.unsent.extend(self.ui.typed())
            while self.unsent:
                sending = asyncio.ensure_future(
                    asyncio.to_thread(self.send, self.unsent.pop(0))
                )
                try:
                    await asyncio.shield(sending)
                except asyncio.CancelledError:
                    await sending
                    raise
            await asyncio.sleep(TYPED_POLL)

    def seen(self, event: CodingSteeringEvent) -> None:
        texts: List[str] = []
        with self._lock:
            for message_id in event.ids:
                if message_id in self.sent:
                    texts.append(self.sent.pop(message_id))
                else:
                    self.early[message_id] = event.status
        self._named(event.status, texts)

    def _named(self, status: str, texts: List[str]) -> None:
        if status == "taken" and texts:
            count = (
                "your message" if len(texts) == 1 else f"{len(texts)} of your messages"
            )
            self.ui.note(f"[the agent read {count}]")
        elif texts:
            self.kept.extend(texts)

    def left(self) -> List[str]:
        """What the Run did not read: kept, sent and never taken in, or typed too late."""
        return self.kept + list(self.sent.values()) + self.unsent + self.ui.typed()


# -- the command ----------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "Ask the platform's coding agent to change the repository you are in. The work runs "
            "in a sandbox on the platform; at the end you review its diff and apply it here. "
            "Nothing is committed or pushed from this machine."
        ),
        epilog=(
            "Settings: ENTITIES_API_KEY (your key), ENTITIES_BASE_URL (the platform's address), "
            f"{MODEL_ENV} (the default model) and {HOME_ENV} (where the CLI keeps its state)."
        ),
    )
    parse.add_argument(
        "prompt", nargs="?", help="what the agent should do (left out with --acp)"
    )
    parse.add_argument(
        "--plan",
        action="store_true",
        help="plan mode: the agent reads and runs commands but changes no file",
    )
    parse.add_argument(
        "--approve",
        action="store_true",
        help=(
            "approve mode: the agent asks you before each command and each change it makes "
            "(needs a terminal; --yes does not answer these questions)"
        ),
    )
    parse.add_argument(
        "--network",
        action="store_true",
        help="let the session download from the deployment's allow-listed hosts",
    )
    parse.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help=(
            "add an exact host name to the session's allow-list, such as a private registry "
            "(repeat it for more; it turns --network on; the deployment may refuse it)"
        ),
    )
    parse.add_argument(
        "--credential",
        action="append",
        default=[],
        metavar="HOST",
        help=(
            "have the platform's proxy add your stored credential for HOST to the session's "
            "requests for it (repeat it for more; it turns --network on; HOST must be on the "
            "allow-list; the credential is stored with the SDK, never given here, and the "
            "session never holds it)"
        ),
    )
    parse.add_argument(
        "--explore",
        action="store_true",
        help=(
            "let the agent send read-only explorers that search the workspace in parallel "
            "(when the deployment allows them)"
        ),
    )
    parse.add_argument(
        "--model",
        help=f"the model of the Run (default: {MODEL_ENV}, else the last used)",
    )
    parse.add_argument(
        "--continue",
        dest="resume",
        action="store_true",
        help="carry on the last thread of this directory: its workspace and conversation",
    )
    parse.add_argument(
        "--push",
        action="store_true",
        help=(
            "work on a clone of this repository's GitHub remote and let the session push its "
            "own branch (needs the deployment's git and your linked GitHub account)"
        ),
    )
    parse.add_argument(
        "--pull-request",
        action="store_true",
        help=(
            "with --push: once the Run completes, open a pull request from the session's branch "
            "into the repository's default branch"
        ),
    )
    parse.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="apply the diff without asking",
    )
    parse.add_argument(
        "--acp",
        action="store_true",
        help=(
            "serve an editor over the Agent Client Protocol on standard input and output; "
            "the editor starts this command (needs: pip install 'projectdavid[acp]')"
        ),
    )
    parse.add_argument(
        "--verbose", action="store_true", help="show the SDK's log on standard error"
    )
    return parse


def _show_log(verbose: bool) -> None:
    """The SDK's log on standard error: its warnings, and with ``--verbose`` every line."""
    logging.basicConfig(format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    for name in ("projectdavid", "httpx"):
        logging.getLogger(name).setLevel(logging.DEBUG if verbose else logging.WARNING)


def _http_failure(exc: httpx.HTTPError, base_url: str) -> CodeError:
    if isinstance(exc, httpx.HTTPStatusError):
        code, detail = _status_of(exc.response)
        reason = detail or exc.response.reason_phrase or "request refused"
        return CodeError(f"The platform refused the request: {reason} (HTTP {code})")
    return CodeError(
        f"The connection to the platform at {base_url} failed: "
        f"{str(exc) or type(exc).__name__}"
    )


def open_deployment(
    options: argparse.Namespace,
    environ: Mapping[str, str],
    client_factory: Callable[..., Entity],
) -> Tuple[Entity, State, str]:
    """The SDK's client, what the CLI remembers of that deployment, and the model of the Runs."""
    api_key = environ.get("ENTITIES_API_KEY") or environ.get("API_KEY")
    base_url = environ.get("ENTITIES_BASE_URL") or None
    try:
        client = client_factory(base_url=base_url, api_key=api_key)
    except MissingAPIKeyError:
        raise CodeError(
            "Set ENTITIES_API_KEY to your key (and ENTITIES_BASE_URL to the platform's "
            "address).",
            EXIT_USAGE,
        ) from None
    state = State(state_home(environ), client.base_url, client.api_key or "")
    model = options.model or environ.get(MODEL_ENV) or state.model
    if not model:
        raise CodeError(
            f"Name a model with --model, or set {MODEL_ENV}; it is remembered after.",
            EXIT_USAGE,
        )
    return client, state, model


def mode_of(options: argparse.Namespace) -> str:
    """The coding tool's mode that the options ask for: plan, approve or build."""
    if options.plan:
        return "plan"
    return "approve" if getattr(options, "approve", False) else "build"


class CodeCommand:
    """One invocation of ``projectdavid-code``."""

    def __init__(
        self,
        options: argparse.Namespace,
        *,
        environ: Mapping[str, str],
        cwd: Path,
        terminal: Terminal,
        client_factory: Callable[..., Entity] = Entity,
    ) -> None:
        self.options = options
        self.environ = environ
        self.cwd = cwd
        self.ui = terminal
        self.client_factory = client_factory

    def run(self) -> int:
        options = self.options
        if not (options.prompt or "").strip():
            raise CodeError(
                f'Say what the agent should do, as in: {PROG} "make the failing test pass"',
                EXIT_USAGE,
            )
        if options.approve and options.plan:
            raise CodeError(TEXT_ONE_MODE, EXIT_USAGE)
        if options.approve and not self.ui.interactive:
            raise CodeError(
                "--approve asks you before each command and change: run it in a terminal.",
                EXIT_USAGE,
            )
        if options.push and options.plan:
            raise CodeError(
                "--push needs build or approve mode: leave out --plan.", EXIT_USAGE
            )
        if options.pull_request and not options.push:
            raise CodeError(
                "--pull-request opens one from the session's branch: add --push.",
                EXIT_USAGE,
            )
        client, state, model = open_deployment(
            options, self.environ, self.client_factory
        )
        root, is_git = find_root(self.cwd)
        try:
            return self._run(CodingAgent(client, state), state, root, is_git, model)
        except httpx.HTTPError as exc:
            raise _http_failure(exc, client.base_url) from None

    def _run(
        self, agent: CodingAgent, state: State, root: Path, is_git: bool, model: str
    ) -> int:
        options, ui = self.options, self.ui
        declaration = declaration_of(options, mode_of(options))
        repository = None
        thread_id: Optional[str] = None
        if options.resume:
            thread_id = state.thread(root)
            if thread_id is None:
                raise CodeError(
                    f"Nothing to continue in {root}: run {PROG} there without --continue first.",
                    EXIT_USAGE,
                )
            status = agent.workspace(thread_id)
            if status is None:
                raise CodeError(
                    f"The workspace of thread {thread_id} is gone (it expired or was deleted): "
                    "run again without --continue.",
                )
            if options.push and not status.get("repository"):
                raise CodeError(
                    "This thread's workspace was uploaded, not cloned from GitHub: start a "
                    "new one with --push (without --continue).",
                    EXIT_USAGE,
                )
        elif options.push:
            repository = github_origin(root) if is_git else None
            if repository is None:
                raise CodeError(
                    "--push needs a git checkout whose remote is on GitHub "
                    "(<host>/<owner>/<name>).",
                    EXIT_USAGE,
                )
            host = repository[0].split("/", 1)[0]
            if host != GITHUB and agent.linked_host() != host:
                # Another host is served only when the deployment's git host is that one: the
                # owner's link on it says so (a GitHub Enterprise Server, a GHE.com subdomain).
                raise CodeError(
                    f"--push needs a remote on the deployment's git host and your account on "
                    f"it linked; this remote is on {host}.",
                    EXIT_USAGE,
                )
        assistant_id = agent.assistant(declaration, model)
        state.remember_model(model)

        if thread_id is not None:
            ui.note(f"Continuing thread {thread_id} ({declaration.kind}, {model}).")
        else:
            if repository is not None:
                ui.note(f"Cloning {repository[0]} into a new workspace...")
            else:
                ui.note(f"Packing {root} into a new workspace...")
            try:
                thread_id, status = agent.new_thread(root, repository=repository)
            except WorkspaceTooLarge as exc:
                raise CodeError(str(exc)) from None
            described = (
                f"{status.get('files', '?')} files, {status.get('bytes', '?')} bytes"
            )
            if status.get("branch"):
                described += f", branch {status['branch']}"
            ui.note(f"Thread {thread_id}: workspace ready ({described}); {model}.")

        carry_on = (
            "The workspace keeps what the Run changed so far; "
            f"`{PROG} --continue` carries on from there."
        )
        if ui.interactive:
            ui.listen()
            ui.note(TEXT_STEERING)
            if declaration.mode == "approve":
                ui.note(TEXT_STEERING_APPROVE)
        prompt = options.prompt
        while True:
            ui.tasks = []
            message_id, run_id = agent.start_run(thread_id, assistant_id, prompt, model)
            try:
                left = asyncio.run(
                    self._stream(
                        agent, thread_id, assistant_id, message_id, run_id, model
                    )
                )
            except KeyboardInterrupt:
                # The Run keeps running when its stream closes (tasks T080): cancel it.
                if agent.cancel(run_id):
                    ui.note(
                        "Interrupted: the Run was cancelled, and nothing was applied. "
                        + carry_on
                    )
                else:
                    ui.note(
                        f"Interrupted, but the platform could not be told to cancel Run "
                        f"{run_id}: it may go on. Nothing was applied."
                    )
                return EXIT_INTERRUPTED
            except httpx.TransportError as exc:
                ui.note(
                    f"The Run's stream was lost ({str(exc) or type(exc).__name__}) and could "
                    f"not be followed again: Run {run_id} may go on without this terminal, "
                    "and nothing was applied. " + carry_on
                )
                return EXIT_FAILED
            status_text, error = agent.outcome(run_id)
            if status_text == "completed":
                ui.note("The Run completed.")
            else:
                ui.note(
                    f"The Run ended as {status_text}" + (f": {error}" if error else ".")
                )
            code = EXIT_OK if status_text == "completed" else EXIT_FAILED
            for line in tasks_at_end(ui.tasks):
                ui.note(line)
            if not left:
                break
            # Messages that came after the Run's last step (tasks T079): the user may send
            # them as the next request on the same thread and workspace.
            ui.note("The Run ended before it read:")
            for text in left:
                ui.note(f"  {text}")
            if ui.confirm("Send them to the agent now?", assume_yes=False) is not True:
                ui.note(f"Not sent; `{PROG} --continue` can send them later.")
                break
            prompt = "\n\n".join(left)

        if declaration.push:
            code = self._report_branch(agent, thread_id, code)
            if options.pull_request:
                return self._open_pull_request(agent, thread_id, code)
            return code
        if declaration.mode == "plan":
            ui.note(
                "Plan mode changes no file. To make the change, run again without --plan; "
                "--continue keeps this conversation."
            )
            return code
        return self._offer_diff(agent, state, root, thread_id, code)

    async def _stream(
        self,
        agent: CodingAgent,
        thread_id: str,
        assistant_id: str,
        message_id: str,
        run_id: str,
        model: str,
    ) -> List[str]:
        """Show the Run's stream; the user's messages that the Run did not read (steering)."""
        events = agent.events(
            thread_id=thread_id,
            assistant_id=assistant_id,
            message_id=message_id,
            run_id=run_id,
            model=model,
        )
        steering = Steering(agent, run_id, self.ui) if self.ui.interactive else None
        pump = asyncio.ensure_future(steering.pump()) if steering else None
        try:
            async for event in events:
                self.ui.show(event)
                if isinstance(event, CodingSteeringEvent) and steering is not None:
                    steering.seen(event)
                if isinstance(event, CodingApprovalEvent) and event.action_id:
                    self._decide(agent, event, steering)
        finally:
            if pump is not None:
                pump.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump
            await events.aclose()
        self.ui.line("")
        return steering.left() if steering is not None else []

    def _decide(
        self,
        agent: CodingAgent,
        event: CodingApprovalEvent,
        steering: Optional[Steering] = None,
    ) -> None:
        """Ask whether to run a call that waits, and tell the platform (approve mode).

        The question is asked on this thread, the stream's: the Run waits for the answer, and
        an interrupt here closes the stream like any other. What was typed before the question
        is sent to the agent first; an answer other than y or n is sent to the agent too, before
        it declines the call, so that the Run, which goes on once the call is declined, finds it
        at its next step (steering, tasks T079).
        """
        if not self.ui.interactive:
            # Approve mode needs a terminal, but a call to an MCP server waits in plan mode too.
            agent.decide(str(event.action_id), False)
            self.ui.note(
                "Nobody can be asked without a terminal: the call did not run."
            )
            return
        if steering is not None:
            steering.flush()
        answer = self.ui.ask_about(event)
        approved = answer.lower() in ("y", "yes")
        if (
            steering is not None
            and answer
            and answer.lower() not in ("y", "yes", "n", "no")
        ):
            steering.send(answer)
        if not agent.decide(str(event.action_id), approved):
            self.ui.note(
                "The call no longer waited (its time ran out), so it did not run."
            )

    def _report_branch(self, agent: CodingAgent, thread_id: str, code: int) -> int:
        ui = self.ui
        pushed = [p for p in ui.pushes if p.get("outcome") == "pushed"]
        status = agent.workspace(thread_id) or {}
        branch = status.get("branch") or (pushed[-1].get("branch") if pushed else None)
        if pushed:
            last = pushed[-1]
            ui.note(
                f"The session pushed {last.get('branch') or branch} "
                f"(now at {_short(last.get('new_commit'))}) to {status.get('repository')}."
            )
        else:
            ui.note("The session pushed nothing during this Run.")
        if branch:
            ui.note(
                f"Review its branch with: git fetch origin {branch} && git log -p "
                "FETCH_HEAD"
            )
        return code

    def _open_pull_request(self, agent: CodingAgent, thread_id: str, code: int) -> int:
        ui = self.ui
        if code != EXIT_OK:
            ui.note("No pull request was opened: the Run did not complete.")
            return code
        try:
            opened = agent.open_pull_request(thread_id, self.options.prompt)
        except httpx.HTTPStatusError as exc:
            status, detail = _status_of(exc.response)
            reason = detail or exc.response.reason_phrase or "request refused"
            ui.note(f"No pull request was opened: {reason} (HTTP {status})")
            return EXIT_FAILED
        what = "Opened" if opened.get("created") else "Already open:"
        ui.note(
            f"{what} pull request #{opened.get('number')} from {opened.get('head')} into "
            f"{opened.get('base')}: {opened.get('url')}"
        )
        return code

    def _offer_diff(
        self, agent: CodingAgent, state: State, root: Path, thread_id: str, code: int
    ) -> int:
        ui = self.ui
        diff = agent.diff(thread_id)
        exported = state.diff_file(thread_id)
        applied = state.diff_file(thread_id, applied=True)
        settled = settle_apply(root, applied)
        if settled is not None:
            ui.note(f"An earlier apply stopped half way: {settled}.")
        previous = applied if applied.is_file() else None
        if not diff.strip():
            ui.note("The workspace has no changes.")
            return code
        write_private(exported, diff)
        if previous is not None and previous.read_bytes() == diff:
            ui.note(f"No changes since the diff that was applied ({exported}).")
            return code
        summary = diff_summary(root, exported)
        since = " since its import" if previous else ""
        ui.note(f"Changes in the workspace{since} (the whole diff: {exported}):")
        ui.note(summary or "(git could not summarise them)")
        if previous is not None:
            ui.note(
                "This diff holds every change of the thread; the part already applied is taken "
                "back first."
            )
        try:
            answer = ui.confirm(f"Apply them to {root}?", assume_yes=self.options.yes)
        except KeyboardInterrupt:
            answer = False
        if not answer:
            reason = (
                "nobody to confirm (no terminal); --yes applies without asking"
                if answer is None
                else "not confirmed"
            )
            ui.note(f"Not applied ({reason}). The diff is at {exported}.")
            return code
        refused = apply_diff(root, exported, previous, record=applied)
        if refused is not None:
            ui.note(f"Not applied: {refused}")
            ui.note(f"The checkout is unchanged; the diff is at {exported}.")
            return EXIT_FAILED
        ui.note("Applied. Nothing was committed: review the change with `git diff`.")
        return code


def run(
    argv: Optional[List[str]] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    client_factory: Callable[..., Entity] = Entity,
) -> int:
    """Run the command; its exit code. Every argument defaults to the process's own."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    source = stdin or sys.stdin
    try:
        options = parser().parse_args(argv)
    except SystemExit as exc:  # argparse has printed the usage
        return int(exc.code or 0)
    _show_log(options.verbose)
    terminal = Terminal(
        out,
        err,
        source,
        interactive=bool(getattr(source, "isatty", lambda: False)()),
    )
    environ = os.environ if environ is None else environ
    if options.acp:
        try:
            return _serve_acp(options, environ, client_factory, out, err)
        except CodeError as exc:
            terminal.note(f"{PROG}: {exc}")
            return exc.code
        except KeyboardInterrupt:
            return EXIT_INTERRUPTED
    command = CodeCommand(
        options,
        environ=environ,
        cwd=Path.cwd() if cwd is None else cwd,
        terminal=terminal,
        client_factory=client_factory,
    )
    # Standard output is the transcript's: what a library prints must not mix with it.
    sink: TextIO = err if options.verbose else io.StringIO()
    with contextlib.redirect_stdout(sink):
        try:
            return command.run()
        except CodeError as exc:
            terminal.note(f"{PROG}: {exc}")
            return exc.code
        except KeyboardInterrupt:
            terminal.note("Interrupted; nothing was applied.")
            return EXIT_INTERRUPTED


def _serve_acp(
    options: argparse.Namespace,
    environ: Mapping[str, str],
    client_factory: Callable[..., Entity],
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """``--acp``: the editor starts the command and sends the prompts (tasks T046)."""
    if options.prompt is not None:
        raise CodeError(
            "With --acp the editor sends the prompts: leave out the prompt.", EXIT_USAGE
        )
    for flag, given in (
        ("--push", options.push),
        ("--pull-request", options.pull_request),
        ("--continue", options.resume),
        ("--yes", options.yes),
    ):
        if given:
            raise CodeError(f"{flag} does not go with --acp.", EXIT_USAGE)
    if options.approve and options.plan:
        raise CodeError(TEXT_ONE_MODE, EXIT_USAGE)
    try:
        from projectdavid.cli.acp_agent import serve
    except ImportError as exc:
        if (exc.name or "").split(".")[0] != "acp":
            raise
        raise CodeError(
            "--acp needs the Agent Client Protocol package: "
            "pip install 'projectdavid[acp]'",
            EXIT_USAGE,
        ) from None
    return serve(
        options,
        environ=environ,
        client_factory=client_factory,
        stdout=stdout,
        stderr=stderr,
    )


def main() -> None:
    """Refuse a start from inside of the SDK's package, which was imported by then and has read
    a ``.env`` file: the command starts in ``projectdavid_code``, before that (INV-SDK-01).
    """
    print(f"{PROG}: {TEXT_START}", file=sys.stderr)
    sys.exit(EXIT_USAGE)


if __name__ == "__main__":
    main()
