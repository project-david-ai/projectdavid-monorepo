import hmac
import logging
import os
import secrets
from collections import OrderedDict
from datetime import datetime, timedelta
from threading import Lock
from typing import Optional

import redis.asyncio as aioredis
from anyio import CapacityLimiter, to_thread
from anyio.lowlevel import RunVar
from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from redis.asyncio import Redis
from sqlalchemy import or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

# --- CACHE IMPORTS ---
from src.api.entities_api.cache.assistant_cache import AssistantCache
from src.api.entities_api.cache.inventory_cache import InventoryCache
from src.api.entities_api.cache.message_cache import MessageCache
from src.api.entities_api.cache.scratchpad_cache import ScratchpadCache
from src.api.entities_api.cache.web_cache import WebSessionCache

# --- DB & MODEL IMPORTS ---
from src.api.entities_api.db.database import SessionLocal, get_db
from src.api.entities_api.models.models import ApiKey, User
from src.api.entities_api.services.api_key_policy import enforce_key_kind
from src.api.entities_api.services.erasure_state import erasure_state
from src.api.entities_api.services.request_activity import track_authenticated_request
from src.api.entities_api.services.sandbox_key import is_service_key

# --- SERVICE IMPORTS ---
from src.api.entities_api.services.scratchpad_service import ScratchpadService
from src.api.entities_api.services.web_reader import UniversalWebReader

logger = logging.getLogger(__name__)

API_KEY_NAME = "X-API-Key"
_api_key_scheme = APIKeyHeader(name=API_KEY_NAME, auto_error=False)

# -----------------------------------------------------------------------------
# Global Redis Connection Pool & Sync Factory
# -----------------------------------------------------------------------------
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# 1. Create Pool Globally
redis_pool = aioredis.ConnectionPool.from_url(
    REDIS_URL,
    decode_responses=True,
)


# 2. Synchronous Factory (Use this in __init__ methods)
def get_redis_sync() -> Redis:
    """
    Creates and returns a Redis client synchronously.
    The client handles async operations, but creation is instant.
    """
    return aioredis.Redis(connection_pool=redis_pool)


# 3. Async Dependency (Use this in FastAPI Routes/Depends)
async def get_redis() -> Redis:
    """
    FastAPI dependency version.
    """
    return get_redis_sync()


# -----------------------------------------------------------------------------
# Auth & User Dependencies
# -----------------------------------------------------------------------------
# How many API keys are checked at the same time. The hash of a key that a process has not seen yet
# takes a quarter of a second of a processor on purpose, so more checks than processors would only
# share the same time; and each check may hold two database connections, hence the ceiling on a
# large host.
KEY_CHECKS_AT_ONCE = min(os.cpu_count() or 1, 8)

_key_checks: RunVar[CapacityLimiter] = RunVar("projectdavid_key_checks")


def _key_check_limiter() -> CapacityLimiter:
    """The limiter of this event loop: the requests that wait at it belong to the loop."""
    try:
        return _key_checks.get()
    except LookupError:
        limiter = CapacityLimiter(KEY_CHECKS_AT_ONCE)
        _key_checks.set(limiter)
        return limiter


async def get_api_key(
    api_key_header: Optional[str] = Security(_api_key_scheme),
    db: Session = Depends(get_db, scope="function"),
    request: Request = None,
) -> ApiKey:
    """The one check of a presented key, never on the event loop (INV-IAM-11).

    The loop serves every request and every stream of the process, so what a check waits for
    (the database) and what it computes (the hash) run in a worker thread. The checks have a
    limit of their own: a burst of them takes no thread from the routes and the Runs, and a
    request that waits for its check holds no database connection yet.
    """
    if not api_key_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API Key in 'X-API-Key' header.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    prefix = api_key_header[:8]

    if len(api_key_header) <= len(prefix):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key format.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    return await to_thread.run_sync(
        _check_api_key,
        api_key_header,
        prefix,
        db,
        request,
        limiter=_key_check_limiter(),
    )


#: What ``get_sandbox_caller`` answers when the caller presented ``SANDBOX_SERVICE_KEY``.
SANDBOX_SERVICE = object()


async def get_sandbox_caller(
    api_key_header: Optional[str] = Security(_api_key_scheme),
    db: Session = Depends(get_db, scope="function"),
    request: Request = None,
):
    """The caller of an internal sandbox route: the sandbox service by its own key, which no
    other route accepts (INV-SBX-17), or the holder of an API key, as on every route.
    """
    if is_service_key(api_key_header):
        return SANDBOX_SERVICE
    return await get_api_key(api_key_header, db, request)


def is_sandbox_or_admin(db: Session, caller) -> bool:
    """Whether the caller of an internal sandbox route may use it."""
    if caller is SANDBOX_SERVICE:
        return True
    user = db.get(User, caller.user_id)
    return user is not None and bool(user.is_admin)


#: How many keys a process remembers; the one that was not presented for longest goes first.
KEYS_REMEMBERED = 10_000
#: The stored hashes that a presented key was found to match, each with a fingerprint of that key.
_matched: "OrderedDict[str, bytes]" = OrderedDict()
_matched_lock = Lock()
#: Made at the start of the process and written nowhere, so that a fingerprint is of no use elsewhere.
_fingerprint_secret = secrets.token_bytes(32)


def _is_key_of(key: ApiKey, presented: str) -> bool:
    """Whether ``presented`` is the key of this row.

    The hash of a key takes a fifth of a second of a processor on purpose: it protects the keys
    in a table that somebody stole. At every request it would be most of what Core does, so a
    process computes it once for a key and then compares a fingerprint of what is presented with
    the one that matched (INV-IAM-12). It keeps no key. The row itself is read for every request,
    and the fingerprint counts for the hash that stands there, so a key that was revoked, replaced
    or has expired is refused at once.
    """
    fingerprint = hmac.digest(_fingerprint_secret, presented.encode(), "sha256")
    with _matched_lock:
        matched = _matched.get(key.hashed_key)
        if matched is not None and hmac.compare_digest(matched, fingerprint):
            _matched.move_to_end(key.hashed_key)
            return True
    if not key.verify_key(presented):
        return False
    with _matched_lock:
        _matched[key.hashed_key] = fingerprint
        _matched.move_to_end(key.hashed_key)
        while len(_matched) > KEYS_REMEMBERED:
            _matched.popitem(last=False)
    return True


#: How long a recorded use of a key stands before the next one is written.
LAST_USE_INTERVAL = timedelta(minutes=5)


def _record_use(db: Session, key: ApiKey) -> None:
    """Write when an admitted key was last used, at most once in ``LAST_USE_INTERVAL``.

    In a transaction of its own, so that no request holds the row while it runs, and only over
    a stored time older than the interval, so that requests that arrive together write once. A
    write that fails refuses nothing: the request was admitted. The training application keeps
    a copy (``src/api/training/dependencies.py``).
    """
    now = datetime.utcnow()
    due = now - LAST_USE_INTERVAL
    if key.last_used_at is not None and key.last_used_at > due:
        return
    try:
        with Session(bind=db.get_bind()) as own:
            own.execute(
                update(ApiKey)
                .where(
                    ApiKey.id == key.id,
                    or_(ApiKey.last_used_at.is_(None), ApiKey.last_used_at <= due),
                )
                .values(last_used_at=now)
            )
            own.commit()
    except SQLAlchemyError as exc:
        logger.warning(
            "The use of key %s was not recorded (%s).", key.prefix, type(exc).__name__
        )
        return
    set_committed_value(key, "last_used_at", now)


def _check_api_key(
    api_key_header: str, prefix: str, db: Session, request: Optional[Request]
) -> ApiKey:
    """The part of ``get_api_key`` that waits and computes. Call it in a worker thread only."""
    key = (
        db.query(ApiKey)
        .filter(
            ApiKey.prefix == prefix,
            ApiKey.is_active.is_(True),
        )
        .first()
    )

    if not key or not _is_key_of(key, api_key_header):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API Key.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    if key.expires_at and key.expires_at < datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key has expired.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    # Register before reading the receipt, so a request already admitted
    # when quarantine commits remains counted until its ASGI lifetime ends.
    # Use a fresh transaction: the credential query above may have opened
    # a repeatable-read snapshot before quarantine committed.
    if track_authenticated_request(key.user_id):
        with SessionLocal() as admission_db:
            receipt_state = erasure_state(admission_db, key.user_id)
    else:
        # Preserve the contract for direct, non-HTTP authentication callers.
        receipt_state = erasure_state(db, key.user_id)

    if receipt_state is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API Key.",
            headers={"WWW-Authenticate": "APIKey"},
        )

    # A read-only key may only read (INV-AUT-11). The kind is the stored prefix of the key, and
    # a handler that authenticates for itself passes no request, so it has no method and a
    # read-only key is refused there.
    enforce_key_kind(key.prefix, getattr(request, "method", None))

    _record_use(db, key)
    return key


async def get_protected_service_key(
    auth_key: ApiKey = Depends(get_api_key),
) -> ApiKey:
    """
    Require an authenticated, protected API key.
    The credential's user_id identifies the authorized Core user.
    Protected-key status does not grant cross-user privileges.
    """
    if not auth_key.is_protected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Protected service credentials required.",
        )

    return auth_key


async def get_current_user(
    api_key_data: ApiKey = Depends(get_api_key),
) -> User:
    if not api_key_data.user:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not resolve user for the provided API key.",
        )

    return api_key_data.user


# -----------------------------------------------------------------------------
# Cache Dependencies
# -----------------------------------------------------------------------------
async def get_assistant_cache(
    redis: Redis = Depends(get_redis),
) -> AssistantCache:
    return AssistantCache(
        redis=redis,
        pd_base_url=os.getenv("ASSISTANTS_BASE_URL"),
        pd_api_key=os.getenv("ADMIN_API_KEY"),
    )


async def get_message_cache(
    redis: Redis = Depends(get_redis),
) -> MessageCache:
    return MessageCache(redis=redis)


async def get_web_cache(
    redis: Redis = Depends(get_redis),
) -> WebSessionCache:
    """
    Provides the WebSessionCache for managing browsing contexts.
    """
    return WebSessionCache(redis=redis)


async def get_inventory_cache(
    redis: Redis = Depends(get_redis),
) -> InventoryCache:
    """
    Provides the InventoryCache for storing/retrieving network device maps.
    """
    return InventoryCache(redis=redis)


async def get_scratchpad_cache(
    redis: Redis = Depends(get_redis),
) -> ScratchpadCache:
    """
    Provides the ScratchpadCache for the Deep Research Agent's
    persistent working memory.
    """
    return ScratchpadCache(redis=redis)


# -----------------------------------------------------------------------------
# Service Dependencies
# -----------------------------------------------------------------------------
async def get_web_reader(
    cache: WebSessionCache = Depends(get_web_cache),
    auth_key: ApiKey = Depends(get_api_key),
) -> UniversalWebReader:
    """
    Injects the UniversalWebReader service.
    Automatically handles the Redis connection via WebSessionCache.

    The reader sees the cache of the key's owner only: a page that one tenant
    loaded is not a page another tenant can scroll or search (INV-AUT-16).
    """
    return UniversalWebReader(cache_service=cache.for_tenant(auth_key.user_id))


async def get_scratchpad_service(
    cache: ScratchpadCache = Depends(get_scratchpad_cache),
) -> ScratchpadService:
    return ScratchpadService(cache=cache)
