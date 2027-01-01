# src/api/entities_api/orchestration/mcp_tool_executor.py
"""Execute discovered MCP tools through Project David's Tool ABI.

The MCP adapter preserves rich protocol results inside ToolResultEnvelope while
also providing the legacy string projection required by Core's current durable
tool-output persistence path.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from copy import deepcopy
from typing import Any, AsyncContextManager

from mcp import MCPError
from mcp.types import MISSING_REQUIRED_CLIENT_CAPABILITY, CallToolResult, TextContent

from src.api.entities_api.services.aws_account_access import AwsAccessRefused
from src.api.entities_api.services.mcp_sign_in import SignInRefused
from src.api.entities_api.utilities.content_free_log import (
    is_content_free,
    loggable,
    name_origins,
)

from .mcp_outbound_transport import (
    SESSION_ENDED,
    McpNotOpened,
    McpSessionEnded,
    refused_responses,
)
from .mcp_remote_client import RemoteMcpClient
from .mcp_tool_discovery import McpDiscoveredTool
from .tool_abi import ToolCallEnvelope, ToolResultEnvelope

LOG = logging.getLogger(__name__)
LOG.addFilter(name_origins)

#: Google's servers, for one, ask the person before a mail is sent or a file is shared. A Run has
#: no way to pass such a question on, which Core says in every request: the server then refuses.
WANTS_APPROVAL = (
    "The MCP server does this only after a person has approved it, and an agent cannot ask for "
    "that. Nothing was done. The person can do it at the service itself"
)


def wants_approval(exc: BaseException) -> bool:
    """Whether a server refused a call because it first has to ask the person ("elicitation")."""
    if (
        not isinstance(exc, MCPError)
        or exc.code != MISSING_REQUIRED_CLIENT_CAPABILITY
        or not isinstance(exc.data, dict)
    ):
        return False
    return "elicitation" in (exc.data.get("requiredCapabilities") or ())


class McpToolExecutor:
    """Execute one discovered MCP tool using a fresh remote client session."""

    def __init__(
        self,
        tool: McpDiscoveredTool,
        client_factory: Callable[[], AsyncContextManager[RemoteMcpClient]],
        *,
        server_name: str | None = None,
    ) -> None:
        self._tool = tool
        self._client_factory = client_factory
        self._server_name = server_name

    @property
    def tool(self) -> McpDiscoveredTool:
        return self._tool

    @property
    def provider_name(self) -> str:
        return self._tool.provider_name

    @property
    def server_id(self) -> str:
        """Durable MCP registration identity for this tool."""
        return self._tool.server_id

    @property
    def server_name(self) -> str:
        """The name that the owner gave the server, or its identity when none is known."""
        return self._server_name or self.server_id

    def client_context(self) -> AsyncContextManager[RemoteMcpClient]:
        """Create the registered remote-client context for runtime ownership."""
        return self._client_factory()

    @staticmethod
    def _is_timeout_error(exc: BaseException) -> bool:
        """Recognise timeout failures across SDK/transport exception wrappers."""

        current: BaseException | None = exc
        seen: set[int] = set()

        while current is not None and id(current) not in seen:
            seen.add(id(current))

            name = type(current).__name__.lower()

            if isinstance(current, TimeoutError) or "timeout" in name:
                return True

            current = (
                current.__cause__
                if current.__cause__ is not None
                else current.__context__
            )

        return False

    @staticmethod
    def _serialize_content_blocks(
        result: CallToolResult,
    ) -> tuple[dict[str, Any], ...]:
        """Convert MCP SDK content models into transport-neutral dictionaries."""

        return tuple(
            block.model_dump(
                mode="json",
                by_alias=True,
                exclude_none=True,
            )
            for block in result.content
        )

    @classmethod
    def _legacy_content(
        cls,
        result: CallToolResult,
        content_blocks: tuple[dict[str, Any], ...],
    ) -> str:
        """Produce the string projection consumed by today's persistence path."""

        text_parts = [
            block.text for block in result.content if isinstance(block, TextContent)
        ]

        if text_parts:
            return "\n".join(text_parts)

        if result.structured_content is not None:
            return json.dumps(
                result.structured_content,
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )

        if content_blocks:
            return json.dumps(
                content_blocks,
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )

        return ""

    @classmethod
    def _adapt_result(
        cls,
        result: CallToolResult,
    ) -> ToolResultEnvelope:
        """Preserve the rich MCP result while retaining legacy compatibility."""

        content_blocks = cls._serialize_content_blocks(result)

        metadata: dict[str, Any] = {}

        if result.meta is not None:
            metadata["mcp_meta"] = deepcopy(result.meta)

        if result.result_type is not None:
            metadata["mcp_result_type"] = result.result_type

        return ToolResultEnvelope(
            content=cls._legacy_content(result, content_blocks),
            structured_content=deepcopy(result.structured_content),
            content_blocks=content_blocks,
            metadata=metadata,
            is_error=result.is_error,
        )

    @staticmethod
    def _own_refusal(exc: BaseException) -> str | None:
        """What the platform itself says of *exc*, in its causes or its group: the owner's AWS
        role or sign-in, a session that is over or did not open, or a question to the person that
        no Run can pass on."""
        seen: set[int] = set()
        stack = [exc]
        while stack:
            current = stack.pop()
            if current is None or id(current) in seen:
                continue
            seen.add(id(current))
            if wants_approval(current):
                return WANTS_APPROVAL
            if isinstance(
                current,
                (AwsAccessRefused, SignInRefused, McpNotOpened, McpSessionEnded),
            ):
                return str(current)
            stack += [current.__cause__, current.__context__]
            stack += list(getattr(current, "exceptions", ()))
        return None

    def failure_result(
        self,
        exc: Exception,
    ) -> ToolResultEnvelope:
        """Map an MCP transport/protocol failure onto the tool ABI.

        The result names the failure by its class only: the text of the exception can carry
        the host and the credentials of the server it talked to (INV-ARC-03). It goes to the
        log, without the address beyond its origin (INV-TOL-06), unless the log is to hold
        nothing of the call (spec 016, INV-COD-10).
        """

        reason = self._own_refusal(exc)
        if reason is not None:
            return self.refused_result(reason)

        # The MCP SDK's tasks hand on what broke a connection in a group, whose name says nothing.
        while isinstance(exc, ExceptionGroup) and len(exc.exceptions) == 1:
            exc = exc.exceptions[0]
        logged = not is_content_free()
        LOG.error(
            "MCP tool '%s' failed: %s",
            self.provider_name,
            loggable(exc),
            exc_info=exc if logged else None,
        )

        if self._is_timeout_error(exc):
            return ToolResultEnvelope(
                content=(f"ERROR: MCP tool '{self.provider_name}' timed out"),
                metadata={
                    "mcp_timeout": True,
                    "exception_type": type(exc).__name__,
                },
                is_error=True,
            )

        return ToolResultEnvelope(
            content=(
                f"ERROR: MCP tool '{self.provider_name}' failed: {type(exc).__name__}."
                + (" The details are in the server log." if logged else "")
            ),
            is_error=True,
        )

    async def execute_connected(
        self,
        client: RemoteMcpClient,
        call: ToolCallEnvelope,
        *,
        progress_callback: Any | None = None,
    ) -> ToolResultEnvelope:
        """Execute through an already-active Project David-owned MCP session. A failure is a
        result, but for the end of the session, which its owner has to know."""

        if call.name != self.provider_name:
            raise ValueError(
                "MCP executor received a call for a different provider alias"
            )

        with refused_responses() as refused:
            try:
                result = await client.call_tool(
                    self._tool.remote_name,
                    dict(call.arguments),
                    progress_callback=progress_callback,
                )
            except Exception as exc:  # noqa: BLE001
                if SESSION_ENDED in refused:
                    raise McpSessionEnded(SESSION_ENDED) from exc
                if refused:
                    return self.refused_result(refused[0])
                return self.failure_result(exc)

        return self._adapt_result(result)

    def refused_result(self, reason: str) -> ToolResultEnvelope:
        """What the model is told of a response that was not read to its end: none of it."""
        LOG.warning("MCP tool '%s': %s", self.provider_name, reason)
        return ToolResultEnvelope(
            content=f"ERROR: MCP tool '{self.provider_name}' failed: {reason}.",
            is_error=True,
        )

    async def execute(
        self,
        call: ToolCallEnvelope,
        *,
        progress_callback: Any | None = None,
    ) -> ToolResultEnvelope:
        """Execute using a short-lived MCP session.

        This remains the standalone/backwards-compatible execution path.
        Runtime orchestration may instead provide a run-affine connected client
        through ``execute_connected``.
        """

        if call.name != self.provider_name:
            raise ValueError(
                "MCP executor received a call for a different provider alias"
            )

        with refused_responses() as refused:
            try:
                async with self.client_context() as client:
                    return await self.execute_connected(
                        client,
                        call,
                        progress_callback=progress_callback,
                    )
            except Exception as exc:  # noqa: BLE001
                if refused:
                    return self.refused_result(refused[0])
                return self.failure_result(exc)


__all__ = ["McpToolExecutor"]
