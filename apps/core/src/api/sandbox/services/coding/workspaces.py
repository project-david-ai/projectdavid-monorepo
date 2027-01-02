"""The workspaces of coding sessions: one per thread (spec 016, contracts/workspace-session.md).

Host layout, outside every guest except as stated (data-model.md, CodingWorkspace)::

    <CODING_WORKSPACE_ROOT>/<sha256(owner)>/thread-<sha256(thread)>/
        tree/        the only directory a session mounts
        baseline/    the tree as imported; mounted read-only by an export, and by a session that
                     can change the tree, whose look at the end of a Run compares the two
        undo/        what the editor replaced, for undo_edit; never mounted
        meta.json    sizes and times, never a path or content
        run.json     which state each Run found the workspace in: digests, for its check
        held-*.json  what the changed files held then, for the newest of these Runs

The account directory is named like the sandbox's other per-account directories, so that the
account drain removes it with them. The host never opens, lists or follows a path inside the
tree (INV-COD-03): the archive is unpacked, and the diff or archive of an export is made, in a
sandbox of their own; what the editor replaced comes back from the guest as data. The host
measures the tree's size and removes whole directories that it made with the no-follow walk of
spec 013 (``tree_usage``, ``remove_tree``): it reads directory entries and sizes, never the
content of a file, and follows no link.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import stat
import threading
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sandbox.services.isolation.workspace import remove_tree, tree_usage

from .measures import Measures
from .settings import CodingSettings

STATES = ("importing", "ready", "deleting")
#: The undo history of a workspace holds at most this many changes and this many bytes of what
#: they replaced, whatever ``CODING_UNDO_DEPTH`` lets each file keep: the file edited longest ago
#: loses its oldest change first, and the newest change always stays.
UNDO_CHANGES = 1000
UNDO_BYTES = 64 * 1024 * 1024
#: The longest record (``meta.json``) that is read: several times what a full history takes, so
#: that a workspace never writes a record that it cannot read back.
RECORD_BYTES = 1024 * 1024
#: What the changed files held is kept for so many of a thread's Runs, and so much for each.
HELD_RUNS = 8
HELD_BYTES = 4 * RECORD_BYTES
#: The fixed refusals of an import; Core turns each code into a fixed text (422).
IMPORT_REFUSALS = frozenset(
    {
        "not_an_archive",
        "member_outside",
        "special_member",
        "link_outside",
        "too_large",
    }
)


class WorkspaceError(Exception):
    """A refusal with a fixed code: ``missing``, ``busy``, ``limit``, ``state`` or an import
    code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WorkspacePaths:
    account: str
    directory: str

    @property
    def tree(self) -> str:
        return os.path.join(self.directory, "tree")

    @property
    def baseline(self) -> str:
        return os.path.join(self.directory, "baseline")

    @property
    def undo(self) -> str:
        return os.path.join(self.directory, "undo")

    @property
    def meta(self) -> str:
        return os.path.join(self.directory, "meta.json")

    @property
    def run(self) -> str:
        return os.path.join(self.directory, "run.json")

    def held(self, run: str) -> str:
        return os.path.join(self.directory, f"held-{run}.json")


def _repository_id(meta: dict[str, Any]) -> int | None:
    value = meta.get("repository_id")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _real_directory(path: str) -> bool:
    """A directory that is not a link, at a path with no link in it."""
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return False
    except OSError:
        return False
    return os.path.realpath(path) == os.path.normpath(path)


class WorkspaceStore:
    def __init__(self, settings: CodingSettings, measures: Measures | None = None):
        self.settings = settings
        self.measures = measures or Measures()
        self.root = settings.workspace_root
        #: Held from the owner's count to the workspace's directory, so that two creations
        #: cannot both pass the owner's limit (INV-COD-33).
        self._creating = threading.Lock()

    # -- paths and metadata (host side only) ----------------------------------------------

    def paths(self, owner_id: str, thread_id: str) -> WorkspacePaths:
        if not owner_id or not thread_id:
            raise WorkspaceError("missing")
        account = os.path.join(self.root, digest(owner_id))
        return WorkspacePaths(
            account=account,
            directory=os.path.join(account, "thread-" + digest(thread_id)),
        )

    def _read_meta(self, paths: WorkspacePaths) -> dict[str, Any] | None:
        return self._read_record(paths.meta)

    def _read_record(
        self, path: str, limit: int = RECORD_BYTES
    ) -> dict[str, Any] | None:
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            with os.fdopen(descriptor, "rb") as handle:
                meta = json.loads(handle.read(limit))
        except (OSError, ValueError):
            return None
        return meta if isinstance(meta, dict) else None

    def _write_meta(self, paths: WorkspacePaths, meta: dict[str, Any]) -> None:
        self._write_record(paths.meta, meta)

    def _write_record(self, path: str, meta: dict[str, Any]) -> None:
        temporary = path + "." + secrets.token_hex(4)
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(meta, handle)
        os.replace(temporary, path)

    def meta(self, owner_id: str, thread_id: str) -> dict[str, Any] | None:
        paths = self.paths(owner_id, thread_id)
        if not _real_directory(paths.directory):
            return None
        return self._read_meta(paths)

    def status(
        self, owner_id: str, thread_id: str, *, session_live: bool = False
    ) -> dict[str, Any] | None:
        """Sizes and times only: no path and no content (contracts, section 2)."""
        meta = self.meta(owner_id, thread_id)
        if meta is None:
            return None
        last_used = float(meta.get("last_used_at") or meta.get("created_at") or 0)
        return {
            "thread_id": thread_id,
            "state": "in_use" if session_live else meta.get("state", "ready"),
            "bytes": int(meta.get("bytes") or 0),
            "files": int(meta.get("files") or 0),
            "created_at": int(meta.get("created_at") or 0),
            "last_used_at": int(last_used),
            "expires_at": int(last_used + self.settings.retention_seconds),
            "session_live": bool(session_live),
            "source_sha256": meta.get("source_sha256"),
            # Phase 2c: the repository the tree was cloned from, for Core to check its
            # binding against (null for an empty or imported workspace).
            "repository_id": _repository_id(meta),
        }

    def count(self, owner_id: str) -> int:
        """How many workspaces the owner has: the ``thread-`` directories of their account.
        Entries are read, never followed (INV-COD-03)."""
        account = os.path.join(self.root, digest(owner_id))
        try:
            entries = list(os.scandir(account))
        except OSError:
            return 0
        return sum(
            1
            for entry in entries
            if entry.name.startswith("thread-") and entry.is_dir(follow_symlinks=False)
        )

    def kept(self) -> dict[str, int]:
        """How many workspaces there are, of how many owners, and what their trees held when
        each was last used. Entries are read, never followed (INV-COD-03)."""
        owners: Counter[str] = Counter()
        size = 0
        try:
            accounts = list(os.scandir(self.root))
        except OSError:
            accounts = []
        for account in accounts:
            if not account.is_dir(follow_symlinks=False):
                continue
            try:
                entries = list(os.scandir(account.path))
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith("thread-") and entry.is_dir(
                    follow_symlinks=False
                ):
                    owners[account.name] += 1
                    meta = self._read_meta(
                        WorkspacePaths(account=account.path, directory=entry.path)
                    )
                    held = (meta or {}).get("bytes")
                    size += held if isinstance(held, int) else 0
        return {
            "count": sum(owners.values()),
            "owners": len(owners),
            "most_per_owner": max(owners.values(), default=0),
            "bytes": size,
        }

    def admit(self, owner_id: str, thread_id: str) -> None:
        """Refuse a workspace that the thread does not have yet while the owner has
        ``CODING_WORKSPACES_PER_OWNER`` of them: ``limit``. A thread that has one replaces it
        (an import, a clone, a new empty one) without counting as another (INV-COD-33).
        """
        paths = self.paths(owner_id, thread_id)
        if os.path.lexists(paths.directory):
            return
        if self.count(owner_id) >= self.settings.workspaces_per_owner:
            self.measures.refused("workspaces", thread_id)
            raise WorkspaceError("limit")

    def _prepare(self, paths: WorkspacePaths) -> None:
        for directory in (self.root, paths.account):
            os.makedirs(directory, mode=0o700, exist_ok=True)
            if not _real_directory(directory):
                raise WorkspaceError("state")

    def tree(self, owner_id: str, thread_id: str) -> str:
        """The tree a session mounts, checked to be a real directory of this workspace."""
        paths = self.paths(owner_id, thread_id)
        meta = self.meta(owner_id, thread_id)
        if meta is None or meta.get("state") != "ready":
            raise WorkspaceError("missing" if meta is None else "state")
        if not _real_directory(paths.tree):
            raise WorkspaceError("state")
        return paths.tree

    # -- the state that a Run found, for the check of its work (INV-COD-42) ------------------

    def baseline(self, owner_id: str, thread_id: str) -> str:
        """The state that the thread began with, checked like the tree."""
        paths = self.paths(owner_id, thread_id)
        if not _real_directory(paths.baseline):
            raise WorkspaceError("state")
        return paths.baseline

    def started(self, owner_id: str, thread_id: str) -> float:
        """When the workspace was made: a file that changed later is a change."""
        made = (self.meta(owner_id, thread_id) or {}).get("created_at")
        return float(made) if isinstance(made, (int, float)) else 0.0

    def found_state(
        self, owner_id: str, thread_id: str, run_id: str
    ) -> dict[str, str] | None:
        """The state in which this Run found the workspace: what differed from the baseline, by
        digests. Empty for the first Run of a workspace, and None when it is not recorded.
        """
        kept = self._read_record(self.paths(owner_id, thread_id).run)
        if kept is None:
            return {}
        state = kept.get(digest(run_id))
        return state if isinstance(state, dict) else None

    def held_files(self, owner_id: str, thread_id: str, run_id: str) -> dict[str, Any]:
        """What the changed files held in that state, as far as it was kept."""
        path = self.paths(owner_id, thread_id).held(digest(run_id))
        return self._read_record(path, HELD_BYTES) or {}

    def keep_state(
        self,
        owner_id: str,
        thread_id: str,
        run_id: str,
        state: dict[str, str],
        files: dict[str, Any] | None = None,
    ) -> None:
        """Keep it beside those of the Runs before, whose work a later Run may have to prove; the
        oldest go when the record is full, and what their files held goes sooner."""
        paths = self.paths(owner_id, thread_id)
        if not _real_directory(paths.directory):
            return
        states = {**(self._read_record(paths.run) or {}), digest(run_id): state}
        room, kept = RECORD_BYTES, []
        for name, held in reversed(states.items()):
            room -= len(json.dumps({name: held}))
            if room < 0:
                break
            kept.append((name, held))
        self._write_record(paths.run, dict(reversed(kept)))
        if files:
            self._write_record(paths.held(digest(run_id)), files)
        for name in states.keys() - {name for name, _state in kept[:HELD_RUNS]}:
            try:
                os.unlink(paths.held(name))
            except OSError:
                continue

    # -- lifecycle ------------------------------------------------------------------------

    def create_empty(self, owner_id: str, thread_id: str) -> dict[str, Any]:
        """An empty workspace; an existing one is replaced."""
        paths = self.paths(owner_id, thread_id)
        self._prepare(paths)
        with self._creating:
            self.admit(owner_id, thread_id)
            self.delete(owner_id, thread_id)
            os.makedirs(paths.directory, mode=0o700)
        for directory in (paths.tree, paths.baseline, paths.undo):
            os.mkdir(directory, 0o700)
        now = time.time()
        self._write_meta(
            paths,
            {
                "thread_id": thread_id,
                "state": "ready",
                "bytes": 0,
                "files": 0,
                "created_at": int(now),
                "last_used_at": int(now),
                "source_sha256": None,
                "undo": {},
            },
        )
        return self.status(owner_id, thread_id) or {}

    def ensure(self, owner_id: str, thread_id: str) -> None:
        """The workspace a coding call needs: an empty one when the thread has none. One whose
        record is there and cannot be read may hold work: it is refused, never replaced.
        """
        if self.meta(owner_id, thread_id) is not None:
            return
        if os.path.lexists(self.paths(owner_id, thread_id).meta):
            raise WorkspaceError("state")
        self.create_empty(owner_id, thread_id)

    def staging(self, owner_id: str, thread_id: str) -> str:
        """A directory of the service beside the workspace, for an import to fill."""
        paths = self.paths(owner_id, thread_id)
        self._prepare(paths)
        # Before the transfer, so that a refused one costs nothing; the install checks again.
        self.admit(owner_id, thread_id)
        staging = os.path.join(paths.account, "staging-" + secrets.token_hex(8))
        os.mkdir(staging, 0o700)
        for name in ("tree", "baseline"):
            os.mkdir(os.path.join(staging, name), 0o700)
        return staging

    def install_import(
        self,
        owner_id: str,
        thread_id: str,
        staging: str,
        *,
        source_sha256: str | None,
        files: int,
        repository_id: int | None = None,
    ) -> dict[str, Any]:
        """Move an import's (or a clone's) tree and baseline into place, replacing the
        workspace."""
        paths = self.paths(owner_id, thread_id)
        tree = os.path.join(staging, "tree")
        baseline = os.path.join(staging, "baseline")
        # The import sandbox has ended; whatever it left, only real directories move.
        if not (_real_directory(tree) and _real_directory(baseline)):
            raise WorkspaceError("state")
        size = tree_usage(tree, limit_bytes=self.settings.workspace_bytes)
        if size > self.settings.workspace_bytes:
            raise WorkspaceError("too_large")
        with self._creating:
            self.admit(owner_id, thread_id)
            self.delete(owner_id, thread_id)
            os.makedirs(paths.directory, mode=0o700)
        os.rename(tree, paths.tree)
        os.rename(baseline, paths.baseline)
        os.mkdir(paths.undo, 0o700)
        now = time.time()
        self._write_meta(
            paths,
            {
                "thread_id": thread_id,
                "state": "ready",
                "bytes": size,
                "files": int(files),
                "created_at": int(now),
                "last_used_at": int(now),
                "source_sha256": source_sha256,
                "repository_id": repository_id,
                "undo": {},
            },
        )
        remove_tree(staging)
        return self.status(owner_id, thread_id) or {}

    def touch(self, owner_id: str, thread_id: str, *, measure: bool = True) -> int:
        """Record a use, and the tree's size; returns the size."""
        paths = self.paths(owner_id, thread_id)
        meta = self._read_meta(paths)
        if meta is None:
            return 0
        size = int(meta.get("bytes") or 0)
        if measure and _real_directory(paths.tree):
            size = tree_usage(paths.tree, limit_bytes=self.settings.workspace_bytes)
        meta["bytes"] = size
        meta["last_used_at"] = int(time.time())
        self._write_meta(paths, meta)
        return size

    def delete(self, owner_id: str, thread_id: str) -> bool:
        paths = self.paths(owner_id, thread_id)
        try:
            os.lstat(paths.directory)
        except FileNotFoundError:
            return False
        return remove_tree(paths.directory)

    def expired(self, now: float | None = None) -> list[tuple[str, str]]:
        """(account directory, workspace directory) of every workspace past its retention. One
        without a record that can be read (it is being made, or its record was damaged) was last
        used when its directory last changed, which every write of the record does."""
        now = time.time() if now is None else now
        found = []
        try:
            accounts = list(os.scandir(self.root))
        except OSError:
            return found
        for account in accounts:
            if not account.is_dir(follow_symlinks=False):
                continue
            try:
                entries = list(os.scandir(account.path))
            except OSError:
                continue
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.name.startswith("staging-"):
                    try:
                        age = now - entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
                    if age > 3600:
                        found.append((account.path, entry.path))
                    continue
                meta = self._read_meta(
                    WorkspacePaths(account=account.path, directory=entry.path)
                )
                last_used = float((meta or {}).get("last_used_at") or 0)
                if not last_used:
                    try:
                        last_used = entry.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
                if last_used + self.settings.retention_seconds < now:
                    found.append((account.path, entry.path))
        return found

    # -- the undo history (host side; never mounted) ---------------------------------------

    def push_undo(
        self, owner_id: str, thread_id: str, guest_path: str, previous: dict[str, Any]
    ) -> None:
        paths = self.paths(owner_id, thread_id)
        meta = self._read_meta(paths)
        if meta is None or not _real_directory(paths.undo):
            return
        key = digest(guest_path)
        entry_id = secrets.token_hex(8)
        absent = bool(previous.get("absent"))
        data = b""
        if not absent:
            try:
                data = base64.b64decode(str(previous.get("data") or ""), validate=True)
            except ValueError:
                return
            if len(data) > self.settings.max_edit_bytes:
                return
        descriptor = os.open(
            os.path.join(paths.undo, entry_id),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        history = meta.setdefault("undo", {})
        # The files stay in the order of their last edit: the first was edited longest ago.
        stack = history[key] = history.pop(key, [])
        stack.append({"id": entry_id, "absent": absent})
        while len(stack) > self.settings.undo_depth:
            dropped = stack.pop(0)
            self._remove_entry(paths, dropped["id"])
        self._trim_undo(paths, history)
        self._write_meta(paths, meta)

    def _trim_undo(self, paths: WorkspacePaths, history: dict[str, Any]) -> None:
        """Keep the whole history within ``UNDO_CHANGES`` and ``UNDO_BYTES``."""
        changes = sum(len(stack) for stack in history.values())
        size = tree_usage(paths.undo)
        while changes > 1 and (changes > UNDO_CHANGES or size > UNDO_BYTES):
            oldest = next(iter(history))
            if history[oldest]:
                dropped = history[oldest].pop(0)
                size -= self._remove_entry(paths, dropped["id"])
                changes -= 1
            if not history[oldest]:
                del history[oldest]

    def _remove_entry(self, paths: WorkspacePaths, entry_id: str) -> int:
        """Remove what one change replaced; the disk bytes that it gave back."""
        if not all(character in "0123456789abcdef" for character in entry_id):
            return 0
        path = os.path.join(paths.undo, entry_id)
        try:
            size = os.lstat(path).st_blocks * 512
            os.unlink(path)
        except OSError:
            return 0
        return size

    def peek_undo(
        self, owner_id: str, thread_id: str, guest_path: str
    ) -> dict[str, Any] | None:
        """The last change of a file, as the guest gets it back to restore."""
        paths = self.paths(owner_id, thread_id)
        meta = self._read_meta(paths)
        stack = ((meta or {}).get("undo") or {}).get(digest(guest_path)) or []
        if not stack:
            return None
        entry = stack[-1]
        if entry.get("absent"):
            return {"absent": True}
        entry_id = str(entry.get("id") or "")
        if not entry_id or not all(c in "0123456789abcdef" for c in entry_id):
            return None
        try:
            descriptor = os.open(
                os.path.join(paths.undo, entry_id), os.O_RDONLY | os.O_NOFOLLOW
            )
            with os.fdopen(descriptor, "rb") as handle:
                data = handle.read(self.settings.max_edit_bytes + 1)
        except OSError:
            return None
        return {"absent": False, "data": base64.b64encode(data).decode("ascii")}

    def pop_undo(self, owner_id: str, thread_id: str, guest_path: str) -> None:
        paths = self.paths(owner_id, thread_id)
        meta = self._read_meta(paths)
        if meta is None:
            return
        history = meta.get("undo") or {}
        stack = history.get(digest(guest_path)) or []
        if not stack:
            return
        entry = stack.pop()
        if not stack:
            del history[digest(guest_path)]
        self._remove_entry(paths, str(entry.get("id") or ""))
        self._write_meta(paths, meta)
