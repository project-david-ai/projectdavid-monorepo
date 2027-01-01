"""Authenticated MCP registration management API."""

import logging
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from projectdavid_common import ValidationInterface
from projectdavid_common.schemas.mcp_schemas import McpServerAuth
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.entities_api.dependencies import get_api_key, get_db, get_redis
from src.api.entities_api.models.models import ApiKey as ApiKeyModel
from src.api.entities_api.services import mcp_sign_in
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.mcp_registration_service import (
    McpRegistrationService,
)
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    origin,
)

router = APIRouter(tags=["MCP"])
validator = ValidationInterface()
logger = logging.getLogger(__name__)


@router.post(
    "/mcp/servers",
    response_model=validator.McpServerRegistrationRead,
)
def create_mcp_server(
    registration: validator.McpServerRegistrationCreate,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] registering MCP server")

    return McpRegistrationService().register_server(
        registration,
        user_id=auth_key.user_id,
    )


@router.get(
    "/mcp/servers",
    response_model=list[validator.McpServerRegistrationRead],
)
def list_mcp_servers(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] listing MCP servers")

    return McpRegistrationService().list_servers(
        user_id=auth_key.user_id,
    )


@router.get(
    "/mcp/servers/{server_id}",
    response_model=validator.McpServerRegistrationRead,
)
def get_mcp_server(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] reading MCP server " f"{server_id}")

    return McpRegistrationService().get_server(
        server_id=server_id,
        user_id=auth_key.user_id,
    )


@router.patch(
    "/mcp/servers/{server_id}",
    response_model=validator.McpServerRegistrationRead,
)
def update_mcp_server(
    server_id: str,
    registration: validator.McpServerRegistrationUpdate,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] updating MCP server " f"{server_id}")

    return McpRegistrationService().update_server(
        server_id=server_id,
        registration=registration,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )


async def _rotation_auth(request: Request) -> McpServerAuth:
    # FastAPI's default validation errors may reflect raw input. Parse this
    # credential-bearing body here and return only a fixed, sanitized error.
    try:
        auth = McpServerAuth.model_validate(await request.json())
    except ValueError:
        raise HTTPException(422, "Invalid MCP bearer token request") from None
    if auth.type != "bearer" or auth.token is None:
        raise HTTPException(422, "Bearer authentication is required")
    return auth


@router.put(
    "/mcp/servers/{server_id}/credential",
    response_model=validator.McpServerRegistrationRead,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["type", "token"],
                        "additionalProperties": False,
                        "properties": {
                            "type": {"type": "string", "enum": ["bearer"]},
                            "token": {
                                "type": "string",
                                "format": "password",
                                "writeOnly": True,
                            },
                        },
                    },
                },
            },
        },
    },
)
def rotate_mcp_server_credential(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    auth: McpServerAuth = Depends(_rotation_auth),
):
    if auth.token is None:
        raise HTTPException(422, "Bearer authentication is required")

    return McpRegistrationService().rotate_server_credential(
        server_id=server_id,
        user_id=auth_key.user_id,
        token=auth.token,
        is_protected_key=bool(auth_key.is_protected),
    )


class AwsRole(BaseModel):
    """A role that the caller made in their own AWS account."""

    role_arn: str = Field(min_length=1, max_length=2048)

    model_config = ConfigDict(extra="forbid")


class AwsAccess(BaseModel):
    """The AWS role of a registration, and what its owner needs to make one.

    ``available`` says whether this deployment connects AWS accounts at all.
    """

    role_arn: str | None = None
    available: bool
    principal_arn: str | None = None
    external_id: str | None = None
    policy_arn: str | None = None
    trust_policy: dict[str, Any] | None = None


@router.get("/mcp/servers/{server_id}/aws-role", response_model=AwsAccess)
def get_mcp_server_aws_role(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    return McpRegistrationService().aws_access(
        server_id=server_id, user_id=auth_key.user_id
    )


@router.put("/mcp/servers/{server_id}/aws-role", response_model=AwsAccess)
def set_mcp_server_aws_role(
    server_id: str,
    role: AwsRole,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Open the caller's AWS account to AWS's MCP server, to read, with a role that they made."""
    service = McpRegistrationService()
    service.set_aws_role(
        server_id=server_id,
        user_id=auth_key.user_id,
        role_arn=role.role_arn.strip(),
        is_protected_key=bool(auth_key.is_protected),
    )
    return service.aws_access(server_id=server_id, user_id=auth_key.user_id)


@router.delete(
    "/mcp/servers/{server_id}/aws-role",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def remove_mcp_server_aws_role(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    McpRegistrationService().set_aws_role(
        server_id=server_id,
        user_id=auth_key.user_id,
        role_arn=None,
        is_protected_key=bool(auth_key.is_protected),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _browser_address(address: str) -> str:
    """Where a sign-in may end: an HTTPS page, or one that the caller's own computer serves."""
    try:
        scheme, host, _port = origin(address)
    except OutboundPolicyError:
        scheme = host = ""
    if "#" in address or not (
        scheme == "https" or host in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError("must be an HTTPS address, or one of your own computer")
    return address


class SignInStart(BaseModel):
    """Where the browser comes back to after the sign-in, and what agents may do with it.

    Without ``scopes`` the sign-in asks for all that the server names, or that the deployment's
    own client may ask for. ``client_id`` and ``client_secret`` name a client that the caller
    made at the sign-in service.
    """

    redirect_uri: Annotated[
        str, Field(max_length=2048), AfterValidator(_browser_address)
    ]
    scopes: (
        Annotated[
            list[
                Annotated[
                    str, Field(pattern=r"^[\x21\x23-\x5B\x5D-\x7E]+$", max_length=256)
                ]
            ],
            Field(min_length=1, max_length=50),
        ]
        | None
    ) = None
    client_id: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    client_secret: Annotated[SecretStr, Field(min_length=1, max_length=2048)] | None = (
        None
    )

    model_config = ConfigDict(extra="forbid")


class SignInStarted(BaseModel):
    """The address that the caller opens in their browser, and until when it can be used."""

    authorization_url: str
    expires_at: datetime


class SignInComplete(BaseModel):
    """What the browser brought back in its address: ``iss`` where the service sends it."""

    code: str = Field(min_length=1, max_length=4096)
    state: str = Field(min_length=1, max_length=512)
    iss: str | None = Field(default=None, max_length=2048)

    model_config = ConfigDict(extra="forbid")


class SignInStatus(BaseModel):
    """The caller's sign-in to an MCP server: at which service, and with which rights."""

    signed_in: bool
    ended: bool
    issuer: str | None = None
    scopes: list[str] = []


class SignInCompleted(SignInStatus):
    server_id: str


class SignedOut(BaseModel):
    """Whether the sign-in ended at its service too, and not only here."""

    revoked: bool


class SignInServer(BaseModel):
    """An MCP server at whose sign-in service this deployment is known, and its rights there."""

    url: str
    scopes: list[str]


@router.get("/mcp/sign-in", response_model=list[SignInServer])
def list_mcp_sign_in_servers(
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    return [
        SignInServer(url=url, scopes=list(scopes))
        for client in mcp_sign_in.platform_clients()
        for url, scopes in client.servers.items()
    ]


@router.get("/mcp/servers/{server_id}/sign-in", response_model=SignInStatus)
def get_mcp_server_sign_in(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    return McpRegistrationService().sign_in_status(
        server_id=server_id, user_id=auth_key.user_id
    )


@router.post(
    "/mcp/servers/{server_id}/sign-in",
    response_model=SignInStarted,
    status_code=status.HTTP_201_CREATED,
)
async def start_mcp_server_sign_in(
    server_id: str,
    request: SignInStart,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """Begin the caller's sign-in to a server that they registered without a token."""
    url = await run_in_threadpool(
        McpRegistrationService().sign_in_server,
        server_id=server_id,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )
    secret = request.client_secret
    started = await mcp_sign_in.start(
        url,
        owner_id=auth_key.user_id,
        server_id=server_id,
        redirect_uri=request.redirect_uri,
        scopes=request.scopes,
        client_id=request.client_id,
        client_secret=None if secret is None else secret.get_secret_value(),
    )
    try:
        record = CredentialService().encrypt_payload(started.record)
        await redis.set(started.key, record, ex=mcp_sign_in.SIGN_IN_SECONDS)
    except (CredentialConfigurationError, RedisError):
        raise HTTPException(503, "MCP credential storage is unavailable") from None
    return SignInStarted(
        authorization_url=started.authorization_url,
        expires_at=datetime.fromtimestamp(started.expires_at, timezone.utc),
    )


@router.post("/mcp/sign-in/complete", response_model=SignInCompleted)
async def complete_mcp_server_sign_in(
    request: SignInComplete,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
    redis: Redis = Depends(get_redis),
):
    """Keep the sign-in that the caller's browser came back from, once."""
    try:
        # Read and removed at once: a state is usable once, whoever presents it.
        kept = await redis.getdel(mcp_sign_in.state_key(request.state))
        record = CredentialService().decrypt_payload(kept) if kept else None
    except (CredentialConfigurationError, RedisError):
        raise HTTPException(503, "MCP credential storage is unavailable") from None
    except CredentialResolutionError:
        record = None
    record = mcp_sign_in.pending(record, auth_key.user_id)

    service = McpRegistrationService()
    whose = {
        "server_id": record["server_id"],
        "user_id": auth_key.user_id,
        "is_protected_key": bool(auth_key.is_protected),
    }
    # The code is spent only for a registration that can keep what it gives.
    await run_in_threadpool(service.sign_in_server, **whose)
    sign_in = await mcp_sign_in.complete(
        record, owner_id=auth_key.user_id, code=request.code, iss=request.iss
    )
    try:
        await run_in_threadpool(service.keep_sign_in, sign_in=sign_in, **whose)
    except Exception:
        await run_in_threadpool(service.end_sign_in, sign_in, auth_key.user_id)
        raise
    return SignInCompleted(server_id=record["server_id"], **sign_in.status())


@router.delete("/mcp/servers/{server_id}/sign-in", response_model=SignedOut)
def remove_mcp_server_sign_in(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    """Forget the caller's sign-in to a server, and end it at its service where that offers it."""
    return SignedOut(
        revoked=McpRegistrationService().keep_sign_in(
            server_id=server_id,
            user_id=auth_key.user_id,
            sign_in=None,
            is_protected_key=bool(auth_key.is_protected),
        )
    )


@router.delete(
    "/mcp/servers/{server_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_mcp_server(
    server_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] deleting MCP server " f"{server_id}")

    McpRegistrationService().delete_server(
        server_id=server_id,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/mcp/servers/{server_id}/tools",
    response_model=validator.McpToolDiscoveryPageRead,
)
async def discover_mcp_server_tools(
    server_id: str,
    cursor: str | None = None,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(f"[{auth_key.user_id}] discovering MCP server " f"{server_id}")

    page = await McpRegistrationService().discover_tools(
        user_id=auth_key.user_id,
        server_id=server_id,
        cursor=cursor,
    )

    return validator.McpToolDiscoveryPageRead(
        tools=[
            validator.McpDiscoveredToolRead(
                server_id=tool.server_id,
                remote_name=tool.remote_name,
                canonical_id=tool.canonical_id,
                provider_name=tool.provider_name,
                definition=tool.definition.to_function_tool(),
            )
            for tool in page.tools
        ],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/assistants/{assistant_id}/mcp-tools",
    response_model=list[validator.AssistantMcpToolRead],
)
def list_assistant_mcp_tools(
    assistant_id: str,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(
        f"[{auth_key.user_id}] listing assistant MCP " f"tools for {assistant_id}"
    )

    return McpRegistrationService().list_assistant_tools(
        assistant_id=assistant_id,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )


@router.post(
    "/assistants/{assistant_id}/mcp-tools",
    response_model=list[validator.AssistantMcpToolRead],
)
async def attach_assistant_mcp_tools(
    assistant_id: str,
    attachment: validator.AssistantMcpToolsAttach,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(
        f"[{auth_key.user_id}] attaching assistant MCP " f"tools to {assistant_id}"
    )

    return await McpRegistrationService().attach_tools(
        assistant_id=assistant_id,
        attachment=attachment,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )


@router.delete(
    "/assistants/{assistant_id}/mcp-tools",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def detach_assistant_mcp_tools(
    assistant_id: str,
    attachment: validator.AssistantMcpToolsDetach,
    db: Session = Depends(get_db, scope="function"),
    auth_key: ApiKeyModel = Depends(get_api_key),
):
    logger.info(
        f"[{auth_key.user_id}] detaching assistant MCP " f"tools from {assistant_id}"
    )

    McpRegistrationService().detach_tools(
        assistant_id=assistant_id,
        attachment=attachment,
        user_id=auth_key.user_id,
        is_protected_key=bool(auth_key.is_protected),
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)
