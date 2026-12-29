# src/api/entities_api/orchestration/mixins/memory_mixin.py
"""The two memory tools (spec 020): ``save_memory`` and ``delete_memory``.

The dispatcher routes them only for a Run whose own memory may be written (``self._memory``,
read once per execution). Each call is recorded as an Action like any other platform tool and
answered to the model; the client is told what was saved or forgotten in a ``memory_status``
frame.
"""

from __future__ import annotations

import json
from typing import Any, AsyncGenerator, Dict, Optional

from projectdavid_common.validation import StatusEnum

from src.api.entities_api.services import agent_memory
from src.api.entities_api.services.logging_service import LoggingUtility
from src.api.entities_api.services.request_activity import run_tracked_sync

LOG = LoggingUtility()

TEXT_FAILED = "Error: the memory could not be changed."


def memory_status(run_id: str, state: str, **fields: Any) -> str:
    """The frame that tells the client what the Run did with its memory."""
    return json.dumps(
        {"type": "memory_status", "run_id": run_id, "state": state, **fields}
    )


class MemoryMixin:
    async def _load_memory(self, run_id: str) -> Optional[agent_memory.RunMemory]:
        """The Run's memory, or None where its Assistant declares none. A memory that cannot
        be read leaves the Run without one: nothing is shown and nothing is written."""
        if agent_memory.declaration(self.assistant_config.get("tools")) is None:
            return None
        try:
            return await run_tracked_sync(
                agent_memory.load_run_memory, run_id, coding=bool(self._coding)
            )
        except Exception as exc:
            LOG.warning(
                "MEMORY ▸ The Run's memory could not be read: %s", type(exc).__name__
            )
            return None

    async def handle_memory_call(
        self,
        name: str,
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Dict[str, Any],
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        memory = self._memory
        action = await self._native_exec.create_action(
            tool_name=name,
            run_id=run_id,
            tool_call_id=tool_call_id,
            function_args=arguments_dict,
            decision=decision,
            status=StatusEnum.processing.value,  # never the client's to answer
        )
        frame = None
        failed = False
        try:
            if name == agent_memory.SAVE:
                content = arguments_dict.get("content")
                saved = await run_tracked_sync(agent_memory.save_note, memory, content)
                told = (
                    f"Saved as {saved['id']}."
                    if saved["new"]
                    else f"That note is saved already, as {saved['id']}."
                )
                if saved["new"]:
                    frame = memory_status(
                        run_id,
                        "saved",
                        memory_id=saved["id"],
                        content=str(content).strip(),
                    )
            else:
                note_id = arguments_dict.get("memory_id")
                await run_tracked_sync(agent_memory.delete_note, memory, note_id)
                told = "Deleted."
                frame = memory_status(run_id, "deleted", memory_id=note_id)
        except agent_memory.MemoryRefused as refusal:
            failed, told = True, f"Error: {refusal}"
        except Exception as exc:
            LOG.error("MEMORY ▸ %s failed: %s", name, type(exc).__name__)
            failed, told = True, TEXT_FAILED

        await self._native_exec.submit_tool_output(
            thread_id=thread_id,
            assistant_id=assistant_id,
            tool_call_id=tool_call_id,
            content=told,
            action_id=action.id,
            is_error=failed,
        )
        await self._native_exec.update_action_status(
            action.id,
            StatusEnum.failed.value if failed else StatusEnum.completed.value,
        )
        if frame:
            yield frame
