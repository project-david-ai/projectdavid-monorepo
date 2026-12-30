"""An owner's linked GitHub account, for git in coding sessions (spec 016 phase 2c).

contracts/git-push.md, section 2: the owner starts a sign-in (a state of 32 random bytes and a
PKCE verifier, kept under the state's SHA-256 with the owner in Redis for
``CODING_GIT_LINK_SECONDS``, usable once), GitHub sends the browser back to the client's own page,
and the client completes it with the owner's own key. Core exchanges the code with the state's
verifier, reads the account's id and login, deletes that user token at once and keeps the link,
which holds no token. A state issued to another owner, used or expired, and a code that GitHub
refuses, get one fixed text. Deleting the link closes the git sockets of the owner's sessions,
which revokes their tokens (INV-COD-22, INV-COD-23).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.entities_api.dependencies import get_api_key, get_db, get_redis
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import coding_git
from src.api.entities_api.services.coding_git import GitFailure

router = APIRouter(prefix="/git/links", tags=["Git links"])


class LinkComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=512)
    state: str = Field(min_length=1, max_length=512)


class LinkStarted(BaseModel):
    authorize_url: str
    expires_at: str


class GitLink(BaseModel):
    host: str
    account_id: int
    login: str
    linked_at: str


def _refused(failure: GitFailure) -> HTTPException:
    return HTTPException(status_code=failure.status_code, detail=failure.text)


@router.post("/github", response_model=LinkStarted, status_code=status.HTTP_201_CREATED)
async def start_github_link(
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """GitHub's sign-in address for the operator's app, with a state for this owner."""
    try:
        key, record, seconds, answer = coding_git.start_link(auth_key.user_id)
    except GitFailure as failure:
        raise _refused(failure) from None
    try:
        await redis.set(key, record, ex=seconds)
    except RedisError:
        raise HTTPException(
            status_code=503, detail=coding_git.TEXT_UNAVAILABLE
        ) from None
    return answer


@router.post("/github/complete", response_model=GitLink)
async def complete_github_link(
    request: LinkComplete,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """The owner's own request completes the owner's own sign-in, once."""
    owner_id = auth_key.user_id
    try:
        coding_git.require_enabled(owner_id)
        try:
            # Read and removed at once: a state is usable once, whoever presents it.
            record = await redis.getdel(coding_git.link_key(request.state))
        except RedisError:
            raise GitFailure(503, coding_git.TEXT_UNAVAILABLE) from None
        verifier = coding_git.state_verifier(record, owner_id)
        return await run_in_threadpool(
            coding_git.complete_link, db, owner_id, request.code, verifier
        )
    except GitFailure as failure:
        raise _refused(failure) from None


@router.get("/github", response_model=GitLink)
def read_github_link(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The owner's link: the account's id and login, never a token."""
    try:
        return coding_git.read_link(db, auth_key.user_id)
    except GitFailure as failure:
        raise _refused(failure) from None


@router.delete(
    "/github", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_github_link(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Remove the owner's link; the git sockets of their sessions close at once."""
    coding_git.delete_link(db, auth_key.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
