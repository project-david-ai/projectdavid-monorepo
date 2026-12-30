"""The message write routes run their database work off the event loop, which serves every
request and every stream of the process."""

from __future__ import annotations

import asyncio
import importlib
import threading
from types import SimpleNamespace

import pytest
from projectdavid_common import ValidationInterface

from src.api.entities_api.services.message_service import MessageService

# the package publishes each router object under the name of its module
messages_router = importlib.import_module(
    "src.api.entities_api.routers.messages_router"
)


STORED = SimpleNamespace(id="msg_1")


@pytest.mark.parametrize(
    "route, method, answer",
    [
        ("create_message", "create_message", STORED),
        ("submit_tool_response", "submit_tool_output", (STORED, True)),
        ("save_assistant_message", "save_assistant_message_chunk", None),
    ],
)
def test_a_write_that_waits_holds_up_no_other_request(
    monkeypatch, route, method, answer
):
    released = threading.Event()

    def waits_for_a_lock(self, *args, **kwargs):
        assert released.wait(timeout=5), "the event loop did not go on"
        return answer

    async def no_push(redis, message):
        return None

    monkeypatch.setattr(MessageService, method, waits_for_a_lock)
    monkeypatch.setattr(messages_router, "_push_to_redis", no_push)
    body = ValidationInterface.MessageCreate(
        thread_id="thread_1", assistant_id="asst_1", role="user", content="hello"
    )

    async def both():
        write = asyncio.create_task(
            getattr(messages_router, route)(
                body,
                redis=None,
                auth_key=SimpleNamespace(user_id="user_1", is_protected=False),
            )
        )
        await asyncio.sleep(0.05)  # another request is served while the write waits
        released.set()
        await write

    asyncio.run(both())
