"""The one reading of a coding Run's change before its tests run (spec 016, INV-COD-55).

``coding_check_mixin`` asks for it at the end of a coding Run, before the project's tests run
(``coding_review.due``). The reading is one call of the Run's model with no tools, billed and
recorded like any other. What it finds stands in the thread as a call of the platform's, which runs
nothing, so that the client sees it and the model reads it in a message of the platform's
(``coding_condensation.PLATFORM_READING``).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, AsyncGenerator, Dict, List, Mapping

from src.api.entities_api.clients.inference_accounting_context import (
    inference_accounting_turn,
)
from src.api.entities_api.services import coding_check
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_review, coding_tool
from src.api.entities_api.services.logging_service import LoggingUtility

LOG = LoggingUtility()


class CodingReviewMixin:
    """A coding Run's change is read once before its tests run."""

    async def _read_change(
        self,
        plan: Mapping[str, Any],
        reply: str,
        *,
        thread_id: str,
        run_id: str,
        turn: int,
    ) -> AsyncGenerator[str, None]:
        """Have the change read once. What that finds is told to the model in a call of the
        platform's, and the Run goes back to its work (``_back_to_work``); where it finds nothing,
        or the change could not be read, nothing is said and the tests run. Yields the client's
        frames.
        """
        self._coding["read"] = True
        rows = await self._thread_rows(thread_id, run_id)
        texts = coding_review.asked(rows)
        loose = coding_review.leftovers(plan, texts)
        found = await self._findings(plan, texts, coding_review.replied(rows), run_id)
        LOG.info(
            "CODING ▸ [Run: %s] the change was read: %d finding(s), %d leftover(s)",
            run_id,
            len(found),
            len(loose),
        )
        if not found and not loose:
            return
        output = coding_review.output(found, loose)
        call = {
            "id": f"{condensation.PLATFORM_READING}{uuid.uuid4().hex}",
            "name": coding_tool.TERMINAL,
            "arguments": {
                "note": coding_review.NOTE,
                "command": coding_review.COMMAND,
            },
        }
        await self._store_check_call(call, reply, thread_id, run_id)

        async def ask(_action_id: Any) -> AsyncGenerator[Dict[str, Any], None]:
            yield {
                "type": "result",
                "outcome": "ok",
                "rest": output,
                "output_chars": len(output),
            }

        def conclude(result: Dict[str, Any]) -> Any:
            return (
                {
                    **result,
                    **plan.get("opened", {}),
                    "text": output,
                    "told": condensation.PLATFORM_READ,
                },
                {"check": {"review": True}},
            )

        async for frame in self._run_coding_call(
            coding_tool.TERMINAL,
            call["arguments"],
            operation=coding_check.RUN,
            thread_id=thread_id,
            run_id=run_id,
            assistant_id=self.assistant_id,
            tool_call_id=call["id"],
            waits=False,
            ask=ask,
            conclude=conclude,
            noted={"review": True},
        ):
            yield frame
        # The turn ends like one that the check sent back: with its checkpoint, and with the
        # owner's messages that came meanwhile (INV-HRN-04, PI-20).
        self._back_to_work = True
        harness = self._native_exec.harness
        await harness.checkpoint(turn, "continue")
        steering = await self._take_in_steering(harness, run_id, thread_id, turn)
        if steering is not None:
            yield steering

    async def _thread_rows(self, thread_id: str, run_id: str) -> List[Any]:
        """The thread's messages as a reading takes them; none where they cannot be read."""
        try:
            return await self._native_exec.get_identified_messages(
                thread_id, run_id=run_id
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning(
                "CODING ▸ [Run: %s] the thread could not be read: %s",
                run_id,
                type(exc).__name__,
            )
            return []

    async def _findings(
        self,
        plan: Mapping[str, Any],
        texts: List[str],
        answer: str,
        run_id: str,
    ) -> List[str]:
        """What a model that has seen nothing of the Run finds in its change; nothing where it
        cannot be asked or does not answer."""
        config = condensation.settings()
        requested = self._condensation_requested_model or getattr(
            self, "_inference_model", None
        )
        max_tokens = self._condensation_summary_tokens(config)
        window = condensation.context_window(
            requested, deployment_window=self._condensation_window, config=config
        )
        room = condensation.input_budget(window, max_tokens)
        try:
            messages = coding_review.request(
                texts, plan, room * condensation.CHARS_PER_TOKEN, answer
            )
            if not texts or messages is None:
                return []
            self._condensation_beside_turns()
            async with inference_accounting_turn():
                text = await self._condensation_complete(messages, max_tokens)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The provider or the billing service: the tests run, and nothing more is paid for.
            LOG.warning(
                "CODING ▸ [Run: %s] the change could not be read: %s",
                run_id,
                type(exc).__name__,
            )
            return []
        return coding_review.findings(text if isinstance(text, str) else "")
