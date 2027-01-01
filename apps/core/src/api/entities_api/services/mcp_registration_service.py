"""Durable user-owned MCP registration and assistant attachment service."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict
from functools import partial
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx2
from fastapi import HTTPException
from mcp.types import Tool
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_orm.projectdavid_orm.models import (
    AssistantMcpTool,
    Credential,
    McpServerRegistration,
)
from pydantic import SecretStr
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Assistant
from src.api.entities_api.orchestration.mcp_outbound_transport import (
    McpOutboundTransport,
    max_tool_list_bytes,
    refused_responses,
)
from src.api.entities_api.orchestration.mcp_remote_client import (
    MAX_TOOL_PAGES,
    RemoteMcpClient,
)
from src.api.entities_api.orchestration.mcp_tool_discovery import (
    McpDiscoveredTool,
    McpToolDiscoveryPage,
    adapt_mcp_list_tools_result,
    adapt_mcp_tools,
)
from src.api.entities_api.orchestration.mcp_tool_executor import McpToolExecutor
from src.api.entities_api.orchestration.tool_abi import ToolDefinition
from src.api.entities_api.services import aws_account_access, mcp_sign_in
from src.api.entities_api.services.assistants_service import playground_assistant_ids
from src.api.entities_api.services.aws_account_access import (
    AwsAccessRefused,
    RoleSigner,
)
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.mcp_sign_in import SignedIn, SignIn, SignInRefused
from src.api.entities_api.services.mcp_tool_config import (
    function_tool_name,
    remove_function_tools,
    upsert_function_tool,
)
from src.api.entities_api.utilities.cache_utils import get_sync_invalidator

validator = ValidationInterface()
logger = logging.getLogger(__name__)

TEXT_UNUSABLE_TOOL_LIST = "Remote MCP server returned a tool list that cannot be used."


def _not_listed(reason: str) -> Exception:
    """Why the tools of a server are not known. A sign-in that is missing or over is for its
    owner to make, and has a code of its own."""
    return mcp_sign_in.refusal(reason) or HTTPException(
        status_code=502, detail=f"Remote MCP tool discovery failed: {reason}"
    )


def _usable(adapt, *args, **kwargs):
    """A server's tool list, adapted; a list that cannot be used is the server's fault."""
    try:
        return adapt(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=TEXT_UNUSABLE_TOOL_LIST) from exc


class McpRegistrationService:
    """Own remote MCP registrations and assistant-specific tool provenance."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Any] = SessionLocal,
        client_factory: Callable[..., RemoteMcpClient] = RemoteMcpClient,
        cache_invalidator_factory: Callable[[], Any] = get_sync_invalidator,
        credential_service: CredentialService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._client_factory = client_factory
        self._cache_invalidator_factory = cache_invalidator_factory
        self._credential_service = credential_service or CredentialService(
            session_factory=session_factory,
        )

    @staticmethod
    def _assert_auth_compatible(
        registration: McpServerRegistration,
        requested_auth_type: str,
    ) -> None:
        if registration.auth_type != requested_auth_type:
            raise HTTPException(
                status_code=409,
                detail=(
                    "MCP server registration already exists with a different "
                    "authentication configuration"
                ),
            )

    @asynccontextmanager
    async def _remote_client_context(
        self,
        *,
        url: str,
        timeout_seconds: float,
        owner_id: str,
        auth_type: str,
        credential_id: str | None,
        server_id: str,
    ) -> AsyncIterator[RemoteMcpClient]:
        """A connection to a server with its owner's access: the token or the AWS role that
        ``credential_id`` names, or the sign-in that the registration ``server_id`` keeps at the
        moment of each request."""
        headers: dict[str, str] = {}
        signer: RoleSigner | SignedIn | None = None
        hooks: dict[str, list] = {}

        if auth_type == "bearer":
            if credential_id is None:
                raise RuntimeError("MCP authentication configuration is invalid")

            try:
                payload = self._credential_service.resolve(
                    credential_id=credential_id,
                    user_id=owner_id,
                    expected_kind="bearer",
                )
            except (
                CredentialConfigurationError,
                CredentialResolutionError,
            ) as exc:
                raise RuntimeError("MCP authentication is unavailable") from exc

            token = payload.get("token")

            if not isinstance(token, str) or not token:
                raise RuntimeError("MCP authentication is unavailable")

            headers["Authorization"] = f"Bearer {token}"
            hooks = mcp_sign_in.explain_401(mcp_sign_in.TOKEN_REFUSED)
        elif auth_type != "none":
            raise RuntimeError("Unsupported MCP authentication configuration")
        elif not aws_account_access.is_aws_server(url):
            whose = {"server_id": server_id, "user_id": owner_id}
            signer = SignedIn(
                owner_id,
                partial(self._sign_in, **whose),
                partial(self._change_sign_in, **whose),
            )
        elif credential_id is None:
            hooks = mcp_sign_in.explain_401(aws_account_access.TEXTS["none"])
        else:
            # The owner's AWS role signs every request, and none goes out without it. It is read
            # again for each session, so a role that the owner takes back ends with its session.
            signer = RoleSigner(
                url,
                lambda: aws_account_access.take(
                    self._aws_role(credential_id=credential_id, owner_id=owner_id),
                    owner_id,
                ),
            )

        # Every discovery and runtime connection uses the same egress policy,
        # including unauthenticated registrations. The SDK borrows this client.
        transport = McpOutboundTransport(
            url,
            resolution_timeout=min(timeout_seconds, 10.0),
            owner_id=owner_id,
        )
        http_client = httpx2.AsyncClient(
            headers=headers,
            auth=signer,
            event_hooks=hooks,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx2.Timeout(
                timeout_seconds, read=300.0, connect=min(timeout_seconds, 10.0)
            ),
        )
        try:
            async with self._client_factory(
                url,
                http_client=http_client,
                read_timeout_seconds=timeout_seconds,
            ) as client:
                yield client
        finally:
            await http_client.aclose()

    @staticmethod
    def _normalize_url(url: object) -> str:
        raw = str(url).strip()

        try:
            parsed = urlsplit(raw)
            port = parsed.port
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="MCP endpoint URL is invalid",
            ) from exc

        scheme = parsed.scheme.lower()

        if scheme not in {"http", "https"} or not parsed.hostname:
            raise HTTPException(
                status_code=400,
                detail=("Remote MCP endpoint must be an absolute " "HTTP or HTTPS URL"),
            )

        if parsed.username is not None or parsed.password is not None:
            raise HTTPException(
                status_code=400,
                detail="MCP endpoint URLs may not contain credentials",
            )

        host = parsed.hostname.lower()

        # urlsplit strips IPv6 brackets from hostname.
        if ":" in host:
            host = f"[{host}]"

        default_port = (scheme == "http" and port == 80) or (
            scheme == "https" and port == 443
        )

        if port is not None and not default_port:
            host = f"{host}:{port}"

        path = parsed.path or "/"

        # URL fragments are never sent to the remote server, so they must not
        # produce distinct registration identities.
        return urlunsplit(
            (
                scheme,
                host,
                path,
                parsed.query,
                "",
            )
        )

    @staticmethod
    def _identity_key(
        *,
        transport: str,
        normalized_url: str,
    ) -> str:
        payload = f"{transport}\0{normalized_url}".encode()
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _registration_read(
        row: McpServerRegistration,
    ) -> validator.McpServerRegistrationRead:
        return validator.McpServerRegistrationRead.model_validate(row)

    @staticmethod
    def _attachment_read(
        row: AssistantMcpTool,
    ) -> validator.AssistantMcpToolRead:
        return validator.AssistantMcpToolRead.model_validate(row)

    @staticmethod
    def _assert_assistant_owner(
        assistant: Assistant,
        user_id: str,
    ) -> None:
        """
        Raise unless user_id owns the assistant, as AssistantService does.

        A caller the assistant is not shared with gets exactly the answer for an
        id that does not exist (404), so an MCP call never confirms that another
        tenant's assistant exists (INV-IAM-08). A user it is shared with is told
        the truth (403).
        """
        if assistant.owner_id is not None and assistant.owner_id == user_id:
            return  # the owner: no association is read

        is_associated = any(user.id == user_id for user in assistant.users)
        if is_associated:
            raise HTTPException(
                status_code=403,
                detail=("You do not have permission to modify this assistant."),
            )
        raise HTTPException(status_code=404, detail="Assistant not found")

    @staticmethod
    def _can_access_protected_assistant(
        assistant: Assistant,
        *,
        user_id: str,
        is_protected_key: bool,
    ) -> bool:
        # Match AssistantService's protected Playground authorization.
        return (
            is_protected_key
            and assistant.owner_id == user_id
            and assistant.id in playground_assistant_ids(user_id)
        )

    @staticmethod
    def _assert_registration_mutation_allowed(
        db: Any,
        *,
        assistant_ids: set[str],
        user_id: str,
        is_protected_key: bool,
    ) -> None:
        if not assistant_ids:
            return

        protected_assistants = (
            db.query(Assistant)
            .filter(
                Assistant.id.in_(assistant_ids),
                Assistant.is_protected.is_(True),
            )
            .all()
        )
        for assistant in protected_assistants:
            if not McpRegistrationService._can_access_protected_assistant(
                assistant,
                user_id=user_id,
                is_protected_key=is_protected_key,
            ):
                raise HTTPException(
                    status_code=403,
                    detail="MCP server cannot be modified with this API key",
                )

    @staticmethod
    def _owned_assistant(
        db: Any,
        *,
        assistant_id: str,
        user_id: str,
        is_protected_key: bool = False,
    ) -> Assistant:
        assistant = (
            db.query(Assistant)
            .filter(
                Assistant.id == assistant_id,
                Assistant.deleted_at.is_(None),
            )
            .first()
        )

        if assistant is None:
            raise HTTPException(
                status_code=404,
                detail="Assistant not found",
            )

        if assistant.is_protected:
            if not McpRegistrationService._can_access_protected_assistant(
                assistant,
                user_id=user_id,
                is_protected_key=is_protected_key,
            ):
                raise HTTPException(404, "Assistant not found")
        else:
            McpRegistrationService._assert_assistant_owner(
                assistant,
                user_id,
            )

        return assistant

    @staticmethod
    def _owned_registration(
        db: Any,
        *,
        server_id: str,
        user_id: str,
        require_enabled: bool = False,
        lock: bool = False,
    ) -> McpServerRegistration:
        query = db.query(McpServerRegistration).filter(
            McpServerRegistration.id == server_id,
            McpServerRegistration.owner_id == user_id,
        )
        if lock:
            # Serialize registration mutation with attachment writes. Acquire
            # before reading attachment state in the write transaction.
            query = query.with_for_update()
        registration = query.first()

        if registration is None:
            raise HTTPException(
                status_code=404,
                detail="MCP server registration not found",
            )

        if require_enabled and not registration.enabled:
            raise HTTPException(
                status_code=409,
                detail="MCP server registration is disabled",
            )

        return registration

    def _invalidate_assistant_cache(self, assistant_id: str) -> None:
        try:
            cache = self._cache_invalidator_factory()
            cache.invalidate_sync(assistant_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Failed to invalidate assistant cache after MCP update: %s",
                exc,
            )

    def register_server(
        self,
        registration: validator.McpServerRegistrationCreate,
        *,
        user_id: str,
    ) -> validator.McpServerRegistrationRead:
        """Create-or-return a user-owned remote MCP registration."""

        normalized_url = self._normalize_url(registration.url)

        identity_key = self._identity_key(
            transport=registration.transport,
            normalized_url=normalized_url,
        )

        requested_auth_type = registration.auth.type

        with self._session_factory() as db:
            existing = (
                db.query(McpServerRegistration)
                .filter(
                    McpServerRegistration.owner_id == user_id,
                    McpServerRegistration.identity_key == identity_key,
                )
                .first()
            )

            if existing is not None:
                self._assert_auth_compatible(
                    existing,
                    requested_auth_type,
                )
                return self._registration_read(existing)

            credential_id: str | None = None

            if requested_auth_type == "bearer":
                token = registration.auth.token

                if token is None:
                    raise HTTPException(
                        status_code=400,
                        detail="Bearer authentication requires a token",
                    )

                try:
                    credential = self._credential_service.create_in_session(
                        db=db,
                        user_id=user_id,
                        kind="bearer",
                        payload={
                            "token": token.get_secret_value(),
                        },
                    )
                except CredentialConfigurationError as exc:
                    db.rollback()
                    raise HTTPException(
                        status_code=503,
                        detail="MCP credential storage is unavailable",
                    ) from exc

                credential_id = credential.id

            row = McpServerRegistration(
                id=UtilsInterface.IdentifierService.generate_prefixed_id("mcpreg"),
                owner_id=user_id,
                name=registration.name,
                url=normalized_url,
                normalized_url=normalized_url,
                identity_key=identity_key,
                transport=registration.transport,
                auth_type=requested_auth_type,
                credential_id=credential_id,
                timeout_seconds=registration.timeout_seconds,
                enabled=True,
            )

            db.add(row)

            try:
                db.commit()
            except IntegrityError:
                db.rollback()

                existing = (
                    db.query(McpServerRegistration)
                    .filter(
                        McpServerRegistration.owner_id == user_id,
                        McpServerRegistration.identity_key == identity_key,
                    )
                    .first()
                )

                if existing is None:
                    raise

                self._assert_auth_compatible(
                    existing,
                    requested_auth_type,
                )
                return self._registration_read(existing)

            db.refresh(row)
            return self._registration_read(row)

    def list_servers(
        self,
        *,
        user_id: str,
    ) -> list[validator.McpServerRegistrationRead]:
        """List registrations owned by one user."""

        with self._session_factory() as db:
            rows = (
                db.query(McpServerRegistration)
                .filter(McpServerRegistration.owner_id == user_id)
                .order_by(
                    McpServerRegistration.created_at,
                    McpServerRegistration.id,
                )
                .all()
            )

            return [self._registration_read(row) for row in rows]

    def get_server(
        self,
        *,
        server_id: str,
        user_id: str,
    ) -> validator.McpServerRegistrationRead:
        """Return one registration owned by the authenticated user."""

        with self._session_factory() as db:
            row = self._owned_registration(
                db,
                server_id=server_id,
                user_id=user_id,
            )

            return self._registration_read(row)

    def update_server(
        self,
        *,
        server_id: str,
        registration: validator.McpServerRegistrationUpdate,
        user_id: str,
        is_protected_key: bool = False,
    ) -> validator.McpServerRegistrationRead:
        """Update mutable registration configuration."""

        data = registration.model_dump(
            exclude_unset=True,
            exclude_none=True,
        )

        if not data:
            return self.get_server(
                server_id=server_id,
                user_id=user_id,
            )

        unexpected = set(data) - {
            "name",
            "timeout_seconds",
            "enabled",
        }

        if unexpected:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Unsupported MCP registration update fields: "
                    + ", ".join(sorted(unexpected))
                ),
            )

        assistant_ids: set[str] = set()

        with self._session_factory() as db:
            row = self._owned_registration(
                db,
                server_id=server_id,
                user_id=user_id,
                lock=True,
            )

            attachments = (
                db.query(AssistantMcpTool)
                .filter(AssistantMcpTool.registration_id == row.id)
                .all()
            )

            assistant_ids = {attachment.assistant_id for attachment in attachments}
            self._assert_registration_mutation_allowed(
                db,
                assistant_ids=assistant_ids,
                user_id=user_id,
                is_protected_key=is_protected_key,
            )

            for field in (
                "name",
                "timeout_seconds",
                "enabled",
            ):
                if field in data:
                    setattr(
                        row,
                        field,
                        data[field],
                    )

            db.commit()
            db.refresh(row)

            result = self._registration_read(row)

        # Persisted attachment provider aliases are deliberately
        # durable. Renaming a registration changes the namespace
        # used by future discovery/new attachments only.
        for assistant_id in assistant_ids:
            self._invalidate_assistant_cache(assistant_id)

        return result

    def rotate_server_credential(
        self,
        *,
        server_id: str,
        user_id: str,
        token: SecretStr,
        is_protected_key: bool = False,
    ) -> validator.McpServerRegistrationRead:
        """Explicitly replace a bearer token without changing tool bindings."""
        plaintext = token.get_secret_value()
        if not plaintext or any(not 33 <= ord(char) <= 126 for char in plaintext):
            raise HTTPException(422, "Invalid MCP bearer token")

        with self._session_factory() as db:
            row = self._owned_registration(
                db, server_id=server_id, user_id=user_id, lock=True
            )
            attachments = (
                db.query(AssistantMcpTool)
                .filter(AssistantMcpTool.registration_id == row.id)
                .all()
            )
            assistant_ids = {attachment.assistant_id for attachment in attachments}
            self._assert_registration_mutation_allowed(
                db,
                assistant_ids=assistant_ids,
                user_id=user_id,
                is_protected_key=is_protected_key,
            )
            if row.auth_type != "bearer":
                raise HTTPException(
                    409, "MCP server does not use bearer authentication"
                )
            if row.credential_id is None:
                raise HTTPException(409, "MCP credential reference is missing")

            # Do not rotate a shared credential through a single registration.
            # Normal registration creation always allocates its own credential.
            shared = (
                db.query(McpServerRegistration.id)
                .filter(
                    McpServerRegistration.credential_id == row.credential_id,
                    McpServerRegistration.id != row.id,
                )
                .first()
            )
            if shared is not None:
                raise HTTPException(409, "MCP credential is shared by registrations")

            try:
                self._credential_service.replace_in_session(
                    db=db,
                    credential_id=row.credential_id,
                    user_id=user_id,
                    expected_kind="bearer",
                    payload={"token": plaintext},
                )
            except CredentialConfigurationError:
                db.rollback()
                raise HTTPException(
                    503, "MCP credential storage is unavailable"
                ) from None
            except CredentialResolutionError:
                db.rollback()
                raise HTTPException(
                    409, "MCP credential reference is invalid"
                ) from None

            row.updated_at = func.now()
            db.commit()
            db.refresh(row)
            result = self._registration_read(row)

        for assistant_id in assistant_ids:
            self._invalidate_assistant_cache(assistant_id)
        return result

    def delete_server(
        self,
        *,
        server_id: str,
        user_id: str,
        is_protected_key: bool = False,
    ) -> None:
        """Delete a registration and its assistant-facing capabilities."""

        former = self._kept_sign_in(server_id=server_id, user_id=user_id)
        assistant_ids: set[str] = set()

        with self._session_factory() as db:
            registration = self._owned_registration(
                db,
                server_id=server_id,
                user_id=user_id,
                lock=True,
            )

            credential_id = registration.credential_id

            attachments = (
                db.query(AssistantMcpTool)
                .filter(AssistantMcpTool.registration_id == registration.id)
                .all()
            )

            self._assert_registration_mutation_allowed(
                db,
                assistant_ids={attachment.assistant_id for attachment in attachments},
                user_id=user_id,
                is_protected_key=is_protected_key,
            )

            aliases_by_assistant: dict[
                str,
                set[str],
            ] = {}

            for attachment in attachments:
                assistant_ids.add(attachment.assistant_id)

                aliases_by_assistant.setdefault(
                    attachment.assistant_id,
                    set(),
                ).add(attachment.provider_name)

            for (
                assistant_id,
                provider_names,
            ) in aliases_by_assistant.items():
                assistant = (
                    db.query(Assistant).filter(Assistant.id == assistant_id).first()
                )

                if assistant is not None:
                    assistant.tool_configs = remove_function_tools(
                        list(assistant.tool_configs or []),
                        provider_names,
                    )

            for attachment in attachments:
                db.delete(attachment)

            db.delete(registration)
            db.flush()

            if credential_id is not None:
                remaining_references = (
                    db.query(McpServerRegistration)
                    .filter(McpServerRegistration.credential_id == credential_id)
                    .count()
                )

                if remaining_references == 0:
                    credential = (
                        db.query(Credential)
                        .filter(
                            Credential.id == credential_id,
                            Credential.owner_id == user_id,
                        )
                        .first()
                    )

                    if credential is not None:
                        db.delete(credential)

            db.commit()

        for assistant_id in assistant_ids:
            self._invalidate_assistant_cache(assistant_id)
        self.end_sign_in(former, user_id)

    def _aws_role(self, *, credential_id: str, owner_id: str) -> str:
        try:
            payload = self._credential_service.resolve(
                credential_id=credential_id,
                user_id=owner_id,
                expected_kind=aws_account_access.KIND,
            )
        except CredentialResolutionError:
            raise AwsAccessRefused("gone") from None
        return payload["role_arn"]

    @staticmethod
    def _aws_registration(
        db: Any, *, server_id: str, user_id: str, lock: bool = False
    ) -> McpServerRegistration:
        """The owner's registration of AWS's own server, the only one that takes a role."""
        row = McpRegistrationService._owned_registration(
            db, server_id=server_id, user_id=user_id, lock=lock
        )
        if row.auth_type != "none" or not aws_account_access.is_aws_server(row.url):
            raise AwsAccessRefused("not_aws")
        return row

    def aws_access(self, *, server_id: str, user_id: str) -> dict[str, Any]:
        """The AWS role that the registration has, and what its owner needs to make one."""
        with self._session_factory() as db:
            row = self._aws_registration(db, server_id=server_id, user_id=user_id)
            credential_id = row.credential_id

        role_arn = None
        if credential_id is not None:
            role_arn = self._aws_role(credential_id=credential_id, owner_id=user_id)
        trusted = aws_account_access.principal()
        if trusted is None:
            return {"role_arn": role_arn, "available": False}
        return {
            "role_arn": role_arn,
            "available": True,
            "principal_arn": trusted,
            "external_id": user_id,
            "policy_arn": aws_account_access.READ_ONLY,
            "trust_policy": aws_account_access.trust_policy(trusted, user_id),
        }

    def set_aws_role(
        self,
        *,
        server_id: str,
        user_id: str,
        role_arn: str | None,
        is_protected_key: bool = False,
    ) -> None:
        """Keep the owner's AWS role for the registration, or forget it (None)."""
        with self._session_factory() as db:
            self._aws_registration(db, server_id=server_id, user_id=user_id)
        if role_arn is not None:
            # AWS is asked while no row is locked.
            aws_account_access.check(role_arn, user_id)
        self._keep_access(
            self._aws_registration,
            server_id=server_id,
            user_id=user_id,
            kind=aws_account_access.KIND,
            payload=None if role_arn is None else {"role_arn": role_arn},
            is_protected_key=is_protected_key,
        )

    def _assert_registration_changeable(
        self, db: Any, row: McpServerRegistration, *, is_protected_key: bool
    ) -> None:
        attached = db.query(AssistantMcpTool.assistant_id).filter(
            AssistantMcpTool.registration_id == row.id
        )
        self._assert_registration_mutation_allowed(
            db,
            assistant_ids={assistant_id for (assistant_id,) in attached},
            user_id=row.owner_id,
            is_protected_key=is_protected_key,
        )

    def _keep_access(
        self,
        registration: Callable[..., McpServerRegistration],
        *,
        server_id: str,
        user_id: str,
        kind: str,
        payload: dict[str, Any] | None,
        is_protected_key: bool,
    ) -> None:
        """Keep what opens a server to a registration without a token, or forget it (None)."""
        with self._session_factory() as db:
            row = registration(db, server_id=server_id, user_id=user_id, lock=True)
            self._assert_registration_changeable(
                db, row, is_protected_key=is_protected_key
            )
            former = row.credential_id
            try:
                if payload is None:
                    row.credential_id = None
                    db.flush()
                    db.query(Credential).filter(
                        Credential.id == former, Credential.owner_id == user_id
                    ).delete()
                elif former is None:
                    row.credential_id = self._credential_service.create_in_session(
                        db=db,
                        user_id=user_id,
                        kind=kind,
                        payload=payload,
                    ).id
                else:
                    # In the place of the former: a Run that is going on takes the new one next.
                    self._credential_service.replace_in_session(
                        db=db,
                        credential_id=former,
                        user_id=user_id,
                        expected_kind=kind,
                        payload=payload,
                    )
            except (CredentialConfigurationError, CredentialResolutionError):
                raise HTTPException(
                    503, "MCP credential storage is unavailable"
                ) from None
            db.commit()

    def _credential_of(self, *, server_id: str, user_id: str) -> str | None:
        """The credential that an owner's registration has now."""
        with self._session_factory() as db:
            return (
                db.query(McpServerRegistration.credential_id)
                .filter(
                    McpServerRegistration.id == server_id,
                    McpServerRegistration.owner_id == user_id,
                )
                .scalar()
            )

    def _change_sign_in(
        self, former: SignIn, sign_in: SignIn, *, server_id: str, user_id: str
    ) -> bool:
        credential_id = self._credential_of(server_id=server_id, user_id=user_id)
        return credential_id is not None and self._credential_service.replace_if(
            credential_id=credential_id,
            user_id=user_id,
            expected_kind=mcp_sign_in.KIND,
            unchanged=lambda kept: SignIn(**kept) == former,
            payload=asdict(sign_in),
        )

    def _sign_in(self, *, server_id: str, user_id: str) -> SignIn | None:
        """The sign-in that an owner's registration keeps now."""
        credential_id = self._credential_of(server_id=server_id, user_id=user_id)
        if credential_id is None:
            return None
        try:
            payload = self._credential_service.resolve(
                credential_id=credential_id,
                user_id=user_id,
                expected_kind=mcp_sign_in.KIND,
            )
        except CredentialResolutionError:
            return None
        return SignIn(**payload)

    def _kept_sign_in(self, *, server_id: str, user_id: str) -> SignIn | None:
        """The sign-in that a registration keeps, where it has one that can be read."""
        try:
            return self._sign_in(server_id=server_id, user_id=user_id)
        except CredentialConfigurationError:
            return None

    def end_sign_in(self, former: SignIn | None, user_id: str) -> bool:
        """End a sign-in that is not kept, or no longer, at its service too; says whether it did.
        Google, for one, ends with it every other that the same client was given for the account,
        so it is left where the owner has another with that client, or where that is not known:
        nobody has its tokens any more."""
        if former is None:
            return False
        try:
            others = self._credential_service.resolve_all(
                user_id=user_id, expected_kind=mcp_sign_in.KIND
            )
        except (CredentialConfigurationError, SQLAlchemyError) as exc:
            logger.warning("A sign-in is left at its service (%s).", type(exc).__name__)
            return False
        for other in map(lambda kept: SignIn(**kept), others):
            if not other.ended and (other.issuer, other.client_id) == (
                former.issuer,
                former.client_id,
            ):
                return False
        return asyncio.run(mcp_sign_in.revoke(former, user_id))

    @staticmethod
    def _sign_in_registration(
        db: Any, *, server_id: str, user_id: str, lock: bool = False
    ) -> McpServerRegistration:
        """The owner's registration, if it is one to sign in to: it has no token, and its server
        is not AWS's, which takes a role."""
        row = McpRegistrationService._owned_registration(
            db, server_id=server_id, user_id=user_id, lock=lock
        )
        if row.auth_type != "none" or aws_account_access.is_aws_server(row.url):
            raise SignInRefused("has_access")
        return row

    def sign_in_status(self, *, server_id: str, user_id: str) -> dict[str, Any]:
        """Whether the owner is signed in to a server, where, and what agents may do there."""
        with self._session_factory() as db:
            self._sign_in_registration(db, server_id=server_id, user_id=user_id)
        kept = self._kept_sign_in(server_id=server_id, user_id=user_id)
        if kept is None:
            return {"signed_in": False, "ended": False, "issuer": None, "scopes": []}
        return kept.status()

    def sign_in_server(
        self, *, server_id: str, user_id: str, is_protected_key: bool = False
    ) -> str:
        """The address of a server to which this caller may sign its owner in."""
        with self._session_factory() as db:
            row = self._sign_in_registration(db, server_id=server_id, user_id=user_id)
            self._assert_registration_changeable(
                db, row, is_protected_key=is_protected_key
            )
            return row.url

    def keep_sign_in(
        self,
        *,
        server_id: str,
        user_id: str,
        sign_in: SignIn | None,
        is_protected_key: bool = False,
    ) -> bool:
        """Keep the owner's sign-in for the registration, or forget it (None). The former ends at
        its service too; says whether it did."""
        former = self._kept_sign_in(server_id=server_id, user_id=user_id)
        self._keep_access(
            self._sign_in_registration,
            server_id=server_id,
            user_id=user_id,
            kind=mcp_sign_in.KIND,
            payload=None if sign_in is None else asdict(sign_in),
            is_protected_key=is_protected_key,
        )
        return self.end_sign_in(former, user_id)

    async def discover_tools(
        self,
        *,
        user_id: str,
        server_id: str,
        cursor: str | None = None,
        reserved_provider_names: Iterable[str] = (),
    ) -> McpToolDiscoveryPage:
        """Discover one MCP tools/list page for an owned registration."""

        with self._session_factory() as db:
            registration = self._owned_registration(
                db,
                server_id=server_id,
                user_id=user_id,
                require_enabled=True,
            )

            url = registration.url
            timeout_seconds = registration.timeout_seconds
            stable_server_id = registration.id
            provider_namespace = registration.name
            owner_id = registration.owner_id
            auth_type = registration.auth_type
            credential_id = registration.credential_id

        refused: list[str] = []
        try:
            with refused_responses() as refused:
                async with self._remote_client_context(
                    url=url,
                    timeout_seconds=timeout_seconds,
                    owner_id=owner_id,
                    auth_type=auth_type,
                    credential_id=credential_id,
                    server_id=stable_server_id,
                ) as client:
                    result = await client.list_tools(cursor=cursor)
        except HTTPException:
            raise
        except Exception as exc:
            raise _not_listed(refused[0] if refused else type(exc).__name__) from exc

        return _usable(
            adapt_mcp_list_tools_result,
            stable_server_id,
            result,
            provider_namespace=provider_namespace,
            reserved_provider_names=reserved_provider_names,
        )

    async def _discover_all_tools(
        self,
        *,
        url: str,
        timeout_seconds: float,
        server_id: str,
        provider_namespace: str,
        reserved_provider_names: Iterable[str],
        owner_id: str,
        auth_type: str,
        credential_id: str | None,
    ) -> tuple[McpDiscoveredTool, ...]:
        raw_tools: list[Tool] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        room = max_tool_list_bytes()
        refused: list[str] = []
        # Raised after the connection is closed: the client's task group would wrap it.
        fault: str | None = None

        try:
            with refused_responses() as refused:
                async with self._remote_client_context(
                    url=url,
                    timeout_seconds=timeout_seconds,
                    owner_id=owner_id,
                    auth_type=auth_type,
                    credential_id=credential_id,
                    server_id=server_id,
                ) as client:
                    for _ in range(MAX_TOOL_PAGES):
                        result = await client.list_tools(cursor=cursor)
                        room -= sum(
                            len(tool.model_dump_json(by_alias=True).encode())
                            for tool in result.tools
                        )
                        if room < 0:
                            fault = (
                                "Remote MCP server lists more tools than the "
                                "platform accepts"
                            )
                            break
                        raw_tools.extend(result.tools)

                        next_cursor = result.next_cursor

                        if next_cursor is None:
                            break

                        if next_cursor in seen_cursors:
                            fault = (
                                "Remote MCP server returned a repeated "
                                "pagination cursor"
                            )
                            break

                        seen_cursors.add(next_cursor)
                        cursor = next_cursor
                    else:
                        fault = (
                            "Remote MCP tool discovery exceeded pagination "
                            "safety limit"
                        )
        except HTTPException:
            raise
        except Exception as exc:
            raise _not_listed(refused[0] if refused else type(exc).__name__) from exc

        if fault is not None:
            raise HTTPException(status_code=502, detail=fault)

        return _usable(
            adapt_mcp_tools,
            server_id,
            raw_tools,
            provider_namespace=provider_namespace,
            reserved_provider_names=reserved_provider_names,
        )

    def build_runtime_executors(
        self,
        *,
        assistant_id: str,
    ) -> list[McpToolExecutor]:
        """Rebuild ephemeral MCP executors from durable attachment state."""

        with self._session_factory() as db:
            assistant = (
                db.query(Assistant)
                .filter(
                    Assistant.id == assistant_id,
                    Assistant.deleted_at.is_(None),
                )
                .first()
            )

            if assistant is None:
                raise RuntimeError(
                    "Cannot hydrate MCP runtime: assistant not found: "
                    f"{assistant_id}"
                )

            attachments = (
                db.query(AssistantMcpTool)
                .filter(
                    AssistantMcpTool.assistant_id == assistant_id,
                    AssistantMcpTool.enabled.is_(True),
                )
                .order_by(
                    AssistantMcpTool.created_at,
                    AssistantMcpTool.id,
                )
                .all()
            )

            if not attachments:
                return []

            tool_configs_by_name: dict[str, Any] = {}

            for tool_config in list(assistant.tool_configs or []):
                name = function_tool_name(tool_config)

                if name is not None:
                    tool_configs_by_name[name] = tool_config

            executors: list[McpToolExecutor] = []

            for attachment in attachments:
                registration = (
                    db.query(McpServerRegistration)
                    .filter(McpServerRegistration.id == attachment.registration_id)
                    .first()
                )

                if registration is None:
                    raise RuntimeError(
                        "Cannot hydrate MCP runtime: registration "
                        f"{attachment.registration_id} is missing"
                    )

                # Its tools are not offered either (mcp_tool_config.disabled_mcp_tool_names):
                # a Run of the Assistant goes on without them.
                if not registration.enabled:
                    continue

                function_tool = tool_configs_by_name.get(attachment.provider_name)

                if function_tool is None:
                    raise RuntimeError(
                        "Cannot hydrate MCP runtime: attached provider alias "
                        f"{attachment.provider_name!r} has no model-facing "
                        "tool definition"
                    )

                definition = ToolDefinition.from_function_tool(function_tool)

                discovered_tool = McpDiscoveredTool(
                    server_id=registration.id,
                    remote_name=attachment.remote_name,
                    canonical_id=attachment.canonical_id,
                    provider_name=attachment.provider_name,
                    definition=definition,
                )

                url = registration.url
                timeout_seconds = registration.timeout_seconds
                owner_id = registration.owner_id
                auth_type = registration.auth_type
                credential_id = registration.credential_id
                server_id = registration.id
                service = self

                def runtime_client_factory(
                    *,
                    _url=url,
                    _timeout=timeout_seconds,
                    _owner_id=owner_id,
                    _auth_type=auth_type,
                    _credential_id=credential_id,
                    _server_id=server_id,
                    _service=service,
                ):
                    return _service._remote_client_context(
                        url=_url,
                        timeout_seconds=_timeout,
                        owner_id=_owner_id,
                        auth_type=_auth_type,
                        credential_id=_credential_id,
                        server_id=_server_id,
                    )

                executors.append(
                    McpToolExecutor(
                        discovered_tool,
                        runtime_client_factory,
                        server_name=registration.name,
                    )
                )

            return executors

    async def attach_tools(
        self,
        *,
        assistant_id: str,
        attachment: validator.AssistantMcpToolsAttach,
        user_id: str,
        is_protected_key: bool = False,
        _retry_on_integrity: bool = True,
    ) -> list[validator.AssistantMcpToolRead]:
        """Attach selected remote MCP tools and inject function definitions."""

        requested_names = tuple(attachment.tools)

        with self._session_factory() as db:
            assistant = self._owned_assistant(
                db,
                assistant_id=assistant_id,
                user_id=user_id,
                is_protected_key=is_protected_key,
            )

            registration = self._owned_registration(
                db,
                server_id=attachment.server_id,
                user_id=user_id,
                require_enabled=True,
            )

            current_tools = deepcopy(list(assistant.tool_configs or []))

            existing_rows = (
                db.query(AssistantMcpTool)
                .filter(AssistantMcpTool.assistant_id == assistant_id)
                .all()
            )

            selected_existing_aliases = {
                row.provider_name
                for row in existing_rows
                if (
                    row.registration_id == registration.id
                    and row.remote_name in requested_names
                )
            }

            reserved_names = {
                name
                for tool in current_tools
                if (name := function_tool_name(tool)) is not None
            }

            # Do not force an already-attached tool to hash itself merely
            # because its own provider alias is currently reserved.
            reserved_names -= selected_existing_aliases

            registration_url = registration.url
            timeout_seconds = registration.timeout_seconds
            stable_server_id = registration.id
            provider_namespace = registration.name
            registration_owner_id = registration.owner_id
            registration_auth_type = registration.auth_type
            registration_credential_id = registration.credential_id

        discovered = await self._discover_all_tools(
            url=registration_url,
            timeout_seconds=timeout_seconds,
            server_id=stable_server_id,
            provider_namespace=provider_namespace,
            reserved_provider_names=reserved_names,
            owner_id=registration_owner_id,
            auth_type=registration_auth_type,
            credential_id=registration_credential_id,
        )

        discovered_by_remote = {tool.remote_name: tool for tool in discovered}

        missing = [name for name in requested_names if name not in discovered_by_remote]

        if missing:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Requested MCP tools were not advertised by the server: "
                    + ", ".join(missing)
                ),
            )

        try:
            with self._session_factory() as db:
                registration = self._owned_registration(
                    db,
                    server_id=attachment.server_id,
                    user_id=user_id,
                    require_enabled=True,
                    lock=True,
                )

                assistant = self._owned_assistant(
                    db,
                    assistant_id=assistant_id,
                    user_id=user_id,
                    is_protected_key=is_protected_key,
                )

                rows = (
                    db.query(AssistantMcpTool)
                    .filter(AssistantMcpTool.assistant_id == assistant_id)
                    .all()
                )

                by_identity = {
                    (
                        row.registration_id,
                        row.remote_name,
                    ): row
                    for row in rows
                }

                current_tools = deepcopy(list(assistant.tool_configs or []))

                current_names = {
                    name
                    for tool in current_tools
                    if (name := function_tool_name(tool)) is not None
                }

                for remote_name in requested_names:
                    discovered_tool = discovered_by_remote[remote_name]

                    key = (
                        registration.id,
                        remote_name,
                    )

                    row = by_identity.get(key)

                    if row is None:
                        provider_name = discovered_tool.provider_name

                        if provider_name in current_names:
                            raise HTTPException(
                                status_code=409,
                                detail=(
                                    "Assistant tools changed concurrently; "
                                    "retry the MCP attachment"
                                ),
                            )

                        row = AssistantMcpTool(
                            id=(
                                UtilsInterface.IdentifierService.generate_prefixed_id(
                                    "mcptool"
                                )
                            ),
                            assistant_id=assistant_id,
                            registration_id=registration.id,
                            remote_name=remote_name,
                            canonical_id=discovered_tool.canonical_id,
                            provider_name=provider_name,
                            enabled=True,
                        )

                        db.add(row)
                        by_identity[key] = row
                    else:
                        provider_name = row.provider_name
                        row.canonical_id = discovered_tool.canonical_id
                        row.enabled = True

                    function_tool = discovered_tool.definition.to_function_tool()

                    # Existing attachments retain their durable provider alias,
                    # even if discovery metadata is refreshed.
                    function_tool["function"]["name"] = provider_name

                    current_tools = upsert_function_tool(
                        current_tools,
                        function_tool,
                    )

                    current_names.add(provider_name)

                assistant.tool_configs = current_tools

                db.commit()

                selected_rows = (
                    db.query(AssistantMcpTool)
                    .filter(
                        AssistantMcpTool.assistant_id == assistant_id,
                        AssistantMcpTool.registration_id == registration.id,
                        AssistantMcpTool.remote_name.in_(requested_names),
                    )
                    .all()
                )

                reads_by_remote = {
                    row.remote_name: self._attachment_read(row) for row in selected_rows
                }

                result = [reads_by_remote[name] for name in requested_names]

        except IntegrityError as exc:
            if _retry_on_integrity:
                return await self.attach_tools(
                    assistant_id=assistant_id,
                    attachment=attachment,
                    user_id=user_id,
                    is_protected_key=is_protected_key,
                    _retry_on_integrity=False,
                )

            raise HTTPException(
                status_code=409,
                detail=("Concurrent MCP attachment conflict; retry the request"),
            ) from exc

        self._invalidate_assistant_cache(assistant_id)

        return result

    def detach_tools(
        self,
        *,
        assistant_id: str,
        attachment: validator.AssistantMcpToolsDetach,
        user_id: str,
        is_protected_key: bool = False,
    ) -> None:
        """Detach selected MCP tools; already-detached tools are a no-op."""

        requested_names = tuple(attachment.tools)

        with self._session_factory() as db:
            registration = self._owned_registration(
                db,
                server_id=attachment.server_id,
                user_id=user_id,
                lock=True,
            )

            assistant = self._owned_assistant(
                db,
                assistant_id=assistant_id,
                user_id=user_id,
                is_protected_key=is_protected_key,
            )

            rows = (
                db.query(AssistantMcpTool)
                .filter(
                    AssistantMcpTool.assistant_id == assistant_id,
                    AssistantMcpTool.registration_id == registration.id,
                    AssistantMcpTool.remote_name.in_(requested_names),
                )
                .all()
            )

            provider_names = {row.provider_name for row in rows}

            if provider_names:
                assistant.tool_configs = remove_function_tools(
                    list(assistant.tool_configs or []),
                    provider_names,
                )

                for row in rows:
                    db.delete(row)

                db.commit()

        if provider_names:
            self._invalidate_assistant_cache(assistant_id)

    def list_assistant_tools(
        self,
        *,
        assistant_id: str,
        user_id: str,
        is_protected_key: bool = False,
    ) -> list[validator.AssistantMcpToolRead]:
        """List durable MCP attachments for an owned assistant."""

        with self._session_factory() as db:
            self._owned_assistant(
                db,
                assistant_id=assistant_id,
                user_id=user_id,
                is_protected_key=is_protected_key,
            )

            rows = (
                db.query(AssistantMcpTool)
                .filter(AssistantMcpTool.assistant_id == assistant_id)
                .order_by(
                    AssistantMcpTool.created_at,
                    AssistantMcpTool.id,
                )
                .all()
            )

            return [self._attachment_read(row) for row in rows]


__all__ = ["McpRegistrationService"]
