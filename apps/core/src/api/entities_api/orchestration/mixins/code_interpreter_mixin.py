# src/api/entities_api/orchestration/mixins/code_interpreter_mixin.py
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, AsyncGenerator, Dict, List, Optional

import jwt
from projectdavid_common import ToolValidator
from projectdavid_common.validation import StatusEnum

from src.api.entities_api.services.request_activity import run_tracked_sync
from src.api.entities_api.services.tool_output import for_model
from src.api.entities_api.utilities.safe_errors import public_text

logger = logging.getLogger(__name__)


class CodeInterpreterMixin:
    """
    Mixin that handles the `code_interpreter` tool.
    """

    @staticmethod
    def _format_level2_code_error(error_content: str) -> str:
        return (
            f"❌ CODE EXECUTION FAILED:\n{error_content}\n\n"
            "## IMMEDIATE RECOVERY INSTRUCTIONS:\n"
            "1. Analyze the Traceback above.\n"
            "2. If 'ModuleNotFoundError': Use standard libraries (e.g., 'python-docx' not 'docx').\n"
            "3. If 'FileNotFound': Check your paths. Did you generate the data first?\n"
            "4. **DO NOT APOLOGIZE.** Immediately generate a new tool call with the corrected code."
        )

    def _generate_sandbox_token(
        self, subject_id: str, *, action_id: Optional[str] = None
    ) -> str:
        secret = os.getenv("SANDBOX_AUTH_SECRET")
        if not secret:
            logger.error(
                "CRITICAL: SANDBOX_AUTH_SECRET is missing in environment variables."
            )
            raise ValueError("Server configuration error: Sandbox secret missing.")

        payload = {
            "sub": subject_id,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
            "scopes": ["execution"],
        }
        if action_id is not None:
            payload["action_id"] = action_id
        return jwt.encode(payload, secret, algorithm="HS256")

    @staticmethod
    def _resolve_registered_artifact(run_id: str, action_id: str, file_id: str) -> dict:
        from src.api.entities_api.db.database import SessionLocal
        from src.api.entities_api.routers.files_router import _build_signed_url
        from src.api.entities_api.services.generated_artifact_registration import (
            read_registered_execution_artifact,
        )

        with SessionLocal() as db:
            record = read_registered_execution_artifact(
                db, run_id=run_id, action_id=action_id, file_id=file_id
            )
            return {
                "type": "code_interpreter_file",
                "filename": record.filename,
                "file_id": record.id,
                "url": _build_signed_url(record.id, 600, True),
                "mime_type": record.mime_type or "application/octet-stream",
                "base64": None,
            }

    def _code_status(self, activity: str, state: str, run_id: str) -> str:
        """Emits a code interpreter status event conforming to the EVENT_CONTRACT."""
        return json.dumps(
            {
                "type": "code_status",
                "activity": activity,
                "state": state,
                "tool": "code_interpreter",
                "run_id": run_id,
            }
        )

    async def handle_code_interpreter_action(
        self,
        thread_id: str,
        run_id: str,
        assistant_id: str,
        arguments_dict: dict,
        tool_call_id: Optional[str] = None,
        decision: Optional[Dict] = None,
    ) -> AsyncGenerator[str, None]:

        # 1. Notify start
        yield self._code_status("Preparing code interpreter...", "in_progress", run_id)

        # --- VALIDATION ---
        validator = ToolValidator()
        validator.schema_registry = {"code_interpreter": ["code"]}
        validation_error = validator.validate_args("code_interpreter", arguments_dict)

        if validation_error:
            logger.warning(f"CodeInterpreter ▸ Validation Failed: {validation_error}")

            # Surface as a recoverable status message — not a raw error chunk
            yield self._code_status(
                f"Validation failed: {validation_error}", "error", run_id
            )

            # Native execution for failed validation (creates action, marks failed, submits output)
            await self._native_exec.submit_failed_tool_execution(
                tool_name="code_interpreter",
                run_id=run_id,
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                error_message=f"{validation_error}\nPlease correct arguments.",
                function_args=arguments_dict,
                decision=decision,
            )
            return

        # 2. Create Action Natively
        action = None
        try:
            action = await self._native_exec.create_action(
                tool_name="code_interpreter",
                run_id=run_id,
                tool_call_id=tool_call_id,
                function_args=arguments_dict,
                decision=decision,
            )
        except Exception as e:
            logger.error(
                "CodeInterpreter ▸ Action creation failed: %s", e, exc_info=True
            )
            yield self._code_status(
                public_text(e, "Failed to register action."), "error", run_id
            )
            return

        code: str = arguments_dict.get("code", "")

        # ⚡ HOT CODE REPLAY — streams the code itself, not errors
        if code:
            yield json.dumps(
                {
                    "stream_type": "code_execution",
                    "chunk": {"type": "hot_code", "content": "```python\n"},
                }
            )
            for line in code.splitlines(keepends=True):
                yield json.dumps(
                    {
                        "stream_type": "code_execution",
                        "chunk": {"type": "hot_code", "content": line},
                    }
                )
            yield json.dumps(
                {
                    "stream_type": "code_execution",
                    "chunk": {"type": "hot_code", "content": "\n```\n"},
                }
            )

        uploaded_files: List[dict] = []
        hot_code_buffer: List[str] = []
        decoder = json.JSONDecoder()
        stream_buffer = ""
        execution_had_error = False
        saw_completion = False
        stream_interrupted = False
        saw_sandbox_error = False

        # 3. Stream Execution Output
        yield self._code_status("Executing code in sandbox...", "in_progress", run_id)

        try:
            if action is None or not action.id:
                raise RuntimeError("Code interpreter action identity unavailable.")
            auth_token = self._generate_sandbox_token(
                subject_id=f"run_{run_id}", action_id=action.id
            )
            sync_iter = iter(
                self.code_execution_client.stream_output(code, token=auth_token)
            )

            def safe_next(it):
                try:
                    return next(it)
                except StopIteration:
                    return None

            while True:
                chunk_str = await run_tracked_sync(safe_next, sync_iter)
                if chunk_str is None:
                    break

                stream_buffer += chunk_str

                while stream_buffer:
                    stream_buffer = stream_buffer.lstrip()
                    if not stream_buffer:
                        break
                    try:
                        wrapper, idx = decoder.raw_decode(stream_buffer)
                        stream_buffer = stream_buffer[idx:]
                    except json.JSONDecodeError:
                        break

                    payload = (
                        wrapper["chunk"]
                        if isinstance(wrapper, dict) and "chunk" in wrapper
                        else wrapper if isinstance(wrapper, dict) else None
                    )

                    if not isinstance(payload, dict):
                        continue

                    ctype = payload.get("type")
                    content = payload.get("content")

                    if ctype in ("hot_code_output", "stdout", "stderr", "console"):
                        if content is not None:
                            clean_content = str(content)
                            hot_code_buffer.append(clean_content)

                            # Framed stdout is data, not a trusted failure signal.
                            is_error_line = ctype == "stderr"

                            if is_error_line:
                                execution_had_error = True
                                # Log internally; do NOT forward raw error to consumer
                                logger.warning(
                                    "CodeInterpreter ▸ Sandbox stderr of %d characters",
                                    len(clean_content),
                                )
                            else:
                                # Only forward clean stdout/output to consumer
                                yield json.dumps(
                                    {
                                        "stream_type": "code_execution",
                                        "chunk": {
                                            "type": "hot_code_output",
                                            "content": clean_content,
                                        },
                                    }
                                )

                    elif ctype == "status":
                        if content == "complete":
                            saw_completion = True
                            raw_files = payload.get("uploaded_files")
                            logger.info(
                                "CodeInterpreter: sandbox completion returned %s artifacts",
                                len(raw_files) if isinstance(raw_files, list) else 0,
                            )
                            if isinstance(raw_files, list) and len(raw_files) > 0:
                                uploaded_files.extend(raw_files)
                            else:
                                logger.warning(
                                    "[FILE_DEBUG] No files found in sandbox completion payload."
                                )

                        # Forward sandbox status events as activity messages
                        status_val = payload.get("status", content or "unknown")
                        yield self._code_status(
                            f"Sandbox status: {status_val}", "in_progress", run_id
                        )

                    elif ctype == "error":
                        # A server error frame is authoritative, unlike stdout text.
                        saw_sandbox_error = True
                        execution_had_error = True
                        # What follows the colon, or stands on a later line, can quote the code.
                        kind = str(content).partition(":")[0].partition("\n")[0]
                        logger.error(
                            "CodeInterpreter ▸ Sandbox error chunk: %s", kind[:80]
                        )
                        hot_code_buffer.append(f"[Code Exec Error] {content}")
                        yield self._code_status(
                            "Code execution encountered an error — attempting recovery...",
                            "error",
                            run_id,
                        )

        except Exception as stream_err:
            execution_had_error = True
            # The deployed client raises on socket close after a terminal error
            # frame; retain that explicit error instead of relabeling it.
            stream_interrupted = not saw_sandbox_error
            logger.error("CodeInterpreter stream failed: %s", type(stream_err).__name__)
            if stream_interrupted:
                hot_code_buffer.append("[Code Exec Error] Sandbox stream interrupted.")
            yield self._code_status(
                (
                    "Sandbox stream interrupted."
                    if stream_interrupted
                    else "Sandbox execution failed."
                ),
                "error",
                run_id,
            )

        # A missing terminal frame is not a successful execution. An explicit
        # sandbox error can legitimately terminate without a completion frame.
        if not saw_completion and not saw_sandbox_error and not stream_interrupted:
            execution_had_error = True
            stream_interrupted = True
            hot_code_buffer.append(
                "Sandbox execution stream ended without a complete result."
            )

        # Resolve canonical metadata from committed provenance before any live event.
        seen_files = set()
        for file_meta in uploaded_files:
            file_id = file_meta.get("id") if isinstance(file_meta, dict) else None
            if not isinstance(file_id, str) or not file_id:
                execution_had_error = True
                hot_code_buffer.append("[Code Exec Error] Invalid artifact manifest.")
                continue
            if file_id in seen_files:
                continue
            seen_files.add(file_id)
            try:
                artifact = await run_tracked_sync(
                    self._resolve_registered_artifact, run_id, action.id, file_id
                )
            except Exception as exc:
                execution_had_error = True
                logger.error("Artifact delivery rejected: %s", type(exc).__name__)
                hot_code_buffer.append(
                    "[Code Exec Error] Generated artifact registration could not be verified."
                )
                yield self._code_status(
                    "Generated artifact could not be verified.", "error", run_id
                )
                continue
            yield json.dumps(
                {"stream_type": "code_execution", "run_id": run_id, "chunk": artifact}
            )

        # 4. Final Summary Calculation
        raw_output = "\n".join(hot_code_buffer).strip()

        if execution_had_error:
            if stream_interrupted:
                llm_content = (
                    "CODE EXECUTION FAILED: Sandbox transport interrupted. "
                    "Execution outcome is unknown. Do not automatically retry or "
                    "regenerate files. Report the failure."
                )
            else:
                llm_content = self._format_level2_code_error(
                    for_model(raw_output or "Unknown execution failure.")
                )
            user_content = raw_output or "❌ Code execution failed."
        else:
            user_content = raw_output or "[Code executed successfully.]"
            # A program that is one expression prints nothing: the model is told how to see it.
            llm_content = for_model(raw_output) or (
                "[Code executed successfully. It printed nothing: use print() to see a value.]"
            )

        # 6. Close out current stream — send clean user_content, never raw llm_content
        yield json.dumps(
            {
                "stream_type": "code_execution",
                "chunk": {"type": "content", "content": user_content},
            }
        )

        final_state = "completed" if not execution_had_error else "error"
        yield self._code_status(
            (
                "Code execution complete."
                if not execution_had_error
                else "Code execution finished with errors."
            ),
            final_state,
            run_id,
        )

        # 7. Submit Result Natively (LLM receives llm_content with recovery instructions)
        try:
            await self._native_exec.submit_tool_output(
                thread_id=thread_id,
                assistant_id=assistant_id,
                tool_call_id=tool_call_id,
                content=llm_content,
                action_id=action.id if action else None,
                is_error=execution_had_error,
            )
            # Update Action State locally
            if action:
                status_val = (
                    StatusEnum.failed.value
                    if execution_had_error
                    else StatusEnum.completed.value
                )
                await self._native_exec.update_action_status(action.id, status_val)

        except Exception as e:
            logger.error("CodeInterpreter ▸ Submission failure: %s", e, exc_info=True)
            yield self._code_status(
                public_text(e, "Tool output submission failed."), "error", run_id
            )

    def process_hot_code_buffer(
        self,
        buffer: str,
        start_index: int,
        cursor: int,
        redis_client: Any,
        stream_key: str,
    ) -> tuple[int, int, Optional[str]]:
        if start_index == -1:
            match = re.search(r"[\"\']code[\"\']\s*:\s*[\"\']", buffer)
            if match:
                start_index = match.end()
            else:
                return start_index, cursor, None

        full_code_value = buffer[start_index:]
        unsent_buffer = full_code_value[cursor:]
        if not unsent_buffer:
            return start_index, cursor, None

        has_newline = "\\n" in unsent_buffer
        is_long_enough = len(unsent_buffer) > 15
        is_closed = unsent_buffer.endswith('"') or unsent_buffer.endswith("'")
        safe_cut = not unsent_buffer.endswith("\\")

        if (has_newline or is_long_enough or is_closed) and safe_cut:
            cursor += len(unsent_buffer)
            clean_segment = (
                unsent_buffer.replace("\\n", "\n")
                .replace('\\"', '"')
                .replace("\\'", "'")
            )
            if len(clean_segment) == 1 and clean_segment in ('"', "}"):
                return start_index, cursor, None
            payload_dict = {"type": "hot_code", "content": clean_segment}
            return start_index, cursor, json.dumps(payload_dict)

        return start_index, cursor, None
