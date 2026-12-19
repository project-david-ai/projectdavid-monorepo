"""The coding workspace of a thread (spec 016, phase 2a).

A Run whose Assistant declares the coding tool works on its thread's workspace: a directory that
lives in Core's sandbox service, not on the client's machine. This client makes the workspace
(empty, from an archive in the Files service, from a local directory, or, in phase 2c, cloned
from a GitHub repository that the session may then push to on its own branch), reads its status,
exports the result as a diff or an archive, and deletes it. Only the thread's owner reaches it;
any other key gets the answer for a missing thread.
"""

from __future__ import annotations

import base64
import os
import subprocess  # nosec B404 - git is run with a fixed argument list, never a shell
import tarfile
import tempfile
from typing import Any, Dict, Iterable, List, Optional

import httpx
from projectdavid_common import UtilsInterface

from projectdavid.clients.base_client import BaseAPIClient

logging_utility = UtilsInterface.LoggingUtility()

#: The default of ``CODING_WORKSPACE_BYTES``: the most a workspace may hold, unpacked.
DEFAULT_WORKSPACE_BYTES = 1024**3
#: An import or an export runs in a sandbox and may take a while.
TRANSFER_TIMEOUT = httpx.Timeout(900.0, connect=10.0)


class WorkspaceTooLarge(ValueError):
    """A local directory holds more than the workspace may; nothing was uploaded."""


def _path(thread_id: str) -> str:
    if not isinstance(thread_id, str) or not thread_id or "/" in thread_id:
        raise ValueError("thread_id must be a thread's id.")
    return f"/v1/threads/{thread_id}/workspace"


def _git_files(directory: str) -> Optional[List[str]]:
    """The files git lists as tracked, or untracked and not ignored; ``None`` outside git."""
    try:
        inside = subprocess.run(  # nosec B603 B607 - fixed arguments, no shell
            ["git", "-C", directory, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None
    listed = subprocess.run(  # nosec B603 B607 - fixed arguments, no shell
        [
            "git",
            "-C",
            directory,
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        capture_output=True,
        check=True,
    )
    names = listed.stdout.decode("utf-8", "surrogateescape").split("\0")
    return sorted({name for name in names if name})


def _walk(directory: str) -> List[str]:
    found = []
    for root, dirs, files in os.walk(directory, followlinks=False):
        dirs.sort()
        for name in sorted(files) + sorted(
            d for d in dirs if os.path.islink(os.path.join(root, d))
        ):
            found.append(os.path.relpath(os.path.join(root, name), directory))
    return found


def _selected(directory: str, *, include_ignored: bool, include_git: bool) -> List[str]:
    """The relative paths to pack: git's list in a git work tree, otherwise every file."""
    names = None if include_ignored else _git_files(directory)
    if names is None:
        names = _walk(directory)
    chosen = []
    for name in names:
        parts = name.split("/")
        if not include_git and ".git" in parts:
            continue
        if os.path.isabs(name) or ".." in parts:
            continue
        full = os.path.join(directory, name)
        # A tracked file that was deleted, or a submodule's directory, is not packed.
        if os.path.islink(full) or os.path.isfile(full):
            chosen.append(name)
    return chosen


def _size(directory: str, names: Iterable[str]) -> int:
    total = 0
    for name in names:
        info = os.lstat(os.path.join(directory, name))
        total += 0 if os.path.islink(os.path.join(directory, name)) else info.st_size
    return total


def _anonymous(member: tarfile.TarInfo) -> tarfile.TarInfo:
    """No local user or group names in the archive."""
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


class WorkspacesClient(BaseAPIClient):
    """``client.workspaces``: the coding workspace of a thread."""

    def create(self, thread_id: str) -> Dict[str, Any]:
        """An empty workspace for the thread, in place of the one it had."""
        response = self.client.put(_path(thread_id), json={}, timeout=TRANSFER_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def import_archive(self, thread_id: str, file_id: str) -> Dict[str, Any]:
        """The workspace made from a `.tar`, `.tar.gz` or `.zip` file of yours."""
        response = self.client.put(
            _path(thread_id),
            json={"source_file_id": file_id},
            timeout=TRANSFER_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def create_from_repository(
        self,
        thread_id: str,
        repository: str,
        branch: Optional[str] = None,
        base: Optional[str] = None,
    ) -> Dict[str, Any]:
        """The workspace cloned from a GitHub repository, bound to it (phase 2c).

        ``repository`` is ``<host>/<owner>/<name>`` on the deployment's git host: github.com
        unless the operator serves a GHE.com subdomain or a GitHub Enterprise Server (the host
        of ``client.git.retrieve_github_link()``). The operator's app must be installed on it
        and the owner's linked account must be able to read it.
        The session's branch is ``branch`` after the operator's prefix (``thread-<thread id>``
        when it is left out): an existing branch of that name is checked out, otherwise it starts
        from ``base`` (the repository's default branch when it is left out). A Run that asks for
        git fetches, and in build mode pushes to that branch alone. The status names the
        repository, the branch and the commit that the workspace started from.
        """
        if not isinstance(repository, str) or not repository:
            raise ValueError("repository must be '<host>/<owner>/<name>'.")
        body: Dict[str, Any] = {"repository": repository}
        if branch is not None:
            body["branch"] = branch
        if base is not None:
            body["base"] = base
        response = self.client.put(
            _path(thread_id), json=body, timeout=TRANSFER_TIMEOUT
        )
        response.raise_for_status()
        return response.json()

    def open_pull_request(
        self,
        thread_id: str,
        title: str,
        *,
        body: Optional[str] = None,
        base: Optional[str] = None,
        draft: bool = False,
    ) -> Dict[str, Any]:
        """Open a pull request on GitHub from the workspace's own branch (tasks T074).

        The workspace must have been cloned with ``create_from_repository``, its session must
        have pushed its branch, your linked account must be able to write to the repository and
        the operator's app must have the Pull requests permission. ``base`` is the branch it
        goes into (the repository's default branch when it is left out). The answer holds the
        pull request's ``number``, ``url``, ``head``, ``base`` and ``draft``, and ``created``,
        which is false when one from that branch into that base was open already: it is
        answered, not opened twice.
        """
        if not isinstance(title, str) or not title.strip():
            raise ValueError("A pull request needs a title.")
        request: Dict[str, Any] = {"title": title, "draft": draft}
        if body is not None:
            request["body"] = body
        if base is not None:
            request["base"] = base
        response = self.client.post(
            f"{_path(thread_id)}/pull-request", json=request, timeout=TRANSFER_TIMEOUT
        )
        response.raise_for_status()
        return response.json()

    def upload_directory(
        self,
        thread_id: str,
        path: str,
        include_ignored: bool = False,
        include_git: bool = False,
        max_bytes: int = DEFAULT_WORKSPACE_BYTES,
    ) -> Dict[str, Any]:
        """Pack a local directory, upload it and import it as the thread's workspace.

        In a git work tree the archive holds the files git lists as tracked, or as untracked and
        not ignored (``include_ignored=True`` takes every file); elsewhere every file. ``.git``
        is left out unless ``include_git=True``. ``max_bytes`` is the deployment's
        ``CODING_WORKSPACE_BYTES``: a directory that holds more is refused before anything is
        uploaded (Core refuses it too). The uploaded archive is deleted from the Files service
        once Core has answered the import, whatever the answer: the workspace holds its own copy.
        """
        directory = os.path.abspath(path)
        if not os.path.isdir(directory):
            raise NotADirectoryError(directory)
        names = _selected(
            directory, include_ignored=include_ignored, include_git=include_git
        )
        if _size(directory, names) > max_bytes:
            raise WorkspaceTooLarge(
                "The directory holds more than the workspace may "
                f"({max_bytes} bytes); nothing was uploaded."
            )
        with tempfile.TemporaryDirectory(prefix="pd-workspace-") as scratch:
            archive_path = os.path.join(scratch, "workspace.tar.gz")
            with tarfile.open(archive_path, "w:gz") as archive:
                for name in names:
                    archive.add(
                        os.path.join(directory, name),
                        arcname=name,
                        recursive=False,
                        filter=_anonymous,
                    )
            with open(archive_path, "rb") as handle:
                uploaded = self.client.post(
                    "/v1/uploads",
                    data={"purpose": "assistants"},
                    files={"file": ("workspace.tar.gz", handle, "application/gzip")},
                    timeout=TRANSFER_TIMEOUT,
                )
            uploaded.raise_for_status()
        file_id = uploaded.json()["id"]
        logging_utility.info("Workspace archive uploaded as file %s", file_id)
        try:
            return self.import_archive(thread_id, file_id)
        finally:
            self._discard(file_id)

    def retrieve(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """The workspace's status (sizes and times), or ``None`` when the thread has none."""
        response = self.client.get(_path(thread_id))
        if response.status_code == 404 and _detail(response) == "Workspace not found":
            return None
        response.raise_for_status()
        return response.json()

    def export(self, thread_id: str, format: str = "diff") -> str:
        """Export as ``diff`` (against the imported baseline) or ``archive``; the file's id."""
        if format not in ("diff", "archive"):
            raise ValueError("format must be 'diff' or 'archive'.")
        response = self.client.post(
            f"{_path(thread_id)}/export",
            json={"format": format},
            timeout=TRANSFER_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()["file_id"]

    def download_diff(self, thread_id: str) -> str:
        """The workspace's changes as a diff that ``git apply`` takes.

        A file that is not UTF-8 text keeps its exact bytes in the exported file: use
        ``download_diff_bytes`` to get them unchanged.
        """
        return self.download_diff_bytes(thread_id).decode("utf-8", "replace")

    def download_diff_bytes(self, thread_id: str) -> bytes:
        """The workspace's changes as a diff, byte for byte: what ``git apply`` should get.

        The exported file is deleted from the Files service once read (``export`` keeps it).
        """
        file_id = self.export(thread_id, format="diff")
        try:
            response = self.client.get(
                f"/v1/files/{file_id}/base64", timeout=TRANSFER_TIMEOUT
            )
            response.raise_for_status()
            return base64.b64decode(response.json()["base64"])
        finally:
            self._discard(file_id)

    def delete(self, thread_id: str) -> None:
        """Remove the workspace; refused (409) while a coding session works on it."""
        response = self.client.delete(_path(thread_id), timeout=TRANSFER_TIMEOUT)
        if response.status_code == 404 and _detail(response) == "Workspace not found":
            return None
        response.raise_for_status()
        return None

    def _discard(self, file_id: str) -> None:
        """Delete a file that this client made for its own use; a failure is logged, not raised.

        Its caller never learns the file's id, so nobody else would delete it: every import from
        a directory and every diff would otherwise stay in the owner's Files.
        """
        try:
            response = self.client.delete(f"/v1/files/{file_id}")
        except httpx.HTTPError as exc:
            logging_utility.warning(
                "File %s was not deleted: %s", file_id, type(exc).__name__
            )
            return
        if response.is_error and response.status_code != 404:
            logging_utility.warning(
                "File %s was not deleted (HTTP %s)", file_id, response.status_code
            )


def _detail(response: httpx.Response) -> Optional[str]:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("detail") if isinstance(body, dict) else None
