# src/api/entities_api/orchestration/mixins/file_search_mixin.py
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import aclosing
from typing import Any, AsyncGenerator, Callable, Dict, Optional
from uuid import uuid4

from projectdavid_common import ToolValidator
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.clients.platform_tool_billing_bridge import (
    InsufficientPlatformToolCredit,
    PlatformToolBillingBridge,
    is_platform_tool_billing_enabled,
)
from src.api.entities_api.services.file_search_limits import (
    TEXT_TOO_MANY_STORES,
    max_searched_stores,
    too_many_stores,
)
from src.api.entities_api.services.ingestion.text_search import (
    TextSearch,
    query_text_store,
)
from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.services.run_settings import run_vector_stores
from src.api.entities_api.services.tool_invocation_lifecycle import PlatformToolAttempt

# Server-side native DB manager
from src.api.entities_api.services.vector_runtime.vector_store_manager import (
    VectorStoreManager,
)
from src.api.entities_api.utilities.safe_errors import (
    TOOL_FAILED,
    SafeError,
    public_text,
)

logger = logging.getLogger(__name__)


class FileSearchMixin:
    """
    Drive the **file_search** tool-call asynchronously.
    """

    @staticmethod
    def _format_level2_search_error(error_content: str, query: str) -> str:
        return (
            f"File Search Result for '{query}': {error_content}\n\n"
            "Instructions: If no results were found, please try again with broader keywords, "
            "remove specific filters, or check if the document names provided in context exist. "
            "If this was a system error, you may attempt to retry once."
        )

    @staticmethod
    def _format_tool_resources_error(query: str) -> str:
        return (
            f"File Search Result for '{query}': Configuration Error — "
            "No vector stores are associated with this assistant.\n\n"
            "This means the assistant's 'tool_resources' field either missing, empty, "
            "or does not contain a valid 'file_search.vector_store_ids' list.\n\n"
            "Instructions: Inform the user that file search is currently unavailable because "
            "no document store has been linked to this assistant. They should upload files and "
            "attach a vector store to the assistant before retrying this operation."
        )

    async def _resolve_vector_store_ids(self, assistant_id: str) -> list[str]:
        try:
            # The Run's own, which its admission recorded (INV-RUN-14), else the Assistant's.
            tool_resources = run_vector_stores(self)
            if tool_resources is None:
                config = await self.assistant_cache.retrieve(assistant_id)
                tool_resources = config.get("tool_resources") or {}
            ids: list = tool_resources.get("file_search", {}).get(
                "vector_store_ids", []
            )
            return [vid for vid in ids if vid]
        except Exception as exc:
            logger.error(
                "FileSearch ▸ Failed to resolve tool_resources for assistant %s: %s",
                assistant_id,
                exc,
            )
            return []

    async def handle_file_search(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Dict[str, Any],
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:
        ts_start = asyncio.get_event_loop().time()

        def emit(message: str, status: str = "running") -> str:
            payload = {
                "type": "file_search_status",
                "run_id": run_id,
                "origin_run_id": run_id,
                "tool": "file_search",
                "status": status,
                "message": message,
            }
            if tool_call_id is not None:
                payload["tool_call_id"] = tool_call_id
            return json.dumps(payload)

        # ---[L2] SHARED INPUT VALIDATION ---
        validator = ToolValidator()
        validator.schema_registry = {"file_search": ["query_text"]}

        validation_error = validator.validate_args("file_search", arguments_dict)

        if validation_error:
            logger.warning(f"FileSearch ▸ Validation Failed: {validation_error}")
            error_msg = f"{validation_error}\nPlease provide a valid 'query_text' string for the search."

            await self._native_exec.submit_failed_tool_execution(
                tool_name="file_search",
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=error_msg,
                function_args=arguments_dict,
                decision=decision,
            )
            return

        query_text: str = arguments_dict.get("query_text", "")

        # Capture the persisted run owner once, before concurrent retrieval.
        owner_id = getattr(self, "_run_user_id", None)
        if not isinstance(owner_id, str) or not owner_id.strip():
            await self._native_exec.submit_failed_tool_execution(
                tool_name="file_search",
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message="File search unavailable: missing run owner.",
                function_args=arguments_dict,
                decision=decision,
            )
            return

        # ---[L3] RESOLVE VECTOR STORES FROM tool_resources ---
        vector_store_ids = await self._resolve_vector_store_ids(assistant_id)

        if not vector_store_ids:
            logger.error(
                "FileSearch ▸ No vector_store_ids found in tool_resources for assistant %s.",
                assistant_id,
            )
            await self._native_exec.submit_failed_tool_execution(
                tool_name="file_search",
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=self._format_tool_resources_error(query_text),
                function_args=arguments_dict,
                decision=decision,
            )
            return

        # A list above the bound (written before there was one) is refused before anything
        # is searched or charged.
        if too_many_stores(vector_store_ids):
            await self._native_exec.submit_failed_tool_execution(
                tool_name="file_search",
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=TEXT_TOO_MANY_STORES.format(limit=max_searched_stores()),
                function_args=arguments_dict,
                decision=decision,
            )
            return

        # 1. Create Action Record Natively
        try:
            action = await self._native_exec.create_action(
                tool_name="file_search",
                run_id=run_id,
                tool_call_id=tool_call_id,
                function_args=arguments_dict,
                decision=decision,
            )
        except Exception as e:
            logger.error(f"FileSearch ▸ Action creation failed for run {run_id}: {e}")
            return

        unique_store_ids = list(dict.fromkeys(vector_store_ids))

        # 1b. Optional platform-tool billing admission (default-off).
        # Must authorize expenditure and persist pending attempt BEFORE retrieval.
        attempt: Optional[PlatformToolAttempt] = None

        try:
            if is_platform_tool_billing_enabled():
                attempt_id = uuid4().hex
                try:
                    attempt = PlatformToolAttempt(
                        PlatformToolBillingBridge.load(),
                        attempt_id=attempt_id,
                        owner_user_id=owner_id,
                        tool_name="file_search",
                        run_id=run_id,
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        action_id=action.id,
                        tool_call_id=tool_call_id,
                        stores_requested=len(unique_store_ids),
                    )
                    await attempt.open()
                    await attempt.admit()
                except InsufficientPlatformToolCredit:
                    await self._close_unadmitted(attempt, run_id, attempt_id)
                    msg = (
                        "File search unavailable: insufficient service credit. "
                        "Please add credit in the Portal before retrying."
                    )
                    await self._native_exec.update_action_status(
                        action.id, StatusEnum.failed.value
                    )
                    await self._native_exec.submit_tool_output(
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        tool_call_id=tool_call_id,
                        content=msg,
                        action_id=action.id,
                        is_error=True,
                    )
                    yield emit("Insufficient credit for file search.", status="error")
                    return
                except Exception as exc:
                    logger.error(
                        "[%s] file_search billing admission failed attempt=%s exc=%s",
                        run_id,
                        attempt_id,
                        exc,
                    )
                    # Fail closed: never execute retrieval without committed admission.
                    # The release covers an admission that timed out after it was taken.
                    await self._close_unadmitted(attempt, run_id, attempt_id)
                    msg = "File search temporarily unavailable: billing authorization failed."
                    await self._native_exec.update_action_status(
                        action.id, StatusEnum.failed.value
                    )
                    await self._native_exec.submit_tool_output(
                        thread_id=thread_id,
                        assistant_id=assistant_id,
                        tool_call_id=tool_call_id,
                        content=msg,
                        action_id=action.id,
                        is_error=True,
                    )
                    yield emit("File search billing unavailable.", status="error")
                    return

            async with aclosing(
                self._search_and_answer(
                    thread_id=thread_id,
                    run_id=run_id,
                    assistant_id=assistant_id,
                    arguments_dict=arguments_dict,
                    tool_call_id=tool_call_id,
                    query_text=query_text,
                    owner_id=owner_id,
                    store_ids=unique_store_ids,
                    action=action,
                    attempt=attempt,
                    emit=emit,
                    ts_start=ts_start,
                )
            ) as answers:
                async for chunk in answers:
                    yield chunk
        finally:
            # A cancel, a closed stream or anything else that ended the call without an
            # outcome: nothing was retrieved for the caller, so nothing is charged.
            if attempt is not None and not attempt.closed:
                try:
                    await attempt.close("cancelled", "cancelled")
                except Exception:
                    logger.exception(
                        "[%s] file_search failed to release cancelled attempt=%s",
                        run_id,
                        attempt.attempt_id,
                    )

    @staticmethod
    async def _close_unadmitted(
        attempt: Optional[PlatformToolAttempt], run_id: str, attempt_id: str
    ) -> None:
        """Close an attempt whose admission did not succeed; the call goes on to answer."""
        if attempt is None:
            return
        try:
            await attempt.close("failed", "non_billable_failure")
        except Exception:
            logger.exception(
                "[%s] file_search failed to record a refused attempt=%s",
                run_id,
                attempt_id,
            )

    async def _search_and_answer(
        self,
        *,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: Dict[str, Any],
        tool_call_id: Optional[str],
        query_text: str,
        owner_id: str,
        store_ids: list[str],
        action: Any,
        attempt: Optional[PlatformToolAttempt],
        emit: Callable[..., str],
        ts_start: float,
    ) -> AsyncGenerator[str, None]:
        unique_store_ids = store_ids
        try:
            # 2. Search stores through the bounded native query service
            yield emit("Searching files...")
            logger.info(
                "FileSearch ▸ Searching %d vector store(s) natively for run %s: %s",
                len(unique_store_ids),
                run_id,
                unique_store_ids,
            )

            vector_manager = VectorStoreManager()
            # The query's vector for each embedding model, encoded once for all the stores
            encoded: Dict[str, list] = {}

            async def _search_one(
                vid: str,
            ) -> tuple[str, list | None, Exception | None]:
                try:
                    try:
                        top_k_val = int(arguments_dict.get("top_k", 5))
                    except (ValueError, TypeError):
                        top_k_val = 5

                    filters = arguments_dict.get("filters")
                    if filters is not None:
                        from pydantic import ValidationError
                        from qdrant_client import models as qdrant_models

                        try:
                            qdrant_models.Filter.model_validate(filters)
                        except (ValidationError, TypeError, ValueError):
                            raise SafeError(
                                "Invalid file_search filters: use Qdrant Filter JSON "
                                "(must/should/must_not with key/match/range), not Mongo "
                                "operators like $lte."
                            ) from None

                    # The shared boundary authorizes the run owner, captures
                    # the physical store identity, encodes and rechecks publication.
                    data = TextSearch(
                        query_text=query_text,
                        top_k=top_k_val,
                        filters=filters,
                    )
                    raw_hits = await run_tracked_sync(
                        query_text_store,
                        vector_manager,
                        owner_id=owner_id,
                        store_id=vid,
                        data=data,
                        encoded=encoded,
                    )

                    for h in raw_hits:
                        h["store_id"] = vid

                    return vid, raw_hits, None
                except Exception as exc:
                    return vid, None, exc

            # One encoder slot per worker. Do not fan out requests against
            # our own capacity, or search the same store twice.
            outcomes = [await _search_one(vid) for vid in unique_store_ids]

            # 3. Aggregate results
            aggregated: list = []
            store_errors: list[str] = []

            for vid, results, exc in outcomes:
                if exc is not None:
                    logger.error(
                        "FileSearch ▸ Store %s raised an exception: %s", vid, exc
                    )
                    # What a store raised is for the log: the model and the caller read
                    # only words written for them (INV-ARC-03).
                    store_errors.append(
                        f"Store '{vid}': {public_text(exc, TOOL_FAILED)}"
                    )
                elif results:
                    aggregated.extend(results)

            stores_succeeded = sum(1 for _, _, exc in outcomes if exc is None)
            stores_failed = sum(1 for _, _, exc in outcomes if exc is not None)

            # 4. Determine final outcome
            has_results = len(aggregated) > 0
            is_soft_failure = False

            if not has_results and not store_errors:
                is_soft_failure = True
                final_content = self._format_level2_search_error(
                    "No relevant document snippets found across all attached vector stores.",
                    query_text,
                )
                logger.warning(
                    "FileSearch ▸ No results... Triggering self-correction turn."
                )

            elif not has_results and store_errors:
                is_soft_failure = True
                final_content = self._format_level2_search_error(
                    f"All vector store searches failed:\n{chr(10).join(store_errors)}",
                    query_text,
                )
                logger.error(
                    "FileSearch ▸ All %d store(s) failed.", len(unique_store_ids)
                )

            else:
                if store_errors:
                    logger.warning(
                        "FileSearch ▸ Partial failure. Errors: %s", store_errors
                    )
                aggregated.sort(key=lambda x: x.get("score", 0), reverse=True)
                final_content = json.dumps(aggregated, indent=2)

            # 4b. Finalize authoritative Core billing record BEFORE calling Portal
            # (Option A: Portal reads this committed row before debiting or releasing).
            if attempt is not None:
                all_stores_errored = stores_failed > 0 and stores_succeeded == 0
                if all_stores_errored:
                    terminal_status = "failed"
                    billing_outcome = "non_billable_failure"
                else:
                    terminal_status = "completed"
                    billing_outcome = "billable"
                await attempt.close(
                    terminal_status,
                    billing_outcome,
                    stores_succeeded=stores_succeeded,
                    stores_failed=stores_failed,
                    result_count=len(aggregated),
                )

            # 5. Native submit tool output
            await self._native_exec.submit_tool_output(
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                content=final_content,
                action_id=action.id,
                is_error=is_soft_failure,
            )

            # 6. Mark Native Action Status
            status_val = (
                StatusEnum.failed.value
                if is_soft_failure
                else StatusEnum.completed.value
            )
            await self._native_exec.update_action_status(action.id, status_val)

            logger.info(
                "[%s] file_search completed in %.2fs (action=%s, stores=%d, results=%d)",
                run_id,
                asyncio.get_event_loop().time() - ts_start,
                action.id,
                len(unique_store_ids),
                len(aggregated),
            )

            if not has_results and store_errors:
                yield emit("File search failed.", status="error")
            elif not has_results:
                yield emit("No relevant results found.", status="warning")
            elif store_errors:
                yield emit("File search partially completed.", status="warning")
            else:
                yield emit("File search complete.", status="success")

        except Exception as exc:
            logger.error(
                "[%s] file_search HARD FAILURE action=%s exc=%s",
                run_id,
                action.id,
                exc,
                exc_info=True,
            )
            if attempt is not None and not attempt.closed:
                try:
                    await attempt.close("failed", "non_billable_failure")
                except Exception:
                    logger.exception(
                        "[%s] file_search failed to release failed attempt=%s",
                        run_id,
                        attempt.attempt_id,
                    )
            error_hint = self._format_level2_search_error(
                public_text(exc, TOOL_FAILED), query_text
            )

            try:
                await self._native_exec.update_action_status(
                    action.id, StatusEnum.failed.value
                )
                await self._native_exec.submit_tool_output(
                    thread_id=thread_id,
                    assistant_id=assistant_id,
                    tool_call_id=tool_call_id,
                    content=error_hint,
                    action_id=action.id,
                    is_error=True,
                )
            except Exception as inner:
                logger.exception(
                    "[%s] Critical failure during error surfacing: %s", run_id, inner
                )
            yield emit("File search failed.", status="error")
