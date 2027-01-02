import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from projectdavid_common import ValidationInterface
from projectdavid_common.schemas.api_key_schemas import (
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ApiKeyDetails,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import Assistant
from src.api.entities_api.models.models import User as UserModel
from src.api.entities_api.services import account_access, capacity
from src.api.entities_api.services.admin_provisioning_service import (
    AdminProvisioningService,
)
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.assistants_service import (
    playground_assistant_id,
    playground_assistant_ids,
)
from src.api.entities_api.services.erasure_state import erasure_state

admin_router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    responses={
        403: {"description": "Admin privileges required"},
        401: {"description": "Authentication required / Invalid API Key"},
    },
)
logger = logging.getLogger(__name__)
validation = ValidationInterface()


class AdminProvisionUserRequest(BaseModel):
    email: str = Field(min_length=5, max_length=320)
    full_name: str = Field(min_length=1, max_length=255)
    external_reference: str = Field(min_length=3, max_length=255)
    key_name: str = Field(default="project-black-bird", min_length=1, max_length=100)


class AdminProvisionUserResponse(BaseModel):
    user: validation.UserRead
    key: ApiKeyCreateResponse
    user_created: bool
    keys_revoked: int


@admin_router.post(
    "/users/provision",
    response_model=AdminProvisionUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Admin: Ensure User and API Key",
)
def admin_provision_user(
    request_data: AdminProvisionUserRequest,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Ensure one verified Project David user and one active Black Bird key."""
    requesting_user = (
        db.query(UserModel).filter(UserModel.id == auth_key.user_id).first()
    )
    if not requesting_user or not requesting_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required for this operation.",
        )

    result = AdminProvisioningService(db).ensure_user_api_key(
        email=str(request_data.email),
        full_name=request_data.full_name,
        external_reference=request_data.external_reference,
        key_name=request_data.key_name,
    )
    logger.info(
        "Admin %s ensured Project David access for user %s (prefix=%s, revoked=%d)",
        requesting_user.id,
        result.user.id,
        result.api_key.prefix,
        result.keys_revoked,
    )
    return AdminProvisionUserResponse(
        user=validation.UserRead.model_validate(result.user),
        key=ApiKeyCreateResponse(
            plain_key=result.plain_key,
            details=ApiKeyDetails.model_validate(result.api_key),
        ),
        user_created=result.user_created,
        keys_revoked=result.keys_revoked,
    )


@admin_router.post(
    "/users/{target_user_id}/keys",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Admin: Create API Key for User",
    description="Allows an authenticated administrator to create a new API key for any specified user.",
)
def admin_create_api_key_for_user(
    target_user_id: str,
    request_data: ApiKeyCreateRequest,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """
    Admin Only: Creates an API key for the user specified in the path (`target_user_id`).

    - **Authentication**: Requires a valid Admin API key in the `X-API-Key` header.
    - **Authorization**: The user associated with the authentication key must have `is_admin=True`.
    - **Input**: Target user ID in path, optional key details in body.
    - **Output**: The generated plain API key and its details. **Store the key immediately.**
    """
    logger.info(
        f"Admin request received from user {auth_key.user_id} (Key Prefix: {auth_key.prefix}) to create key for user {target_user_id}."
    )
    requesting_user = (
        db.query(UserModel).filter(UserModel.id == auth_key.user_id).first()
    )
    if not requesting_user or not requesting_user.is_admin:
        logger.warning(
            f"Authorization Failed: User {auth_key.user_id} attempted admin operation without admin rights."
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required for this operation.",
        )
    logger.info(
        f"Admin user {requesting_user.id} authorized. Proceeding to create key for user {target_user_id}."
    )
    service = ApiKeyService(db=db)
    try:
        plain_key, created_key_record = service.create_key(
            user_id=target_user_id,
            key_name=request_data.key_name,
            expires_in_days=request_data.expires_in_days,
        )
        key_details = ApiKeyDetails.model_validate(created_key_record)
        logger.info(
            f"API Key (Prefix: {key_details.prefix}) created successfully for user {target_user_id} by admin {requesting_user.id}."
        )
        return ApiKeyCreateResponse(plain_key=plain_key, details=key_details)
    except HTTPException as e:
        logger.error(
            f"HTTP error during admin key creation for user {target_user_id}: {e.detail} (Status: {e.status_code})"
        )
        raise e
    except Exception as e:
        logger.error(
            f"Unexpected error during admin key creation for user {target_user_id}: {str(e)}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Admin failed to create API key for user {target_user_id}: An internal error occurred.",
        )


@admin_router.put(
    "/users/{target_user_id}/keys/{key_prefix}/protection",
    status_code=status.HTTP_204_NO_CONTENT,
)
def protect_service_key(
    target_user_id: str,
    key_prefix: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """
    Protect an existing active service credential.

    Administrator-only.
    Repeatable without changing the credential identity.
    """
    requesting_user = (
        db.query(UserModel).filter(UserModel.id == auth_key.user_id).first()
    )

    if not requesting_user or not requesting_user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Admin privileges required.",
        )

    ApiKeyService(db).protect_existing_key(
        user_id=target_user_id,
        key_prefix=key_prefix,
    )

    return Response(status_code=204)


class ProtectedResourcesResponse(BaseModel):
    user_id: str
    key_prefix: str
    key_state: str
    other_protected_keys: int
    assistant_id: str
    assistant_state: str
    other_protected_assistants: int


@admin_router.get(
    "/users/{target_user_id}/protected-resources",
    response_model=ProtectedResourcesResponse,
)
def inspect_protected_resources(
    target_user_id: str,
    key_prefix: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Inspect designated Portal resources without returning credential material."""
    requester = db.get(UserModel, auth_key.user_id)
    if requester is None or not requester.is_admin:
        raise HTTPException(403, "Admin privileges required.")

    if erasure_state(db, target_user_id) is not None:
        raise HTTPException(409, "Account deletion is pending or complete.")
    target = db.get(UserModel, target_user_id)
    if target is None:
        raise HTTPException(404, "User not found.")
    if target.is_admin:
        raise HTTPException(409, "Expected a non-administrator Portal user.")

    key = db.execute(
        select(ApiKeyModel.is_active, ApiKeyModel.is_protected).where(
            ApiKeyModel.user_id == target_user_id,
            ApiKeyModel.prefix == key_prefix,
        )
    ).one_or_none()
    if key is None:
        key_state = "missing"
    elif key.is_active is not True:
        key_state = "inactive"
    elif key.is_protected is True:
        key_state = "protected"
    elif key.is_protected is False:
        key_state = "unprotected"
    else:
        key_state = "conflict"

    other_keys = db.scalar(
        select(func.count())
        .select_from(ApiKeyModel)
        .where(
            ApiKeyModel.user_id == target_user_id,
            ApiKeyModel.is_protected.is_(True),
            # One that was ended stays hidden and opens nothing: a replaced key is no second one.
            ApiKeyModel.is_active.is_(True),
            ApiKeyModel.prefix != key_prefix,
        )
    )

    assistant_id = playground_assistant_id(target_user_id)
    assistant = db.execute(
        select(Assistant.owner_id, Assistant.is_protected, Assistant.deleted_at).where(
            Assistant.id == assistant_id
        )
    ).one_or_none()
    if assistant is None:
        assistant_state = "missing"
    elif (
        assistant.owner_id == target_user_id
        and assistant.is_protected is True
        and assistant.deleted_at is None
    ):
        assistant_state = "protected"
    else:
        assistant_state = "conflict"

    other_assistants = db.scalar(
        select(func.count())
        .select_from(Assistant)
        .where(
            Assistant.owner_id == target_user_id,
            Assistant.is_protected.is_(True),
            Assistant.id.not_in(playground_assistant_ids(target_user_id)),
        )
    )

    return ProtectedResourcesResponse(
        user_id=target_user_id,
        key_prefix=key_prefix,
        key_state=key_state,
        other_protected_keys=other_keys,
        assistant_id=assistant_id,
        assistant_state=assistant_state,
        other_protected_assistants=other_assistants,
    )


def _administrator(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
) -> str:
    requester = db.get(UserModel, auth_key.user_id)
    if requester is None or not requester.is_admin:
        raise HTTPException(403, "Admin privileges required.")
    return requester.id


class ServiceKeys(BaseModel):
    user_id: str
    keys: list[str]


@admin_router.get("/users/{target_user_id}/keys/protection", response_model=ServiceKeys)
def list_service_keys(
    target_user_id: str,
    db: Session = Depends(get_db, scope="function"),
    _admin: str = Depends(_administrator),
):
    """Which protected credentials of an account work, by their prefixes.

    A Portal that was restored from a backup knows nothing of one that it made after it, and can
    end only what it can name.
    """
    keys = db.scalars(
        select(ApiKeyModel.prefix)
        .where(
            ApiKeyModel.user_id == target_user_id,
            ApiKeyModel.is_protected.is_(True),
            ApiKeyModel.is_active.is_(True),
            or_(
                ApiKeyModel.expires_at.is_(None),
                ApiKeyModel.expires_at > datetime.utcnow(),
            ),
        )
        .order_by(ApiKeyModel.id)
    )
    return ServiceKeys(user_id=target_user_id, keys=list(keys))


@admin_router.delete(
    "/users/{target_user_id}/keys/{key_prefix}/protection",
    status_code=status.HTTP_204_NO_CONTENT,
)
def end_service_key(
    target_user_id: str,
    key_prefix: str,
    db: Session = Depends(get_db, scope="function"),
    admin: str = Depends(_administrator),
):
    """End a protected service credential for good, as the Portal that holds it replaces it.

    Repeatable. It never becomes an ordinary key: its owner sees nothing of it, and it opens
    nothing any more.
    """
    if not ApiKeyService(db).revoke_key(target_user_id, key_prefix, protected=True):
        raise HTTPException(404, "Key not found.")
    logger.info("Admin %s ended the service key of user %s", admin, target_user_id)
    return Response(status_code=204)


class AccountAccess(BaseModel):
    user_id: str
    account: Literal["present", "administrator", "deleting", "deleted", "unknown"]
    keys: list[str]
    last_used_at: datetime | None


class AccessClosed(BaseModel):
    user_id: str
    keys: list[str]
    runs_cancelled: int


class AccessKeys(BaseModel):
    keys: list[str] = Field(max_length=1000)


class AccessOpened(AccessKeys):
    user_id: str


@admin_router.get("/users/{target_user_id}/access", response_model=AccountAccess)
def look_at_access(target_user_id: str, _admin: str = Depends(_administrator)):
    """Whether the account exists, which keys of its owner work and when one was last used."""
    return account_access.look(target_user_id)


@admin_router.post("/users/{target_user_id}/access/close", response_model=AccessClosed)
def close_access(target_user_id: str, admin: str = Depends(_administrator)):
    """Suspend an account: the keys of its owner stop working and its unfinished Runs are
    cancelled. Nothing is deleted. Keep the answered prefixes: opening the account takes them.
    A signed download link that was made before works until it ends, 24 hours at most.
    """
    closed = account_access.suspend(target_user_id)
    logger.info(
        "Admin %s closed the access of user %s (%d keys, %d Runs)",
        admin,
        target_user_id,
        len(closed["keys"]),
        closed["runs_cancelled"],
    )
    return closed


@admin_router.post("/users/{target_user_id}/access/open", response_model=AccessOpened)
def open_access(
    target_user_id: str, body: AccessKeys, admin: str = Depends(_administrator)
):
    """End a suspension: the keys that closing had turned off work again, and no other. One that
    was revoked or that expired meanwhile stays off."""
    opened = account_access.reopen(target_user_id, body.keys)
    logger.info(
        "Admin %s opened the access of user %s (%d keys)",
        admin,
        target_user_id,
        len(opened["keys"]),
    )
    return opened


@admin_router.get("/capacity", response_model=capacity.PlatformCapacity)
def read_capacity(
    db: Session = Depends(get_db, scope="function"),
    _admin: str = Depends(_administrator),
):
    """How much room the platform has and what is asked of it, in numbers alone.

    For the operator's own monitoring. ``machine`` is null where the API cannot read it, and
    ``sandbox`` where the sandbox does not answer: both are worth an alarm.
    """
    return capacity.read(db)
