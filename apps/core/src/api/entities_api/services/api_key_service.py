import logging
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from fastapi import HTTPException, status
from projectdavid_common import ValidationInterface
from sqlalchemy import update
from sqlalchemy.orm import Session

from src.api.entities_api.models.models import ApiKey, User
from src.api.entities_api.services.erasure_state import lock_user, require_mutable_user

logger = logging.getLogger(__name__)
validator = ValidationInterface()

#: The longest lifetime a key may be given. The schema of the shared package bounds it too; Core
#: holds the bound whatever release of that package is installed.
MAX_KEY_LIFETIME_DAYS = 36500


class ApiKeyService:
    """Service class for managing ordinary, user-visible API keys."""

    def __init__(self, db: Session):
        self.db = db

    def _generate_unique_key_and_prefix(
        self, desired_prefix: str = "ea_"
    ) -> Tuple[str, str]:
        """
        Generate an API key and a prefix not already present in the database.
        """
        attempts = 0
        max_attempts = 10

        while attempts < max_attempts:
            plain_key = ApiKey.generate_key(prefix=desired_prefix)
            prefix = plain_key[:8]

            existing_prefix = (
                self.db.query(ApiKey).filter(ApiKey.prefix == prefix).first()
            )

            if not existing_prefix:
                return (plain_key, prefix)

            attempts += 1
            logger.warning(
                f"API key prefix collision detected for {prefix}. Retrying..."
            )

        raise RuntimeError(
            "Failed to generate a unique API key prefix after multiple attempts."
        )

    def create_key(
        self,
        user_id: str,
        key_name: Optional[str] = None,
        expires_in_days: Optional[int] = None,
        key_prefix: str = "ea_",
    ) -> Tuple[str, ApiKey]:
        """
        Create an ordinary API key for a non-quarantined user.

        User-facing key creation never creates protected service credentials.

        The user-row lock serializes credential issuance against account
        erasure and remains held until commit or rollback.
        """
        if expires_in_days is not None and not (
            1 <= expires_in_days <= MAX_KEY_LIFETIME_DAYS
        ):
            raise HTTPException(
                status_code=422,
                detail=f"expires_in_days must be from 1 to {MAX_KEY_LIFETIME_DAYS}.",
            )
        try:
            user = require_mutable_user(self.db, user_id)

            plain_key_str, unique_prefix = self._generate_unique_key_and_prefix(
                desired_prefix=key_prefix
            )

            hashed_key = ApiKey.hash_key(plain_key_str)

            expires_at = None
            if expires_in_days is not None:
                expires_at = datetime.utcnow() + timedelta(days=expires_in_days)

            db_api_key = ApiKey(
                key_name=key_name,
                hashed_key=hashed_key,
                prefix=unique_prefix,
                user_id=user.id,
                expires_at=expires_at,
                is_active=True,
                is_protected=False,
            )

            self.db.add(db_api_key)
            self.db.commit()
            self.db.refresh(db_api_key)

            logger.info(
                f"API Key created successfully (Prefix: {db_api_key.prefix}) "
                f"for User ID: {user_id}"
            )

            return plain_key_str, db_api_key

        except HTTPException:
            self.db.rollback()
            raise

        except Exception as e:
            self.db.rollback()
            logger.error(
                "An error occurred while creating an API key.",
                exc_info=False,
            )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="An error occurred while creating the API key.",
            ) from e

    def list_keys_for_user(
        self,
        user_id: str,
        include_inactive: bool = False,
    ) -> List[ApiKey]:
        """
        List ordinary API keys belonging to a user.

        Protected service keys are never included, regardless of
        whether inactive keys were requested.
        """
        user = self.db.query(User).filter(User.id == user_id).first()

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID '{user_id}' not found.",
            )

        query = self.db.query(ApiKey).filter(
            ApiKey.user_id == user_id,
            ApiKey.is_protected.is_(False),
        )

        if not include_inactive:
            query = query.filter(ApiKey.is_active.is_(True))

        keys = query.order_by(ApiKey.created_at.desc()).all()

        # Defensive guard: never expose a protected object even if
        # an unexpected query implementation returns one.
        return [key for key in keys if not key.is_protected]

    def protect_existing_key(
        self,
        user_id: str,
        key_prefix: str,
    ) -> None:
        """
        Idempotently protect an existing active Core API key.

        Called only through a trusted administrator endpoint.
        Does not create, rotate, disclose, or revoke credentials.

        Credential protection is prohibited during account erasure.
        """
        try:
            require_mutable_user(self.db, user_id)

            result = self.db.execute(
                update(ApiKey)
                .where(
                    ApiKey.user_id == user_id,
                    ApiKey.prefix == key_prefix,
                    ApiKey.is_active.is_(True),
                )
                .values(is_protected=True)
            )

            if result.rowcount != 1:
                raise HTTPException(
                    status_code=404,
                    detail="Key not found.",
                )

            self.db.commit()

        except HTTPException:
            self.db.rollback()
            raise

        except Exception as exc:
            self.db.rollback()
            logger.error("Failed to protect service credential.")

            raise HTTPException(
                status_code=500,
                detail="Unable to protect service credential.",
            ) from exc

    def revoke_key(
        self, user_id: str, key_prefix: str, *, protected: bool = False
    ) -> bool:
        """
        Revoke an ordinary API key, or with ``protected`` the protected one of a Portal.

        Protected keys behave as nonexistent through self-service, which never asks for one:
        an administrator's route does, when the Portal that holds the key replaces it.
        The guard applies to both active and already-inactive keys.

        The user's row comes first, as when a key is issued and in an erasure. `is_active` is
        part of the index that serves the key's reference to its user, so MySQL locks the
        user's row for the change in any case, and there it would come last.

        A revoked key has also expired, which tells it from one that is off only while the
        access of its account is closed: opening the account leaves it off (`account_access.py`).
        """
        user = lock_user(self.db, user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID '{user_id}' not found.",
            )

        api_key = (
            self.db.query(ApiKey)
            .filter(
                ApiKey.user_id == user_id,
                ApiKey.prefix == key_prefix,
                ApiKey.is_protected.is_(protected),
            )
            .first()
        )

        if not api_key or api_key.is_protected != protected:
            logger.warning(
                f"Attempted to revoke unavailable key prefix "
                f"{key_prefix} for user {user_id}"
            )
            return False

        # Whole seconds: MySQL would round a fraction up, into the future.
        now = datetime.utcnow().replace(microsecond=0)
        expired = api_key.expires_at is not None and api_key.expires_at <= now
        if not api_key.is_active and expired:
            logger.info(
                f"API Key with prefix {key_prefix} for user "
                f"{user_id} is already revoked."
            )
            return True

        try:
            api_key.is_active = False
            if not expired:
                api_key.expires_at = now
            self.db.commit()

            logger.info(
                f"API Key with prefix {key_prefix} for user "
                f"{user_id} revoked successfully."
            )
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(
                f"Error revoking API key {key_prefix} " f"for user {user_id}: {e}",
                exc_info=True,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="An error occurred while revoking the API key.",
            ) from e

    def get_key_details_by_prefix(
        self,
        user_id: str,
        key_prefix: str,
    ) -> Optional[ApiKey]:
        """
        Retrieve details for an ordinary API key.

        Protected keys are never exposed by this method.
        """
        user = self.db.query(User).filter(User.id == user_id).first()

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID '{user_id}' not found.",
            )

        api_key = (
            self.db.query(ApiKey)
            .filter(
                ApiKey.user_id == user_id,
                ApiKey.prefix == key_prefix,
                ApiKey.is_protected.is_(False),
            )
            .first()
        )

        if not api_key or api_key.is_protected:
            return None

        return api_key
