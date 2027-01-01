"""The repositories and branches that an owner can start a coding workspace from (spec 016, FR-121).

contracts/git-push.md, section 12: both lists are GitHub's answer of the moment, for the owner's
linked account alone (INV-COD-61). Every list spends the limits of the operator's one GitHub App, so
an owner's requests are counted in Redis before GitHub is asked; one that cannot be counted is not
made.
"""

from __future__ import annotations

import time
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.entities_api.dependencies import get_api_key, get_db, get_redis
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import coding_git, coding_repositories
from src.api.entities_api.services.coding_git import GitFailure

router = APIRouter(prefix="/git/repositories", tags=["Git repositories"])


class RepositoryChoice(BaseModel):
    repository: str = Field(
        description="`<host>/<owner>/<name>`, as a workspace's `repository` takes it."
    )
    private: bool
    default_branch: str
    can_push: bool = Field(
        description="Whether the linked account may push to it. A session can read it either way."
    )
    pushed_at: Optional[str] = None


class RepositoryList(BaseModel):
    host: str
    accounts: List[str] = Field(
        description="The GitHub accounts whose repositories are in the list."
    )
    repositories: List[RepositoryChoice]
    complete: bool = Field(
        description="False when there are more than the list holds, a part could not be read, or "
        "nothing of the account that was named is listed."
    )


class BranchList(BaseModel):
    repository: str
    default_branch: str
    branches: List[str] = Field(description="The default branch first, then by name.")
    branch_prefix: str = Field(
        description="What the deployment puts before the name of a session's own branch."
    )
    complete: bool


def _refused(failure: GitFailure) -> HTTPException:
    return HTTPException(status_code=failure.status_code, detail=failure.text)


async def _counted(redis: Redis, owner_id: str) -> None:
    """One more list for the owner in this minute, or the fixed refusal."""
    minute = int(time.time() // 60)
    key = f"coding_git_lists:{coding_git.owner_hash(owner_id)}:{minute}"
    try:
        asked = await redis.incr(key)
        if asked == 1:
            await redis.expire(key, 120)
    except RedisError:
        raise GitFailure(503, coding_git.TEXT_UNAVAILABLE) from None
    if asked > coding_repositories.LISTS_PER_MINUTE:
        raise GitFailure(429, coding_repositories.TEXT_TOO_MANY)


@router.get("", response_model=RepositoryList)
async def list_repositories(
    account: Optional[str] = None,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """The repositories that the owner's linked account can use through the app, the last pushed
    to first. Without `account`, those of the linked account and of the organisations that it
    shows itself a member of; with it, those of that one person or organisation."""
    owner_id = auth_key.user_id
    try:
        coding_git.require_enabled(owner_id)
        await _counted(redis, owner_id)
        return await run_in_threadpool(
            coding_repositories.repositories, db, owner_id, account
        )
    except GitFailure as failure:
        raise _refused(failure) from None


@router.get("/{owner}/{name}/branches", response_model=BranchList)
async def list_branches(
    owner: str,
    name: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """The branches of a repository that the owner's linked account can read."""
    owner_id = auth_key.user_id
    try:
        coding_git.require_enabled(owner_id)
        await _counted(redis, owner_id)
        return await run_in_threadpool(
            coding_repositories.branches, db, owner_id, f"{owner}/{name}"
        )
    except GitFailure as failure:
        raise _refused(failure) from None
