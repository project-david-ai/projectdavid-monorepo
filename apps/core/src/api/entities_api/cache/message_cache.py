# src/api/entities_api/cache/message_cache.py
import asyncio
import json
import os
from typing import Dict, List, Union

from projectdavid_common.utilities.logging_service import LoggingUtility
from redis import Redis as SyncRedis

from src.api.entities_api.services.request_activity import run_tracked_sync

try:
    from redis.asyncio import Redis as AsyncRedis
except ImportError:

    class AsyncRedis:
        pass


LOG = LoggingUtility()
REDIS_HISTORY_TTL = int(os.getenv("REDIS_HISTORY_TTL_SECONDS", "3600"))

#: The most messages that the cache keeps of a thread, and how many of the oldest go at once
#: when there would be more. Were they dropped one by one, the first call of every Run of a long
#: thread would begin at another message, and no prompt cache could serve it (INV-RUN-08).
HISTORY_LIMIT = 200
HISTORY_STEP = 50

#: How long after a deletion no copy of a thread's history is kept: longer than a load of one, or
#: the transaction that deletes, takes. A load that read the thread before the deletion was
#: committed could otherwise put the deleted text back (INV-CNV-10).
DELETION_FENCE_SECONDS = 300


def _fence_key(thread_id: str) -> str:
    return f"thread:{thread_id}:history:deleted"


def _kept(messages: List[Dict]) -> List[Dict]:
    """The end of a whole thread that the cache keeps: what appending each message leaves."""
    over = max(0, len(messages) - HISTORY_LIMIT)
    return messages[-(-over // HISTORY_STEP) * HISTORY_STEP :]


class MessageCache:
    """
    Redis-backed message history cache.

    CONTRACT — what the cache stores vs what the LLM receives:

    Redis stores LEAN messages:
        {"role": "user", "content": "...", "attachments": [{"type": "image", "file_id": "file_xxx"}]}

    The "attachments" key carries only file_id references — never base64 bytes.
    Image hydration (file_id → base64 Qwen array) happens in ContextMixin
    just before LLM dispatch via NativeExecutionService.hydrate_messages().

    A list holds the whole thread, or its end (``HISTORY_LIMIT``): a message is appended to a
    list that is there (RPUSHX) and never starts one. A list that expired would otherwise come
    back with that one message, and the model would be sent it as the whole conversation; as it
    is, the next read finds no list and loads the thread from the database (INV-CNV-10).

    Something that is deleted from a thread leaves the copy too: the copy is dropped before the
    deletion is committed, and for a while afterwards a list that is loaded is not kept
    (``forget_deleted_sync``).

    This means:
      - Redis stays small regardless of how many images a thread has
      - Expired-file handling is always fresh (hydration at dispatch time)
      - No TTL mismatch between Redis and Samba file expiry
    """

    def __init__(self, redis: Union[SyncRedis, "AsyncRedis"]):
        self.redis = redis

    # ------------------------------------------------------------------
    # Lazy service accessors
    # ------------------------------------------------------------------

    @property
    def _message_svc(self):
        if (
            not hasattr(self, "_message_svc_instance")
            or self._message_svc_instance is None
        ):
            from src.api.entities_api.services.message_service import MessageService

            self._message_svc_instance = MessageService()
        return self._message_svc_instance

    @property
    def _native_exec(self):
        if (
            not hasattr(self, "_native_exec_instance")
            or self._native_exec_instance is None
        ):
            from src.api.entities_api.services.native_execution_service import (
                NativeExecutionService,
            )

            self._native_exec_instance = NativeExecutionService()
        return self._native_exec_instance

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _cache_key(self, thread_id: str) -> str:
        return f"thread:{thread_id}:history"

    # ------------------------------------------------------------------
    # Asynchronous Methods
    # ------------------------------------------------------------------

    async def get_history(self, thread_id: str) -> List[Dict]:
        """
        Retrieve lean message history from Redis, falling back to DB on a
        cache miss.

        Returns lean dicts — attachment file_ids preserved, no base64.
        Callers must hydrate images before LLM dispatch.
        """
        key = self._cache_key(thread_id)

        if isinstance(self.redis, AsyncRedis):
            raw_list = await self.redis.lrange(key, 0, -1)
        else:
            raw_list = await run_tracked_sync(self.redis.lrange, key, 0, -1)

        if raw_list:
            return [json.loads(m) for m in raw_list]

        LOG.debug(f"[CACHE] Miss for thread {thread_id}. Performing async cold load.")

        try:
            full_hist = await self._native_exec.get_raw_messages(thread_id)
        except Exception as e:
            LOG.warning(
                "[CACHE] Async cold load failed for thread %s (%s). Returning empty history.",
                thread_id,
                e,
            )
            return []

        if full_hist:
            await self.set_history(thread_id, full_hist)

        return full_hist or []

    async def set_history(self, thread_id: str, messages: List[Dict]):
        """Overwrite / initialise the cache for a thread."""
        key = self._cache_key(thread_id)
        serialized = [json.dumps(m) for m in _kept(messages)]

        if isinstance(self.redis, AsyncRedis):
            async with self.redis.pipeline(transaction=True) as pipe:
                await pipe.delete(key)
                if serialized:
                    await pipe.rpush(key, *serialized)
                await pipe.expire(key, REDIS_HISTORY_TTL)
                await pipe.execute()
            # Looked for after the write: a deletion that began meanwhile takes the list back.
            if await self.redis.lrange(_fence_key(thread_id), 0, -1):
                await self.redis.delete(key)
        else:
            await run_tracked_sync(self.redis.delete, key)
            if serialized:
                await run_tracked_sync(self.redis.rpush, key, *serialized)
            await run_tracked_sync(self.redis.expire, key, REDIS_HISTORY_TTL)
            if await run_tracked_sync(self.redis.lrange, _fence_key(thread_id), 0, -1):
                await run_tracked_sync(self.redis.delete, key)

    async def append_message(self, thread_id: str, message: Dict):
        key = self._cache_key(thread_id)
        data = json.dumps(message)

        if isinstance(self.redis, AsyncRedis):
            if await self.redis.rpushx(key, data) > HISTORY_LIMIT:
                await self.redis.ltrim(key, HISTORY_STEP, -1)
            await self.redis.expire(key, REDIS_HISTORY_TTL)
        else:
            if await run_tracked_sync(self.redis.rpushx, key, data) > HISTORY_LIMIT:
                await run_tracked_sync(self.redis.ltrim, key, HISTORY_STEP, -1)
            await run_tracked_sync(self.redis.expire, key, REDIS_HISTORY_TTL)

    async def delete_history(self, thread_id: str):
        key = self._cache_key(thread_id)
        if isinstance(self.redis, AsyncRedis):
            await self.redis.delete(key)
        else:
            await run_tracked_sync(self.redis.delete, key)

    # ------------------------------------------------------------------
    # Synchronous Methods
    # ------------------------------------------------------------------

    def get_history_sync(self, thread_id: str) -> List[Dict]:
        """
        Retrieve lean message history from Redis, falling back to DB on a
        cache miss.

        Returns lean dicts — attachment file_ids preserved, no base64.
        Callers must hydrate images before LLM dispatch.
        """
        if not isinstance(self.redis, SyncRedis):
            return []

        key = self._cache_key(thread_id)
        raw_list = self.redis.lrange(key, 0, -1)

        if raw_list:
            return [json.loads(m) for m in raw_list]

        LOG.debug(
            f"[CACHE-SYNC] Miss for thread {thread_id}. Performing sync cold load."
        )

        try:
            full_hist = self._message_svc.get_raw_messages_internal(thread_id)
            if full_hist:
                self.set_history_sync(thread_id, full_hist)
            return full_hist or []
        except Exception as e:
            LOG.warning(
                "[CACHE-SYNC] Cold load failed for thread %s (%s). Returning empty history.",
                thread_id,
                e,
            )
            return []

    def set_history_sync(self, thread_id: str, messages: List[Dict]):
        if isinstance(self.redis, SyncRedis):
            key = self._cache_key(thread_id)
            serialized = [json.dumps(m) for m in _kept(messages)]
            self.redis.delete(key)
            if serialized:
                self.redis.rpush(key, *serialized)
            self.redis.expire(key, REDIS_HISTORY_TTL)
            # Looked for after the write: a deletion that began meanwhile takes the list back.
            if self.redis.lrange(_fence_key(thread_id), 0, -1):
                self.redis.delete(key)
        else:
            asyncio.run(self.set_history(thread_id, messages))

    def forget_deleted_sync(self, thread_id: str) -> None:
        """Drop the thread's copy because something of the thread is about to be deleted.

        Call it before the deletion is committed, and do not delete when it raises.
        """
        fence = _fence_key(thread_id)
        self.redis.rpush(fence, "deleted")
        self.redis.expire(fence, DELETION_FENCE_SECONDS)
        self.redis.delete(self._cache_key(thread_id))

    def delete_history_sync(self, thread_id: str):
        key = self._cache_key(thread_id)
        if isinstance(self.redis, SyncRedis):
            self.redis.delete(key)
        else:
            asyncio.run(self.delete_history(thread_id))

    def append_message_sync(self, thread_id: str, message: Dict):
        if isinstance(self.redis, SyncRedis):
            key = self._cache_key(thread_id)
            data = json.dumps(message)
            if self.redis.rpushx(key, data) > HISTORY_LIMIT:
                self.redis.ltrim(key, HISTORY_STEP, -1)
            self.redis.expire(key, REDIS_HISTORY_TTL)
        else:
            asyncio.run(self.append_message(thread_id, message))


# ------------------------------------------------------------------
# Standalone factory
# ------------------------------------------------------------------
def get_sync_message_cache() -> MessageCache:
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    client = SyncRedis.from_url(redis_url, decode_responses=True)
    return MessageCache(redis=client)
