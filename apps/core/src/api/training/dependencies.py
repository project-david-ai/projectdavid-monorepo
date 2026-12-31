import logging
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from projectdavid_orm.projectdavid_orm.models import ApiKey, User
from sqlalchemy import or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.api.training.db.database import get_db
from src.api.training.services.key_policy import enforce_key_kind, owner_is_being_erased

# src/api/training/dependencies.py


logger = logging.getLogger(__name__)

API_KEY_NAME = "X-API-Key"
_api_key_header_scheme = APIKeyHeader(name=API_KEY_NAME, auto_error=False)
_bearer_scheme = HTTPBearer(auto_error=False)


#: How long a recorded use of a key stands before the next one is written.
LAST_USE_INTERVAL = timedelta(minutes=5)


def _record_use(db: Session, key: ApiKey) -> None:
    """Write when an admitted key was last used, at most once in ``LAST_USE_INTERVAL``.

    A copy of the main API's (``src/api/entities_api/dependencies.py``): the training image
    ships without that package. A write that fails refuses nothing.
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


def get_current_user_id(
    api_key_header: Optional[str] = Security(_api_key_header_scheme),
    bearer_token: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
    db: Session = Depends(get_db, scope="function"),
    request: Request = None,
) -> str:
    """
    Direct Auth: Validates API Key against the shared MySQL database.
    Prevents Bcrypt crashes by validating token length before verification.

    The fences of the main API apply here too (INV-AUT-21): a key whose owner has an erasure
    receipt is refused like an invalid key, and a read-only key may only read.
    """

    # 1. Resolve API Key from headers
    api_key = None
    if api_key_header:
        api_key = api_key_header.strip()
    elif bearer_token:
        api_key = bearer_token.credentials.strip()

    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API Key.",
            headers={"WWW-Authenticate": "Bearer, APIKey"},
        )

    # 2. Bcrypt Safety Check
    # The 'bcrypt' algorithm used by the ORM has a hard limit of 72 bytes.
    # If the provided string is longer, it is mathematically impossible to be a valid key.
    if len(api_key.encode("utf-8")) > 72:
        logger.warning("Auth attempt with over-sized token (>72 bytes). Rejecting.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key format (too long).",
        )

    # 3. Extract prefix and validate basic format
    prefix = api_key[:8]
    if len(api_key) <= 8:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API Key format.",
        )

    # 4. Query the shared database directly
    key_record = (
        db.query(ApiKey)
        .filter(
            ApiKey.prefix == prefix,
            ApiKey.is_active.is_(True),
        )
        .first()
    )

    # 5. Verify the key hash
    if not key_record or not hasattr(key_record, "verify_key"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API Key.",
        )

    try:
        # This call reaches out to the passlib/bcrypt logic
        if not key_record.verify_key(api_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API Key.",
            )
    except ValueError as e:
        # Catch-all for any other bcrypt-level string errors
        logger.error("Bcrypt verification failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Error validating API Key format.",
        )

    # 6. Check Expiration
    if key_record.expires_at and key_record.expires_at < datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key has expired.",
        )

    # 7. The same fences as the main API (constitution II, INV-AUT-11)
    if owner_is_being_erased(db, key_record.user_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive API Key.",
        )
    enforce_key_kind(key_record.prefix, getattr(request, "method", None))

    _record_use(db, key_record)
    logger.info("Training API — Direct Auth Successful: %s", key_record.user_id)

    return key_record.user_id


def _is_admin(user_id: str, db: Session) -> bool:
    """Return True if the user exists and has is_admin=True.

    A copy of the main API's (``src/api/entities_api/utilities/check_admin_status.py``): the
    training image ships without that package.
    """
    user = db.query(User).filter(User.id == user_id).first()
    return bool(user and user.is_admin)
