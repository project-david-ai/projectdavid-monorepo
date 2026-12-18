"""Per-owner completions in flight for the OpenAI-compatible route (spec 016, INV-INF-12).

One sorted set per owner in Redis holds a member for each completion in flight, scored by the time
it was taken. A slot is taken before the attempt is claimed and released when the completion
ends; a slot left behind by a process that died expires on its own after the slot lifetime. The
set is trimmed, grown, counted and given its expiry in one transaction, so two requests that race
can both be refused but never both admitted past the limit. Nothing but the owner's id and a
random token is stored.
"""

from __future__ import annotations

import logging
import secrets
import time
from typing import Optional

from redis.exceptions import RedisError

LOG = logging.getLogger("projectdavid.openai_compat")

_KEY = "openai_compat:in_flight:{owner}"


class InFlightLimitUnavailable(RuntimeError):
    """The counter cannot be read; the request is refused, never admitted unchecked."""


class InFlightLimiter:
    def __init__(self, redis, *, limit: int, slot_seconds: int):
        if limit < 1 or slot_seconds < 1:
            raise ValueError(
                "The in-flight limit and the slot lifetime must be positive"
            )
        self._redis = redis
        self.limit = limit
        self.slot_seconds = slot_seconds

    @staticmethod
    def _key(owner_user_id: str) -> str:
        return _KEY.format(owner=owner_user_id)

    async def acquire(self, owner_user_id: str) -> Optional[str]:
        """Take a slot of the owner and return its token, or None when none is free."""
        key = self._key(owner_user_id)
        token = secrets.token_hex(16)
        now = time.time()
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.zremrangebyscore(key, "-inf", now - self.slot_seconds)
                pipe.zadd(key, {token: now})
                pipe.zcard(key)
                pipe.expire(key, self.slot_seconds)
                _, _, in_flight, _ = await pipe.execute()
            if in_flight > self.limit:
                await self._redis.zrem(key, token)
                return None
        except RedisError:
            raise InFlightLimitUnavailable("In-flight limit unavailable") from None
        return token

    async def release(self, owner_user_id: str, token: str) -> None:
        """Give the slot back; a failure only leaves it to expire."""
        try:
            await self._redis.zrem(self._key(owner_user_id), token)
        except RedisError:
            LOG.warning("OPENAI_COMPAT in-flight slot release failed; it will expire")
