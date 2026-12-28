"""The coding workspace of a thread (spec 016, contracts/workspace-session.md, section 2).

Only the thread's owner reaches its workspace. Every other caller, a participant included, gets
the answer for a thread that does not exist, so a route never confirms another tenant's thread
(INV-IAM-08). The sandbox service holds the workspace and does the transfers in one-off sandbox
executions; this router checks the caller and moves the bytes between the Files service and the
sandbox. A read-only key may read the status and nothing else (INV-AUT-11). A workspace cloned
from a repository may have a pull request opened from its branch, at its owner's request only
(tasks T074, INV-COD-25).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from projectdavid_common.utilities.logging_service import LoggingUtility
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import Thread
from src.api.entities_api.services import coding_git, coding_workspaces
from src.api.entities_api.services.coding_git import GitFailure
from src.api.entities_api.services.coding_workspaces import WorkspaceFailure
from src.api.entities_api.services.file_service import FileService

router = APIRouter(prefix="/threads", tags=["Coding workspaces"])
logging_utility = LoggingUtility()

TEXT_THREAD_MISSING = "Thread not found"
TEXT_FILE_MISSING = "File not found"
# What an export is stored as: names that the Files service accepts as they are.
EXPORT_NAMES = {"diff": "workspace-{}.diff.txt", "archive": "workspace-{}.tar.gz"}


class WorkspacePut(BaseModel):
    """``{}`` for an empty workspace, the id of an archive of the caller's to import, or
    (phase 2c) a repository to clone, with the session's branch and the branch it starts
    from. The names are checked by Core, with one fixed text (contracts/git-push.md, 2).
    """

    model_config = ConfigDict(extra="forbid")
    source_file_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    repository: Optional[str] = None
    branch: Optional[str] = None
    base: Optional[str] = None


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
    # Phase 2c: the repository the workspace was cloned from, the session's branch and the
    # commit it started from; null for a workspace that was not cloned.
    repository: Optional[str] = None
    branch: Optional[str] = None
    base_commit: Optional[str] = None


class WorkspaceExported(BaseModel):
    file_id: str


class PullRequestOpen(BaseModel):
    """A pull request from the workspace's own branch (tasks T074): its title, its text, the
    branch of the repository that it goes into (the repository's default branch when it is left
    out) and whether it is a draft. No field names the head: it is the workspace's branch.
    """

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=coding_git.MAX_TITLE_CHARS)
    body: Optional[str] = Field(default=None, max_length=coding_git.MAX_BODY_CHARS)
    base: Optional[str] = Field(default=None, min_length=1, max_length=255)
    draft: bool = False


class PullRequestOpened(BaseModel):
    number: int
    url: str
    head: str
    base: str
    draft: bool
    # False when a pull request from the branch into that base was open already.
    created: bool


def _owned_thread(db: Session, thread_id: str, user_id: str) -> Thread:
    """The caller's own thread; anything else is answered like a missing one."""
    thread = db.get(Thread, thread_id)
    if thread is None or not user_id or thread.owner_id != user_id:
        raise HTTPException(status_code=404, detail=TEXT_THREAD_MISSING)
    return thread


def _outlived(db: Session, owner_id: str, thread_id: str) -> None:
    """The thread again, read afresh, once its workspace is made: the deletion of a thread
    looks for its workspace once, so one that was made after that goes now (spec 016 T241).
    """
    db.rollback()  # a new transaction: another one committed the deletion
    if db.execute(select(Thread.id).where(Thread.id == thread_id)).first() is not None:
        return
    try:
        coding_workspaces.delete(owner_id, thread_id)
    except WorkspaceFailure:
        logging_utility.warning(
            "A deleted thread's workspace was left to its retention."
        )
    raise HTTPException(status_code=404, detail=TEXT_THREAD_MISSING)


def _refused(failure: WorkspaceFailure | GitFailure) -> HTTPException:
    return HTTPException(status_code=failure.status_code, detail=failure.text)


def _answer(found: dict, binding) -> dict:
    """The status with the binding's names, never the sandbox's repository id."""
    answer = {k: v for k, v in found.items() if k != "repository_id"}
    answer.update(coding_git.binding_fields(binding))
    return answer


def _unbind(db: Session, thread_id: str) -> None:
    """The binding goes with the workspace it describes (INV-COD-04)."""
    coding_git.delete_binding(db, thread_id)
    db.commit()


def _from_repository(
    db: Session, owner_id: str, thread_id: str, request: WorkspacePut
) -> dict:
    """A workspace cloned from a repository that the owner's linked account can read
    (contracts/git-push.md, section 2): checks in order, a read token on a socket of the
    clone's own, the clone in a one-off sandbox, the socket closed (which revokes the token),
    then the binding."""
    found = coding_workspaces.status(owner_id, thread_id)
    if found is not None and found.get("session_live"):
        raise WorkspaceFailure(409, coding_workspaces.TEXT_BUSY)
    config, installation, repository, branch, base, client = coding_git.prepare_binding(
        db, owner_id, thread_id, request.repository, request.branch, request.base
    )
    socket, key = coding_git.open_clone_socket(
        config, client, installation, repository, owner_id, branch
    )
    try:
        cloned, base_commit = coding_workspaces.clone(
            owner_id,
            thread_id,
            socket=socket,
            host=config.host.host,
            full_name=repository.full_name,
            repository_id=repository.id,
            branch=branch,
            base=base or repository.default_branch,
            seconds=config.clone_seconds,
        )
    finally:
        coding_git.close_clone_socket(config, key)
    try:
        binding = coding_git.store_binding(
            db,
            owner_id,
            thread_id,
            repository,
            branch,
            base_commit,
            host=config.host.host,
        )
    except IntegrityError:
        # The binding has no thread to belong to: it was deleted while the clone was made.
        _outlived(db, owner_id, thread_id)
        raise
    logging_utility.info("Workspace of thread %s cloned from its repository", thread_id)
    return _answer(cloned, binding)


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
    if request is not None and (
        request.repository is not None
        or request.branch is not None
        or request.base is not None
    ):
        if source is not None or request.repository is None:
            raise HTTPException(status_code=422, detail=coding_git.TEXT_INVALID)
        try:
            return _from_repository(db, owner_id, thread_id, request)
        except (WorkspaceFailure, GitFailure) as failure:
            raise _refused(failure) from None
    try:
        if source is None:
            created = coding_workspaces.create(owner_id, thread_id)
            _outlived(db, owner_id, thread_id)
            _unbind(db, thread_id)
            return _answer(created, None)
        files = FileService(db)
        # The Files service answers another tenant's file like a missing one (INV-IAM-08).
        record = files.get_file_by_id(source, user_id=owner_id)
        if record is None:
            raise HTTPException(status_code=404, detail=TEXT_FILE_MISSING)
        limit = coding_workspaces.workspace_limit()
        if int(record.get("bytes") or 0) > limit:
            raise HTTPException(
                status_code=413, detail=coding_workspaces.TEXT_TOO_LARGE
            )
        # The archive goes from the Files service to a file on Core's disk and from there to
        # the sandbox in chunks: Core never holds it in memory (spec 016, T056).
        with tempfile.TemporaryDirectory(prefix="coding-import-") as scratch:
            path = Path(scratch) / "archive"
            coding_workspaces.fetch_archive(
                db, source, path, limit=limit, owner_id=owner_id
            )
            with path.open("rb") as archive:
                imported = coding_workspaces.import_archive(
                    owner_id, thread_id, archive
                )
        _outlived(db, owner_id, thread_id)
        _unbind(db, thread_id)
        return _answer(imported, None)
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
    binding = coding_git.binding_of(
        db, thread_id, auth_key.user_id, coding_git.configured_host()
    )
    if binding is not None and (
        found is None or found.get("repository_id") != binding.repository_id
    ):
        # The workspace it described expired or was replaced: the binding goes with it.
        _unbind(db, thread_id)
        binding = None
    if found is None:
        raise HTTPException(status_code=404, detail=coding_workspaces.TEXT_MISSING)
    return _answer(found, binding)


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


@router.post(
    "/{thread_id}/workspace/pull-request",
    response_model=PullRequestOpened,
    status_code=status.HTTP_201_CREATED,
)
def open_pull_request(
    thread_id: str,
    request: PullRequestOpen,
    response: Response,
    db: Session = Depends(get_db),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Open a pull request from the workspace's branch on GitHub: 201 when it is opened, 200
    with the open one when a pull request from that branch into that base exists already.
    """
    owner_id = auth_key.user_id
    _owned_thread(db, thread_id, owner_id)
    try:
        opened = coding_git.open_pull_request(
            db,
            owner_id,
            thread_id,
            title=request.title,
            body=request.body,
            base=request.base,
            draft=request.draft,
        )
    except GitFailure as failure:
        raise _refused(failure) from None
    if not opened["created"]:
        response.status_code = status.HTTP_200_OK
    logging_utility.info(
        "Pull request of thread %s %s",
        thread_id,
        "opened" if opened["created"] else "found open",
    )
    return opened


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
    _unbind(db, thread_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=coding_workspaces.TEXT_MISSING)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
