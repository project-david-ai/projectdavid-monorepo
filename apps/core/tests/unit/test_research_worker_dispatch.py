import asyncio
from unittest.mock import AsyncMock, Mock

from src.api.entities_api.orchestration.mixins.tool_routing_mixin import (
    ToolRoutingMixin,
)


def test_worker_cannot_overwrite_shared_scratchpad():
    router = ToolRoutingMixin()
    router._research_output_role = "worker"
    router._batfish_owner_user_id = "owner"
    router._native_exec = Mock()
    router._native_exec.assert_execution_active = AsyncMock()
    router._native_exec.submit_tool_output = AsyncMock()
    router._native_exec.research_control = AsyncMock()
    router._resolve_allowed_platform_tool_names = AsyncMock(
        return_value=frozenset({"read_scratchpad", "append_scratchpad"})
    )
    router.handle_update_scratchpad = Mock(
        side_effect=AssertionError("Unauthorized scratchpad mutation")
    )
    router.set_function_call_state(
        [
            {
                "name": "update_scratchpad",
                "arguments": {"content": "Unauthorized replacement"},
                "id": "call_forbidden",
            }
        ]
    )

    async def execute():
        return [
            chunk
            async for chunk in router.process_tool_calls(
                thread_id="thread_test",
                run_id="run_test",
                assistant_id="asst_test",
            )
        ]

    asyncio.run(execute())

    router.handle_update_scratchpad.assert_not_called()
    router._native_exec.research_control.assert_not_awaited()
    router._native_exec.submit_tool_output.assert_awaited_once()
    assert router._native_exec.submit_tool_output.call_args.kwargs["is_error"]
