"""What coding sessions offer the caller (spec 016 tasks T085; contracts/capabilities.md).

One read-only route, for a client that builds forms: which of network, credentials, git and
explorers the operator has switched on for the owner of the key, and the limits that a session
and a workspace have. It answers about the caller alone, from the operator's settings as they
are now, and holds no secret (INV-COD-32).
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import coding_capabilities

router = APIRouter(prefix="/coding/capabilities", tags=["Coding capabilities"])


class CredentialsCapability(BaseModel):
    enabled: bool
    max: int
    used: int
    per_agent: int


class NetworkCapability(BaseModel):
    enabled: bool
    max_hosts: int
    credentials: CredentialsCapability


class GitCapability(BaseModel):
    enabled: bool
    host: Optional[str] = None
    install_url: Optional[str] = None


class ExplorersCapability(BaseModel):
    enabled: bool
    max: int
    seconds: int


class CodingLimits(BaseModel):
    sessions_per_owner: int
    sessions_total: int
    workspaces_per_owner: int
    workspace_bytes: int
    retention_seconds: int
    lifetime_seconds: int
    approval_seconds: int


class CodingCapabilities(BaseModel):
    available: bool
    modes: list[str]
    environments: list[str]
    network: NetworkCapability
    git: GitCapability
    explorers: ExplorersCapability
    limits: CodingLimits


@router.get("", response_model=CodingCapabilities)
def read_capabilities(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The caller's capabilities for coding sessions: never another owner's."""
    return coding_capabilities.capabilities(db, auth_key.user_id)
