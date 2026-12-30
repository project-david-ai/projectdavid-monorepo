"""An owner's network credentials for coding sessions (spec 016 tasks T047).

contracts/network-credentials.md, section 2: the owner stores a secret for one exact host with
their own key, and reads, lists and deletes what they stored, never its value. A Run whose
snapshot names the host in ``credentials`` has the egress proxy add the secret to the requests
that its session makes to that host (INV-COD-29, INV-COD-30). The body is read here, not by a
model that would put the value into a validation error: every refusal is a fixed text.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.entities_api.dependencies import get_api_key, get_db
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import coding_credentials
from src.api.entities_api.services.coding_credentials import CredentialFailure

router = APIRouter(
    prefix="/coding/network-credentials", tags=["Coding network credentials"]
)

#: The largest body of a credential: its value, its names and the JSON around them.
MAX_BODY = 16 * 1024
FIELDS = frozenset({"kind", "username", "header", "value"})


class NetworkCredential(BaseModel):
    """What an owner is shown of a credential: never its value."""

    host: str
    kind: str
    username: Optional[str] = None
    header: Optional[str] = None
    created_at: str
    updated_at: str


def _refused(failure: CredentialFailure) -> HTTPException:
    return HTTPException(status_code=failure.status_code, detail=failure.text)


async def _body(request: Request) -> dict[str, Any]:
    """The request's JSON object with only the credential's fields, or the fixed 422."""
    invalid = CredentialFailure(422, coding_credentials.TEXT_FIELDS)
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MAX_BODY:
        raise _refused(invalid)
    data = await request.body()
    if len(data) > MAX_BODY:
        raise _refused(invalid)
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        raise _refused(invalid) from None
    if not isinstance(document, dict) or set(document) - FIELDS:
        raise _refused(invalid)
    return document


@router.put(
    "/{host}", response_model=NetworkCredential, response_model_exclude_none=True
)
async def put_network_credential(
    host: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Store the owner's credential for a host, replacing the one that is there. 201 for a new
    one, 200 for a replacement; the answer never holds the value."""
    document = await _body(request)
    try:
        answer, created = await run_in_threadpool(
            coding_credentials.put,
            db,
            auth_key.user_id,
            host,
            kind=document.get("kind"),
            username=document.get("username"),
            header=document.get("header"),
            value=document.get("value"),
        )
    except CredentialFailure as failure:
        raise _refused(failure) from None
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return answer


@router.get(
    "", response_model=list[NetworkCredential], response_model_exclude_none=True
)
def list_network_credentials(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """The owner's credentials, oldest first, without their values."""
    return coding_credentials.list_all(db, auth_key.user_id)


@router.get(
    "/{host}", response_model=NetworkCredential, response_model_exclude_none=True
)
def read_network_credential(
    host: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    try:
        return coding_credentials.read(db, auth_key.user_id, host)
    except CredentialFailure as failure:
        raise _refused(failure) from None


@router.delete(
    "/{host}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_network_credential(
    host: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Remove the owner's credential for a host; the sessions that hold it drop it at once."""
    try:
        coding_credentials.delete(db, auth_key.user_id, host)
    except CredentialFailure as failure:
        raise _refused(failure) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
