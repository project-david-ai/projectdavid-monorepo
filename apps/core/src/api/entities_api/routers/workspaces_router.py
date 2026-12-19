"""The coding workspace of a thread (spec 016, contracts/workspace-session.md, section 2).

Only the thread's owner reaches its workspace. Every other caller, a participant included, gets
the answer for a thread that does not exist, so a route never confirms another tenant's thread
(INV-IAM-08). The sandbox service holds the workspace and does the transfers in one-off sandbox
executions; this router checks the caller and moves the bytes between the Files service and the
sandbox. A read-only key may read the status and nothing else (INV-AUT-11).
"""

from __future__ import annotations

import tempfile
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from projectdavid_common.utilities.logging_service import LoggingUtility
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import Thread
from src.api.entities_api.services import coding_workspaces
from src.api.entities_api.services.coding_workspaces import WorkspaceFailure
from src.api.entities_api.services.file_service import FileService

router = APIRouter(prefix="/threads", tags=["Coding workspaces"])
logging_utility = LoggingUtility()

TEXT_THREAD_MISSING = "Thread not found"
TEXT_FILE_MISSING = "File not found"
# What an export is stored as: names that the Files service accepts as they are.
EXPORT_NAMES = {"diff": "workspace-{}.diff.txt", "archive": "workspace-{}.tar.gz"}


class WorkspacePut(BaseModel):
    """``{}`` for an empty workspace, or the id of an archive of the caller's to import."""

    model_config = ConfigDict(extra="forbid")
    source_file_id: Optional[str] = Field(default=None, min_length=1, max_length=128)


class WorkspaceExport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["diff", "archive"]


class WorkspaceStatus(BaseModel):
    thread_id: str
    state: str
    bytes: int
    files: int
    created_at: int
    last_used_at: int
    expires_at: int
    session_live: bool
    source_sha256: Optional[str] = None


class WorkspaceExported(BaseModel):
    file_id: str


def _owned_thread(db: Session, thread_id: str, user_id: str) -> Thread:
    """The caller's own thread; anything else is answered like a missing one."""
    thread = db.get(Thread, thread_id)
    if thread is None or not user_id or thread.owner_id != user_id:
        raise HTTPException(status_code=404, detail=TEXT_THREAD_MISSING)
    return thread


def _refused(failure: WorkspaceFailure) -> HTTPException:
    return HTTPException(status_code=failure.status_code, detail=failure.text)


@router.put("/{thread_id}/workspace", response_model=WorkspaceStatus)
def put_workspace(
    thread_id: str,
    request: Optional[WorkspacePut] = Body(default=None),
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Make the thread's workspace, empty or from an archive; it replaces the one it had."""
    owner_id = auth_key.user_id
    _owned_thread(db, thread_id, owner_id)
    source = request.source_file_id if request is not None else None
    try:
        if source is None:
            return coding_workspaces.create(owner_id, thread_id)
        files = FileService(db)
        # The Files service answers another tenant's file like a missing one (INV-IAM-08).
        record = files.get_file_by_id(source, user_id=owner_id)
        if record is None:
            raise HTTPException(status_code=404, detail=TEXT_FILE_MISSING)
        if int(record.get("bytes") or 0) > coding_workspaces.workspace_limit():
            raise HTTPException(
                status_code=413, detail=coding_workspaces.TEXT_TOO_LARGE
            )
        archive = files.get_file_as_object(source, user_id=owner_id)
        try:
            return coding_workspaces.import_archive(owner_id, thread_id, archive)
        finally:
            archive.close()
    except WorkspaceFailure as failure:
        raise _refused(failure) from None


@router.get("/{thread_id}/workspace", response_model=WorkspaceStatus)
def get_workspace(
    thread_id: str,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The workspace's sizes and times: no path and no content."""
    _owned_thread(db, thread_id, auth_key.user_id)
    try:
        found = coding_workspaces.status(auth_key.user_id, thread_id)
    except WorkspaceFailure as failure:
        raise _refused(failure) from None
    if found is None:
        raise HTTPException(status_code=404, detail=coding_workspaces.TEXT_MISSING)
    return found


@router.post(
    "/{thread_id}/workspace/export",
    response_model=WorkspaceExported,
    status_code=status.HTTP_201_CREATED,
)
def export_workspace(
    thread_id: str,
    request: WorkspaceExport,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """A diff against the baseline, or an archive of the tree, as a file of the owner."""
    owner_id = auth_key.user_id
    _owned_thread(db, thread_id, owner_id)
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as output:
        try:
            coding_workspaces.export(
                owner_id,
                thread_id,
                request.format,
                output,
                limit=coding_workspaces.workspace_limit(),
            )
        except WorkspaceFailure as failure:
            raise _refused(failure) from None
        output.seek(0)
        upload = type(
            "Upload",
            (),
            {
                "filename": EXPORT_NAMES[request.format].format(thread_id),
                "content_type": None,
                "file": output,
            },
        )
        created = FileService(db).upload_file(
            file=upload,
            request=type("Req", (), {"purpose": "assistants", "user_id": owner_id}),
        )
    logging_utility.info("Workspace export stored as file %s", created.id)
    return {"file_id": created.id}


@router.delete(
    "/{thread_id}/workspace",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_workspace(
    thread_id: str,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Remove the workspace and its undo history; 409 while a session works on it."""
    _owned_thread(db, thread_id, auth_key.user_id)
    try:
        deleted = coding_workspaces.delete(auth_key.user_id, thread_id)
    except WorkspaceFailure as failure:
        raise _refused(failure) from None
    if not deleted:
        raise HTTPException(status_code=404, detail=coding_workspaces.TEXT_MISSING)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
