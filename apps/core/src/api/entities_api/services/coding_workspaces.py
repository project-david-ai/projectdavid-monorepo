"""Core's client of the sandbox's coding workspaces (spec 016, contracts/workspace-session.md).

The sandbox service holds a thread's workspace and does every transfer in a one-off sandbox
execution; Core checks who may ask (the thread's owner) and moves the bytes between the Files
service and the sandbox. This module is the client of the sandbox's internal workspace routes,
with the service key. It sends the owner, the thread and the bytes, never a path or a file name,
and it turns every answer of the sandbox into one of the fixed texts below.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, BinaryIO, Iterator, Mapping, Optional

import httpx

from src.api.entities_api.services.sandbox_key import key_for_sandbox

log = logging.getLogger(__name__)

#: The fields of a workspace's status (contracts, section 2): sizes and times, no path.
STATUS_FIELDS = (
    "thread_id",
    "state",
    "bytes",
    "files",
    "created_at",
    "last_used_at",
    "expires_at",
    "session_live",
    "source_sha256",
    # Phase 2c: the id of the repository the workspace was cloned from (null otherwise), for
    # Core to check its binding against; the route answers the binding's names instead.
    "repository_id",
)
DEFAULT_WORKSPACE_BYTES = 1024**3
CHUNK = 1 << 20

TEXT_UNAVAILABLE = "Coding workspaces are not available."
TEXT_MISSING = "Workspace not found"
TEXT_BUSY = "The workspace is in use."
TEXT_TOO_LARGE = "The workspace would be larger than this deployment allows."
#: The owner has ``CODING_WORKSPACES_PER_OWNER`` workspaces already (tasks T087, INV-COD-33).
TEXT_LIMIT = "You have the most coding workspaces that this deployment allows."
#: The Files service's own words for a stored file it cannot read (as before phase 2a's T056).
TEXT_FILE_UNREADABLE = "Failed to retrieve file."
#: The import refusals: an archive is refused as a whole, in these words.
TEXT_IMPORT = {
    "not_an_archive": "The file is not a tar or zip archive.",
    "member_outside": "The archive has a member that lies outside the workspace.",
    "special_member": "The archive has a device or another special file.",
    "link_outside": "The archive has a link that leads outside the workspace.",
}


class WorkspaceFailure(Exception):
    """A refusal or a failure, with the status and the fixed text the route answers."""

    def __init__(self, status_code: int, text: str):
        super().__init__(text)
        self.status_code = status_code
        self.text = text


def workspace_limit(environ: Mapping[str, str] | None = None) -> int:
    """``CODING_WORKSPACE_BYTES`` as the sandbox reads it, so Core refuses an archive early."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("CODING_WORKSPACE_BYTES") or "").strip()
    if raw.isdecimal() and int(raw) > 0:
        return int(raw)
    return DEFAULT_WORKSPACE_BYTES


def configured(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the deployment has a sandbox service that Core can reach: its address and the
    service key. Without them every workspace route and every coding call is refused (503).
    """
    environ = os.environ if environ is None else environ
    return bool(environ.get("SANDBOX_SERVER_URL")) and bool(
        environ.get("SANDBOX_SERVICE_KEY") or environ.get("ADMIN_API_KEY")
    )


def _endpoint(path: str) -> tuple[str, dict[str, str]]:
    base, key = os.getenv("SANDBOX_SERVER_URL"), key_for_sandbox()
    if not base or not key:
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE)
    return base.rstrip("/") + "/ws/internal/coding/workspace/" + path, {
        "X-API-Key": key
    }


def _client(read_seconds: float) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(read_seconds, connect=5, write=read_seconds, pool=5),
        follow_redirects=False,
        trust_env=False,
    )


def _failure(response: httpx.Response) -> WorkspaceFailure:
    """The sandbox's answer as one of the fixed texts; nothing of its body reaches the caller."""
    try:
        code = response.json().get("detail")
    except (ValueError, AttributeError):
        code = None
    if response.status_code == 404:
        return WorkspaceFailure(404, TEXT_MISSING)
    if response.status_code == 409:
        return WorkspaceFailure(409, TEXT_BUSY)
    if response.status_code == 413:
        return WorkspaceFailure(413, TEXT_TOO_LARGE)
    if response.status_code == 429:
        return WorkspaceFailure(429, TEXT_LIMIT)
    if response.status_code == 422 and code in TEXT_IMPORT:
        return WorkspaceFailure(422, TEXT_IMPORT[code])
    return WorkspaceFailure(503, TEXT_UNAVAILABLE)


def _status(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE)
    return {field: body.get(field) for field in STATUS_FIELDS}


def _post(path: str, payload: Mapping[str, Any], *, read_seconds: float = 30):
    url, headers = _endpoint(path)
    try:
        with _client(read_seconds) as client:
            response = client.post(url, headers=headers, json=dict(payload))
    except httpx.HTTPError:
        log.warning("The sandbox's workspace route could not be reached.")
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE) from None
    if response.status_code != 200:
        raise _failure(response)
    return response


def status(owner_id: str, thread_id: str) -> Optional[dict[str, Any]]:
    """The thread's workspace, or ``None`` when it has none."""
    try:
        response = _post("status", {"owner_id": owner_id, "thread_id": thread_id})
    except WorkspaceFailure as failure:
        if failure.status_code == 404:
            return None
        raise
    return _status(response.json())


def create(owner_id: str, thread_id: str) -> dict[str, Any]:
    """An empty workspace for the thread, in place of the one it had."""
    response = _post(
        "create", {"owner_id": owner_id, "thread_id": thread_id}, read_seconds=120
    )
    return _status(response.json())


def _chunks(source: BinaryIO) -> Iterator[bytes]:
    source.seek(0)
    while True:
        data = source.read(CHUNK)
        if not data:
            return
        yield data


def fetch_archive(
    db, file_id: str, destination: Path, *, limit: int, owner_id: str
) -> None:
    """Write the stored bytes of the file ``file_id`` to ``destination``, a file on Core's own
    disk, from which an import streams them to the sandbox: Core never holds an archive in
    memory (spec 016, E43, T056). Independently verifies at the storage boundary that the file
    exists, is live (not soft-deleted), and belongs to ``owner_id`` before opening storage.
    Bytes past ``limit`` are refused all the same.
    """
    from projectdavid_orm import File, FileStorage
    from projectdavid_services.storage import get_storage_backend

    if not isinstance(owner_id, str) or not owner_id.strip():
        raise WorkspaceFailure(404, "File not found")
    file_record = (
        db.query(File)
        .filter(
            File.id == file_id,
            File.user_id == owner_id,
            File.deleted_at.is_(None),
        )
        .first()
    )
    if file_record is None:
        raise WorkspaceFailure(404, "File not found")

    storage = db.query(FileStorage).filter(FileStorage.file_id == file_id).first()
    if storage is None or not storage.storage_path:
        raise WorkspaceFailure(404, "File storage record not found")
    try:
        backend = get_storage_backend(storage.storage_system)
        try:
            backend.download_to_path(storage.storage_path, str(destination))
        finally:
            backend.close()
    except Exception:
        log.warning("A stored archive could not be read for an import.")
        raise WorkspaceFailure(500, TEXT_FILE_UNREADABLE) from None
    if destination.stat().st_size > limit:
        raise WorkspaceFailure(413, TEXT_TOO_LARGE)


def import_archive(owner_id: str, thread_id: str, archive: BinaryIO) -> dict[str, Any]:
    """The thread's workspace made from an archive; the extraction runs in a sandbox."""
    url, headers = _endpoint("import")
    try:
        with _client(900) as client:
            response = client.post(
                url,
                headers=dict(headers, **{"Content-Type": "application/octet-stream"}),
                params={"owner_id": owner_id, "thread_id": thread_id},
                content=_chunks(archive),
            )
    except httpx.HTTPError:
        log.warning("The sandbox's workspace import could not be reached.")
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE) from None
    if response.status_code != 200:
        raise _failure(response)
    return _status(response.json())


def export(
    owner_id: str, thread_id: str, fmt: str, sink: BinaryIO, *, limit: int
) -> int:
    """Write the export's bytes to ``sink``; refuse with 413 past ``limit`` bytes."""
    url, headers = _endpoint("export")
    written = 0
    try:
        with _client(900) as client:
            with client.stream(
                "POST",
                url,
                headers=headers,
                json={"owner_id": owner_id, "thread_id": thread_id, "format": fmt},
            ) as response:
                if response.status_code != 200:
                    response.read()
                    raise _failure(response)
                for data in response.iter_bytes(CHUNK):
                    written += len(data)
                    if written > limit:
                        raise WorkspaceFailure(413, TEXT_TOO_LARGE)
                    sink.write(data)
    except httpx.HTTPError:
        log.warning("The sandbox's workspace export could not be reached.")
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE) from None
    return written


def delete(owner_id: str, thread_id: str) -> bool:
    """Remove the thread's workspace; ``False`` when it had none."""
    response = _post(
        "delete", {"owner_id": owner_id, "thread_id": thread_id}, read_seconds=120
    )
    try:
        return bool(response.json().get("deleted"))
    except (ValueError, AttributeError):
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE) from None


def clone(
    owner_id: str,
    thread_id: str,
    *,
    socket: str,
    host: str,
    full_name: str,
    repository_id: int,
    branch: str,
    base: str,
    seconds: int,
) -> tuple[dict[str, Any], str]:
    """The thread's workspace cloned from its repository (phase 2c): the clone runs in a
    one-off sandbox whose only way out is the clone's own git socket. The sandbox gets names
    (the operator's git host among them) and the socket, never a token. Answers the status and
    the commit the work starts from.
    """
    from src.api.entities_api.services import coding_git

    url, headers = _endpoint("clone")
    try:
        with _client(seconds + 120) as client:
            response = client.post(
                url,
                headers=headers,
                json={
                    "owner_id": owner_id,
                    "thread_id": thread_id,
                    "socket": socket,
                    "host": host,
                    "repository": full_name,
                    "repository_id": repository_id,
                    "branch": branch,
                    "base": base,
                    "seconds": seconds,
                },
            )
    except httpx.HTTPError:
        log.warning("The sandbox's workspace clone could not be reached.")
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE) from None
    if response.status_code != 200:
        try:
            code = response.json().get("detail")
        except (ValueError, AttributeError):
            code = None
        if response.status_code == 409:
            raise WorkspaceFailure(409, TEXT_BUSY)
        if response.status_code == 413:
            raise WorkspaceFailure(413, TEXT_TOO_LARGE)
        if response.status_code == 429:
            raise WorkspaceFailure(429, TEXT_LIMIT)
        if response.status_code == 504:
            raise WorkspaceFailure(504, coding_git.TEXT_CLONE_TIME)
        if response.status_code == 422 and code == "base_missing":
            raise WorkspaceFailure(422, coding_git.TEXT_INVALID)
        if response.status_code == 502:
            raise WorkspaceFailure(502, coding_git.TEXT_CLONE)
        raise WorkspaceFailure(503, TEXT_UNAVAILABLE)
    body = response.json()
    status = _status(body)
    base_commit = body.get("base_commit") if isinstance(body, dict) else None
    if (
        not isinstance(base_commit, str)
        or len(base_commit) != 40
        or any(c not in "0123456789abcdef" for c in base_commit)
        or status.get("repository_id") != repository_id
    ):
        raise WorkspaceFailure(502, coding_git.TEXT_CLONE)
    return status, base_commit


def _delete_quietly(owner_id: str, thread_id: str) -> None:
    try:
        delete(owner_id, thread_id)
    except WorkspaceFailure as failure:
        if failure.status_code != 503:
            # In use: the session closes when idle, and retention removes the workspace.
            return
        log.warning("A deleted thread's workspace was left to its retention.")


def delete_after_thread(owner_id: Optional[str], thread_id: str) -> None:
    """Remove a deleted thread's workspace without waiting; retention is the fallback."""
    if not owner_id or not os.getenv("SANDBOX_SERVER_URL"):
        return
    threading.Thread(
        target=_delete_quietly, args=(owner_id, thread_id), daemon=True
    ).start()
