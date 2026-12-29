"""The owner's side of memory across sessions (spec 020): read and delete the notes.

Every route serves the key's own account only; another tenant's note is not found (INV-MEM-04).
Notes are written by agents during Runs, never through the API.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from src.api.entities_api.dependencies import get_api_key
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import agent_memory

router = APIRouter()

TEXT_END_USER = "end_user is a name of 1 to 128 characters with no control character."
TEXT_WHICH = "Name the notes to delete: end_user=<name>, or all=true for every one."


class MemoryRead(BaseModel):
    id: str
    object: Literal["memory"] = "memory"
    #: The end user the note is about; null for the account's own memory.
    end_user: Optional[str] = None
    content: str
    assistant_id: Optional[str] = None
    thread_id: Optional[str] = None
    created_at: int


class MemoryList(BaseModel):
    object: Literal["list"] = "list"
    data: List[MemoryRead]
    has_more: bool
    last_id: Optional[str] = None


class MemoryDeleted(BaseModel):
    id: str
    object: Literal["memory.deleted"] = "memory.deleted"
    deleted: bool = True


class MemoriesDeleted(BaseModel):
    object: Literal["memory.deleted"] = "memory.deleted"
    deleted: int


def _end_user(value: Optional[str]) -> Optional[str]:
    if value is not None and not agent_memory.valid_end_user(value):
        raise HTTPException(status_code=422, detail=TEXT_END_USER)
    return value


@router.get("/memories", response_model=MemoryList)
def list_memories(
    end_user: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    after: Optional[str] = Query(None, max_length=64),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    notes, has_more = agent_memory.list_notes(
        auth_key.user_id, end_user=_end_user(end_user), limit=limit, after=after
    )
    return MemoryList(
        data=[MemoryRead(**note) for note in notes],
        has_more=has_more,
        last_id=notes[-1]["id"] if notes else None,
    )


@router.delete("/memories/{memory_id}", response_model=MemoryDeleted)
def delete_memory(memory_id: str, auth_key: ApiKeyModel = Depends(get_api_key)):
    agent_memory.delete_of_owner(auth_key.user_id, memory_id)
    return MemoryDeleted(id=memory_id)


@router.delete("/memories", response_model=MemoriesDeleted)
def delete_memories(
    end_user: Optional[str] = Query(None),
    everything: bool = Query(False, alias="all"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    # Exactly one of the two, so that a forgotten filter never deletes every note.
    if (end_user is not None) == everything:
        raise HTTPException(status_code=400, detail=TEXT_WHICH)
    return MemoriesDeleted(
        deleted=agent_memory.delete_many_of_owner(
            auth_key.user_id, end_user=_end_user(end_user)
        )
    )
