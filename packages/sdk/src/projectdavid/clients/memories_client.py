"""What agents have saved about the account's end users: memory across sessions (Core's spec 020).

An Assistant opts in with ``{"type": "memory"}`` in its ``tools``, and a Thread names the end user
it serves (``client.threads.create_thread(end_user=...)``). Notes are written by agents during
Runs, never through this client; the owner of the key reads and deletes them here.
"""

from __future__ import annotations

from typing import List, Literal, Optional
from urllib.parse import quote

from pydantic import BaseModel

from projectdavid.clients.base_client import BaseAPIClient

#: The route of the account's saved notes.
MEMORIES_PATH = "/v1/memories"


class MemoryRead(BaseModel):
    """One saved note."""

    id: str
    object: Literal["memory"] = "memory"
    #: The end user it is about; None for the account's own memory.
    end_user: Optional[str] = None
    content: str
    assistant_id: Optional[str] = None
    thread_id: Optional[str] = None
    created_at: int


class MemoryList(BaseModel):
    """One page of notes, the newest first."""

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


class MemoriesClient(BaseAPIClient):
    """``client.memories``: read and delete the notes of the account."""

    def list_memories(
        self,
        *,
        end_user: Optional[str] = None,
        limit: int = 20,
        after: Optional[str] = None,
    ) -> MemoryList:
        """A page of notes, newest first, of one end user or of every one.

        Pass the last note's id (``page.last_id``) as ``after`` for the next page.
        """
        params: dict[str, str] = {"limit": str(limit)}
        if end_user is not None:
            params["end_user"] = end_user
        if after is not None:
            params["after"] = after
        response = self.client.get(MEMORIES_PATH, params=params)
        response.raise_for_status()
        return MemoryList.model_validate(response.json())

    def delete_memory(self, memory_id: str) -> MemoryDeleted:
        """Delete one note."""
        if not memory_id:
            raise ValueError("Name the note to delete.")
        response = self.client.delete(f"{MEMORIES_PATH}/{quote(memory_id, safe='')}")
        response.raise_for_status()
        return MemoryDeleted.model_validate(response.json())

    def delete_memories(
        self, *, end_user: Optional[str] = None, delete_all: bool = False
    ) -> MemoriesDeleted:
        """Delete every note of one end user, or (``delete_all=True``) every note of the account."""
        if (end_user is not None) == delete_all:
            raise ValueError(
                "Name the notes to delete: end_user=..., or delete_all=True."
            )
        params = {"all": "true"} if end_user is None else {"end_user": end_user}
        response = self.client.delete(MEMORIES_PATH, params=params)
        response.raise_for_status()
        return MemoriesDeleted.model_validate(response.json())
