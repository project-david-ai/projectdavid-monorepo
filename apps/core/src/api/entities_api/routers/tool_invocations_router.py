"""Admin-only read endpoint for authoritative tool-invocation evidence (Option A)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.models.models import User as UserModel
from src.api.entities_api.services.tool_invocation_service import ToolInvocationService

_ATTEMPT_ID_RE = re.compile(r"^[0-9a-f]{32}$")

router = APIRouter(
    prefix="/tool-invocations",
    tags=["Tool Invocations"],
    responses={
        401: {"description": "Authentication required"},
        403: {"description": "Admin privileges required"},
        404: {"description": "Tool invocation not found"},
    },
)


def _require_admin(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
) -> str:
    user = db.query(UserModel).filter(UserModel.id == auth_key.user_id).first()
    if not user or not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required for this operation.",
        )
    return user.id


@router.get("/{attempt_id}")
def get_tool_invocation(
    attempt_id: str,
    db: Session = Depends(get_db, scope="function"),
    _admin_id: str = Depends(_require_admin),
):
    """Return one authoritative tool-invocation record for Portal verification."""
    if _ATTEMPT_ID_RE.fullmatch(attempt_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid tool invocation attempt_id.",
        )
    record = ToolInvocationService.get_by_attempt_id(db, attempt_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tool invocation not found.",
        )
    return record
