import asyncio
import json
import os
from typing import Any, Dict, List, Union

from projectdavid import Entity
from redis import Redis as SyncRedis

try:
    from redis.asyncio import Redis as AsyncRedis
except ImportError:
    # Use a dummy class instead of None so isinstance() and type hints don't break
    class AsyncRedis:
        pass


REDIS_ASSISTANT_TTL = int(os.getenv("REDIS_ASSISTANT_TTL_SECONDS", "300"))


class AssistantCache:

    def __init__(
        self, redis: Union[SyncRedis, "AsyncRedis"], pd_base_url: str, pd_api_key: str
    ):
        self.redis = redis
        self.pd_base_url = pd_base_url
        self.pd_api_key = pd_api_key

    def _cache_key(self, assistant_id: str) -> str:
        return f"assistant:{assistant_id}:config"

    async def get(self, assistant_id: str):
        key = self._cache_key(assistant_id)
        if isinstance(self.redis, AsyncRedis):
            raw = await self.redis.get(key)
        else:
            raw = await asyncio.to_thread(self.redis.get, key)
        return json.loads(raw) if raw else None

    async def set(self, assistant_id: str, payload: dict):
        key = self._cache_key(assistant_id)
        data = json.dumps(payload)
        if isinstance(self.redis, AsyncRedis):
            await self.redis.set(key, data, ex=REDIS_ASSISTANT_TTL)
        else:
            await asyncio.to_thread(self.redis.set, key, data, ex=REDIS_ASSISTANT_TTL)

    async def retrieve(self, assistant_id: str):
        """
        Fetches assistant details.
        Tools are now extracted directly from the assistant object (tool_configs),
        removing the need for a separate tools API lookup.
        """
        cached = await self.get(assistant_id)
        if cached:
            return cached

        client = Entity(base_url=self.pd_base_url, api_key=self.pd_api_key)

        # 1. Fetch Assistant
        assistant = await asyncio.to_thread(
            client.assistants.retrieve_assistant, assistant_id=assistant_id
        )

        # 2. Extract Tools directly from the Assistant object
        # (This maps to the JSON 'tool_configs' column in the DB)
        raw_tools = getattr(assistant, "tools", []) or []

        # 3. Normalize Pydantic models to dicts for JSON serialization
        clean_tools = []
        for t in raw_tools:
            if isinstance(t, dict):
                clean_tools.append(t)
            elif hasattr(t, "model_dump"):  # Pydantic v2
                clean_tools.append(t.model_dump())
            elif hasattr(t, "dict"):  # Pydantic v1
                clean_tools.append(t.dict())
            else:
                # Fallback for unexpected types
                clean_tools.append(dict(t))

        payload = {
            "instructions": assistant.instructions,
            "tools": clean_tools,
            # Optional: You might want to cache the model name here too if needed downstream
            # "model": assistant.model
        }

        await self.set(assistant_id, payload)
        return payload

    async def delete(self, assistant_id: str):
        """
        Invalidates the cache for a specific assistant.
        """
        key = self._cache_key(assistant_id)
        if isinstance(self.redis, AsyncRedis):
            await self.redis.delete(key)
        else:
            await asyncio.to_thread(self.redis.delete, key)

    def invalidate_sync(self, assistant_id: str):
        """
        Synchronous wrapper for cache invalidation, used by Sync CRUD services.
        """
        key = self._cache_key(assistant_id)
        # Check if we are holding a SyncRedis client or AsyncRedis
        if hasattr(self.redis, "delete") and not asyncio.iscoroutinefunction(
            self.redis.delete
        ):
            self.redis.delete(key)
        else:
            # If we somehow have an Async client in a sync context, run it
            try:
                asyncio.run(self.delete(assistant_id))
            except RuntimeError:
                # Fallback if an event loop is already running
                pass

    def retrieve_sync(self, assistant_id: str):
        """
        Synchronous wrapper for your BaseInference class.
        """
        return asyncio.run(self.retrieve(assistant_id))
