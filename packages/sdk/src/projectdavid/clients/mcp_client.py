"""Client for Project David MCP registration and assistant tool management."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime
from typing import Any, Optional, overload

import httpx
from projectdavid_common import ValidationInterface
from projectdavid_common.schemas.mcp_schemas import McpServerAuth
from pydantic import BaseModel, ConfigDict

from projectdavid.clients.base_client import BaseAPIClient, loggable

validator = ValidationInterface()
logging_utility = logging.getLogger(__name__)


_MAX_DISCOVERY_PAGES = 100


class McpDiscoveredTool(BaseModel):
    """One tool advertised by a registered MCP server."""

    model_config = ConfigDict(frozen=True)

    server_id: str
    remote_name: str
    canonical_id: str
    provider_name: str
    definition: dict[str, Any]

    @property
    def name(self) -> str:
        """Human-facing MCP tool name."""
        return self.remote_name

    @property
    def description(self) -> str | None:
        """Function description advertised by the MCP server, when present."""
        function = self.definition.get("function")

        if not isinstance(function, dict):
            return None

        description = function.get("description")

        return description if isinstance(description, str) else None


class McpToolDiscoveryPage(BaseModel):
    """Typed representation of one Core MCP discovery page."""

    model_config = ConfigDict(frozen=True)

    tools: list[McpDiscoveredTool]
    next_cursor: str | None = None


class McpSignInServer(BaseModel):
    """An MCP server to which owners sign in with the deployment's own client, and the rights
    that they may be asked for there."""

    model_config = ConfigDict(frozen=True)

    url: str
    scopes: list[str]


class McpSignInStart(BaseModel):
    """The address that the owner opens in their browser, and until when it can be used."""

    model_config = ConfigDict(frozen=True)

    authorization_url: str
    expires_at: datetime


class McpSignIn(BaseModel):
    """The owner's sign-in to an MCP server: at which service, and with which rights.

    ``ended`` says that there was one, and that the owner has to sign in again.
    """

    model_config = ConfigDict(frozen=True)

    signed_in: bool
    ended: bool
    issuer: str | None = None
    scopes: list[str] = []
    server_id: str | None = None


class McpToolCollection(Sequence[McpDiscoveredTool]):
    """Read-only ergonomic view over discovered MCP tools."""

    def __init__(
        self,
        tools: Sequence[McpDiscoveredTool] = (),
    ) -> None:
        self._tools = tuple(tools)

    def __len__(self) -> int:
        return len(self._tools)

    @overload
    def __getitem__(self, index: int) -> McpDiscoveredTool: ...

    @overload
    def __getitem__(
        self,
        index: slice,
    ) -> tuple[McpDiscoveredTool, ...]: ...

    def __getitem__(
        self,
        index: int | slice,
    ) -> McpDiscoveredTool | tuple[McpDiscoveredTool, ...]:
        return self._tools[index]

    def get(
        self,
        name: str,
    ) -> McpDiscoveredTool | None:
        """Return one discovered tool by remote name."""
        for tool in self._tools:
            if tool.remote_name == name:
                return tool

        return None

    def select(
        self,
        *names: str,
    ) -> "McpToolCollection":
        """Select named tools while preserving original discovery order."""
        available = {tool.remote_name for tool in self._tools}

        missing: list[str] = []
        seen_missing: set[str] = set()

        for name in names:
            if name not in available and name not in seen_missing:
                missing.append(name)
                seen_missing.add(name)

        if missing:
            raise ValueError("Unknown MCP tools: " + ", ".join(missing))

        requested = set(names)

        return McpToolCollection(
            [tool for tool in self._tools if tool.remote_name in requested]
        )

    def names(self) -> list[str]:
        return [tool.remote_name for tool in self._tools]

    def definitions(self) -> list[dict[str, Any]]:
        return [deepcopy(tool.definition) for tool in self._tools]

    def canonical_ids(self) -> list[str]:
        return [tool.canonical_id for tool in self._tools]


class McpClient(BaseAPIClient):
    """Manage MCP servers and their assistant tool attachments through Core."""

    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None):
        super().__init__(base_url=base_url, api_key=api_key)
        logging_utility.info(
            "McpClient initialized with base_url: %s",
            self.base_url,
        )

    @staticmethod
    def _registration_create_payload(
        request: validator.McpServerRegistrationCreate,
    ) -> dict[str, Any]:
        """
        Serialize an MCP registration request at the outbound HTTP boundary.

        Pydantic SecretStr values remain protected everywhere else. The raw
        bearer token is unwrapped only here because Core must receive it once
        in order to create the encrypted registration credential.
        """
        payload = request.model_dump(
            mode="json",
            exclude={"auth"},
        )

        auth_payload = request.auth.model_dump(
            mode="json",
            exclude={"token"},
            exclude_none=True,
        )

        if request.auth.type != "none":
            if request.auth.token is not None:
                auth_payload["token"] = request.auth.token.get_secret_value()

            payload["auth"] = auth_payload

        return payload

    def create_server(
        self,
        *,
        name: str,
        url: str,
        auth: McpServerAuth | None = None,
        bearer_token: str | None = None,
        transport: str = "streamable_http",
        timeout_seconds: float = 30.0,
    ) -> validator.McpServerRegistrationRead:
        """
        Register a user-owned remote MCP server.

        Authentication is bound to the registration. Discovery, attachment,
        and execution therefore do not require the credential again.
        """
        if auth is not None and bearer_token is not None:
            raise ValueError("Provide either auth or bearer_token, not both.")

        if bearer_token is not None:
            auth = McpServerAuth(
                type="bearer",
                token=bearer_token,
            )

        if auth is None:
            auth = McpServerAuth()

        try:
            request = validator.McpServerRegistrationCreate(
                name=name,
                url=url,
                auth=auth,
                transport=transport,
                timeout_seconds=timeout_seconds,
            )

            payload = self._registration_create_payload(request)

            response = self.client.post(
                "/v1/mcp/servers",
                json=payload,
            )
            response.raise_for_status()

            return validator.McpServerRegistrationRead.model_validate(response.json())

        except httpx.HTTPStatusError as exc:
            # Do not log response bodies on the credential-bearing
            # registration path. An upstream implementation could reflect
            # request material in an error response.
            logging_utility.error(
                "HTTP %d while creating MCP server",
                exc.response.status_code,
            )
            raise

        except Exception as exc:
            logging_utility.error(
                "Unexpected error creating MCP server: %s", loggable(exc)
            )
            raise

    def list_servers(self) -> list[validator.McpServerRegistrationRead]:
        """List the authenticated user's MCP server registrations."""
        try:
            response = self.client.get("/v1/mcp/servers")
            response.raise_for_status()
            return [
                validator.McpServerRegistrationRead.model_validate(registration)
                for registration in response.json()
            ]
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while listing MCP servers: %s",
                exc.response.status_code,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error listing MCP servers: %s", loggable(exc)
            )
            raise

    def retrieve_server(
        self,
        server_id: str,
    ) -> validator.McpServerRegistrationRead:
        """Retrieve one MCP server registration."""
        try:
            response = self.client.get(f"/v1/mcp/servers/{server_id}")
            response.raise_for_status()
            return validator.McpServerRegistrationRead.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while retrieving MCP server %s: %s",
                exc.response.status_code,
                server_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error retrieving MCP server %s: %s",
                server_id,
                loggable(exc),
            )
            raise

    def update_server(
        self,
        server_id: str,
        *,
        name: str | None = None,
        timeout_seconds: float | None = None,
        enabled: bool | None = None,
    ) -> validator.McpServerRegistrationRead:
        """Update the mutable fields of an MCP server registration."""
        try:
            payload = validator.McpServerRegistrationUpdate(
                name=name,
                timeout_seconds=timeout_seconds,
                enabled=enabled,
            ).model_dump(exclude_none=True, exclude_unset=True)
            response = self.client.patch(
                f"/v1/mcp/servers/{server_id}",
                json=payload,
            )
            response.raise_for_status()
            return validator.McpServerRegistrationRead.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while updating MCP server %s: %s",
                exc.response.status_code,
                server_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error updating MCP server %s: %s",
                server_id,
                loggable(exc),
            )
            raise

    def rotate_server_credential(
        self,
        server_id: str,
        *,
        bearer_token: str,
    ) -> validator.McpServerRegistrationRead:
        """Replace a registered MCP server's bearer credential in place."""
        if not isinstance(bearer_token, str) or not bearer_token.strip():
            raise ValueError("A non-empty bearer token is required.")

        auth = McpServerAuth(
            type="bearer",
            token=bearer_token,
        )

        try:
            response = self.client.put(
                f"/v1/mcp/servers/{server_id}/credential",
                json={
                    "type": "bearer",
                    "token": auth.token.get_secret_value(),
                },
            )
            response.raise_for_status()

            return validator.McpServerRegistrationRead.model_validate(response.json())

        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while rotating MCP server credential",
                exc.response.status_code,
            )
            raise

    def _sign_in(self, doing: str, method: str, path: str, **body: Any) -> Any:
        """One request about a sign-in. What is sent and answered can open the owner's account,
        so a line about a failure says neither."""
        response = self.client.request(method, f"/v1/mcp{path}", json=body or None)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logging_utility.error("HTTP %d while %s", exc.response.status_code, doing)
            raise
        return response.json()

    def sign_in_servers(self) -> list[McpSignInServer]:
        """The MCP servers to which owners sign in with the deployment's own client."""
        servers = self._sign_in("listing MCP sign-ins", "GET", "/sign-in")
        return [McpSignInServer.model_validate(server) for server in servers]

    def retrieve_sign_in(
        self, server: str | validator.McpServerRegistrationRead
    ) -> McpSignIn:
        """Whether the owner is signed in to a server, where, and with which rights."""
        path = f"/servers/{self._resolve_server_id(server)}/sign-in"
        return McpSignIn.model_validate(
            self._sign_in("reading an MCP sign-in", "GET", path)
        )

    def start_sign_in(
        self,
        server: str | validator.McpServerRegistrationRead,
        *,
        redirect_uri: str,
        scopes: Sequence[str] | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
    ) -> McpSignInStart:
        """Begin the owner's sign-in to a server that they registered without a token.

        Open ``authorization_url`` in the owner's browser. It comes back to ``redirect_uri``, an
        HTTPS page or one of the owner's own computer, with what ``complete_sign_in`` takes.
        ``scopes`` asks for less than the server names. ``client_id`` and ``client_secret`` name
        a client that the owner made at the service.
        """
        asked = {
            "redirect_uri": redirect_uri,
            "scopes": None if scopes is None else list(scopes),
            "client_id": client_id,
            "client_secret": client_secret,
        }
        return McpSignInStart.model_validate(
            self._sign_in(
                "starting an MCP sign-in",
                "POST",
                f"/servers/{self._resolve_server_id(server)}/sign-in",
                **{name: value for name, value in asked.items() if value is not None},
            )
        )

    def complete_sign_in(
        self, *, code: str, state: str, iss: str | None = None
    ) -> McpSignIn:
        """Keep the sign-in that the owner's browser came back from.

        All three stand in the address to which it came; ``iss`` only where the service sends it.
        """
        brought = {"code": code, "state": state} | ({"iss": iss} if iss else {})
        return McpSignIn.model_validate(
            self._sign_in(
                "completing an MCP sign-in", "POST", "/sign-in/complete", **brought
            )
        )

    def sign_out(self, server: str | validator.McpServerRegistrationRead) -> bool:
        """Forget the owner's sign-in to a server; says whether its service ended it too."""
        path = f"/servers/{self._resolve_server_id(server)}/sign-in"
        return self._sign_in("ending an MCP sign-in", "DELETE", path)["revoked"]

    def delete_server(self, server_id: str) -> None:
        """Delete an MCP server registration."""
        try:
            response = self.client.delete(f"/v1/mcp/servers/{server_id}")
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while deleting MCP server %s: %s",
                exc.response.status_code,
                server_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error deleting MCP server %s: %s",
                server_id,
                loggable(exc),
            )
            raise

    @staticmethod
    def _resolve_server_id(
        server: str | validator.McpServerRegistrationRead,
    ) -> str:
        if isinstance(server, str):
            server_id = server.strip()

            if not server_id:
                raise ValueError("MCP server id cannot be empty.")

            return server_id

        if isinstance(
            server,
            validator.McpServerRegistrationRead,
        ):
            return server.id

        raise TypeError(
            "server must be an MCP server id or " "McpServerRegistrationRead"
        )

    def discover_tools_page(
        self,
        server: str | validator.McpServerRegistrationRead,
        *,
        cursor: str | None = None,
    ) -> McpToolDiscoveryPage:
        """Discover exactly one page of tools from a registered MCP server."""
        server_id = self._resolve_server_id(server)

        try:
            path = f"/v1/mcp/servers/{server_id}/tools"

            if cursor is None:
                response = self.client.get(path)
            else:
                response = self.client.get(
                    path,
                    params={"cursor": cursor},
                )

            response.raise_for_status()

            return McpToolDiscoveryPage.model_validate(response.json())

        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while discovering MCP tools for server %s: %s",
                exc.response.status_code,
                server_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error discovering MCP tools for server %s: %s",
                server_id,
                loggable(exc),
            )
            raise

    def discover_tools(
        self,
        server: str | validator.McpServerRegistrationRead,
    ) -> McpToolCollection:
        """Discover all tools, transparently following MCP pagination."""
        tools: list[McpDiscoveredTool] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()

        for _ in range(_MAX_DISCOVERY_PAGES):
            page = self.discover_tools_page(
                server,
                cursor=cursor,
            )

            tools.extend(page.tools)

            next_cursor = page.next_cursor

            if next_cursor is None:
                return McpToolCollection(tools)

            if next_cursor in seen_cursors:
                raise RuntimeError(
                    "MCP discovery returned a repeated pagination cursor."
                )

            seen_cursors.add(next_cursor)
            cursor = next_cursor

        raise RuntimeError(
            "MCP discovery exceeded the maximum pagination limit "
            f"({_MAX_DISCOVERY_PAGES} pages)."
        )

    def list_assistant_tools(
        self,
        assistant_id: str,
    ) -> list[validator.AssistantMcpToolRead]:
        """List MCP tools attached to an assistant."""
        try:
            response = self.client.get(f"/v1/assistants/{assistant_id}/mcp-tools")
            response.raise_for_status()
            return [
                validator.AssistantMcpToolRead.model_validate(tool)
                for tool in response.json()
            ]
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while listing MCP tools for assistant %s: %s",
                exc.response.status_code,
                assistant_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error listing MCP tools for assistant %s: %s",
                assistant_id,
                loggable(exc),
            )
            raise

    def attach_tools(
        self,
        assistant_id: str,
        *,
        tools: Sequence[McpDiscoveredTool],
    ) -> list[validator.AssistantMcpToolRead]:
        """Attach discovered MCP tools without repeating server provenance."""
        selected = list(tools)

        if not selected:
            raise ValueError("At least one discovered MCP tool is required.")

        if not all(isinstance(tool, McpDiscoveredTool) for tool in selected):
            raise TypeError("tools must contain McpDiscoveredTool instances.")

        server_ids = {tool.server_id for tool in selected}

        if len(server_ids) != 1:
            raise ValueError("All attached MCP tools must belong to the same server.")

        server_id = next(iter(server_ids))

        remote_names: list[str] = []
        seen_names: set[str] = set()

        for tool in selected:
            if tool.remote_name in seen_names:
                continue

            remote_names.append(tool.remote_name)
            seen_names.add(tool.remote_name)

        return self.attach_assistant_tools(
            assistant_id,
            server_id=server_id,
            tools=remote_names,
        )

    def attach_assistant_tools(
        self,
        assistant_id: str,
        *,
        server_id: str,
        tools: list[str],
    ) -> list[validator.AssistantMcpToolRead]:
        """Attach selected registered MCP tools to an assistant."""
        try:
            payload = validator.AssistantMcpToolsAttach(
                server_id=server_id,
                tools=tools,
            ).model_dump()
            response = self.client.post(
                f"/v1/assistants/{assistant_id}/mcp-tools",
                json=payload,
            )
            response.raise_for_status()
            return [
                validator.AssistantMcpToolRead.model_validate(tool)
                for tool in response.json()
            ]
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while attaching MCP tools to assistant %s: %s",
                exc.response.status_code,
                assistant_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error attaching MCP tools to assistant %s: %s",
                assistant_id,
                loggable(exc),
            )
            raise

    def detach_assistant_tools(
        self,
        assistant_id: str,
        *,
        server_id: str,
        tools: list[str],
    ) -> None:
        """Detach selected MCP tools from an assistant."""
        try:
            payload = validator.AssistantMcpToolsDetach(
                server_id=server_id,
                tools=tools,
            ).model_dump()
            response = self.client.request(
                "DELETE",
                f"/v1/assistants/{assistant_id}/mcp-tools",
                json=payload,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logging_utility.error(
                "HTTP %d while detaching MCP tools from assistant %s: %s",
                exc.response.status_code,
                assistant_id,
                exc.response.text,
            )
            raise
        except Exception as exc:
            logging_utility.error(
                "Unexpected error detaching MCP tools from assistant %s: %s",
                assistant_id,
                loggable(exc),
            )
            raise
