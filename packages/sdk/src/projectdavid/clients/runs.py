# src/projectdavid/clients/runs.py
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Optional, Union

import httpx
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_common.validation import (
    ReasoningEffort,
    StatusEnum,
    TruncationStrategy,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sseclient import SSEClient

from projectdavid.clients.base_client import BaseAPIClient, loggable

# ---------------------------------------------------------------------------
# Pydantic read projections of the owner-scoped execution ledger.
#
# The Core deliberately publishes only structured metadata. These models
# mirror its response fields; they never retrieve the underlying evidence.
# ---------------------------------------------------------------------------


class _LedgerReadModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ExecutionActorRead(_LedgerReadModel):
    id: str
    epoch_id: str
    slot: str
    execution_role: str
    assistant_id_snapshot: Optional[str] = None
    model_snapshot: Optional[str] = None
    ephemeral: bool
    state: str
    reserved_at: int
    activated_at: Optional[int] = None
    retired_at: Optional[int] = None
    last_seen_at: Optional[int] = None


class ExecutionEpochRead(_LedgerReadModel):
    id: str
    run_id: str
    root_run_id: str
    epoch_number: int
    state: str
    created_at: int
    started_at: Optional[int] = None
    last_seen_at: Optional[int] = None
    ended_at: Optional[int] = None
    terminal_status: Optional[str] = None
    actors: List[ExecutionActorRead] = Field(default_factory=list)


class RunDelegationRead(_LedgerReadModel):
    id: str
    root_run_id: str
    parent_epoch_id: str
    parent_run_id: str
    parent_action_id: str
    child_epoch_id: str
    child_run_id: str
    initiating_actor_id: Optional[str] = None
    created_at: int


class ExecutionEventRead(_LedgerReadModel):
    id: int
    epoch_id: str
    actor_id: Optional[str] = None
    origin_run_id: str
    event_type: str
    schema_version: int
    evidence_class: str
    occurred_at_us: int
    recorded_at_us: int
    evidence_expires_at: Optional[int] = None
    action_id_snapshot: Optional[str] = None
    tool_call_id_snapshot: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    evidence_ref: Optional[str] = None
    evidence_sha256: Optional[str] = None
    previous_digest: Optional[str] = None
    record_digest: Optional[str] = None


class ExecutionPage(_LedgerReadModel):
    object: Literal["list"] = "list"
    data: List[ExecutionEpochRead] = Field(default_factory=list)
    has_more: bool
    next_cursor: Optional[str] = None
    root_run_id: str


class DelegationPage(_LedgerReadModel):
    object: Literal["list"] = "list"
    data: List[RunDelegationRead] = Field(default_factory=list)
    has_more: bool
    next_cursor: Optional[str] = None
    root_run_id: str


class ExecutionEventPage(_LedgerReadModel):
    object: Literal["list"] = "list"
    data: List[ExecutionEventRead] = Field(default_factory=list)
    has_more: bool
    next_cursor: Optional[int] = None
    root_run_id: str


ent_validator = ValidationInterface()
logging_utility = logging.getLogger(__name__)
LOG = logging_utility


class _NotConfirmed(httpx.TransportError):
    """Core did not confirm a request about a call, twice. It may have taken it: the program is
    told, and nothing else is handed in for the call."""


@dataclass
class _Call:
    """A call of a function of the application, and its answer once the function has run.
    ``names`` are what an answer names the call by, and ``run_id`` its Run where the program did.
    """

    run_id: Optional[str]
    tool_name: Any
    arguments: Any
    names: Dict[str, Any]
    answer: Optional[str] = None
    #: How the call ends with its answer.
    status: Optional[str] = None


def _http_error(error: Exception) -> Optional[httpx.HTTPError]:
    """What went wrong between the SDK and Core, where *error* of one of its clients says so."""
    for one in (error, error.__cause__):
        if isinstance(one, httpx.HTTPError):
            return one
    return None


def _status_of(error: Exception) -> int:
    """The HTTP status that *error* stands for; 0 where there was none."""
    found = _http_error(error)
    return found.response.status_code if isinstance(found, httpx.HTTPStatusError) else 0


#: How a Run ends.
_OVER = (
    StatusEnum.completed.value,
    StatusEnum.failed.value,
    StatusEnum.cancelled.value,
    StatusEnum.expired.value,
)


def _state_of(run: Any) -> str:
    return str(getattr(run.status, "value", run.status))


def _not_confirmed(error: Exception) -> bool:
    """Whether Core may have taken a request that ended so: it failed, or gave no reply."""
    return isinstance(_http_error(error), httpx.TransportError) or (
        _status_of(error) >= 500
    )


class AgentRunProgress(_LedgerReadModel):
    """The progress of a Run as ``GET /v1/runs/{run_id}/harness`` answers it, with no content.

    A Run that is not in Agent Mode has its mode and status only.
    """

    object: str
    run_id: str
    agent_mode: bool
    status: str
    turn: Optional[int] = None
    turn_budget: Optional[int] = None
    attempt: Optional[int] = None
    attempts: Optional[int] = None
    epoch: Optional[Dict[str, Any]] = None
    lease: Optional[Dict[str, Any]] = None
    actions: Optional[Dict[str, Any]] = None
    last_checkpoint: Optional[Dict[str, Any]] = None
    failure: Optional[Dict[str, Any]] = None
    resumable: bool = False


#: Settings of a Run that are sent only when the caller sets them.
_LEFT_TO_CORE = (
    "temperature",
    "top_p",
    "tool_choice",
    "max_completion_tokens",
    "max_prompt_tokens",
    "parallel_tool_calls",
)


class RunsClient(BaseAPIClient):
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0,
        connect_timeout: float = 10.0,
        read_timeout: float = 30.0,
        write_timeout: float = 30.0,
    ):
        super().__init__(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            write_timeout=write_timeout,
        )
        #: The calls that the program's next try goes on with, by their Action.
        self._unfinished: Dict[str, _Call] = {}
        logging_utility.info("RunsClient ready at: %s", self.base_url)

    def create_run(
        self,
        assistant_id: str,
        thread_id: str,
        instructions: Optional[str] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        *,
        model: Optional[str] = None,
        response_format: str = "text",
        tool_choice: Optional[str] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        truncation_strategy: Optional[TruncationStrategy] = None,
        reasoning_effort: Optional[Union[str, ReasoningEffort]] = None,
    ) -> Any:
        """Create a Run. A setting that is left out is left to Core: the Assistant's
        ``temperature`` and ``top_p``, and no cap."""
        meta_data = meta_data or {}
        now = int(time.time())
        # Only what the caller set is sent: Core applies a Run's settings or refuses them.
        settings = {
            name: value
            for name, value in (
                ("tool_choice", tool_choice),
                ("temperature", temperature),
                ("top_p", top_p),
            )
            if value is not None
        }

        run_payload = ent_validator.RunCreate(
            id=UtilsInterface.IdentifierService.generate_run_id(),
            user_id=None,
            assistant_id=assistant_id,
            thread_id=thread_id,
            instructions=instructions,
            meta_data=meta_data,
            cancelled_at=None,
            completed_at=None,
            created_at=now,
            expires_at=now + 3600,
            failed_at=None,
            incomplete_details=None,
            last_error=None,
            model=model,
            object="run",
            required_action=None,
            response_format=response_format,
            started_at=None,
            status=ent_validator.RunStatus.pending,
            usage=None,
            truncation_strategy=truncation_strategy,
            reasoning_effort=reasoning_effort,
            **settings,
        )

        logging_utility.info(
            "Creating run for assistant_id=%s, thread_id=%s",
            assistant_id,
            thread_id,
        )

        try:
            payload_dict = run_payload.model_dump(mode="json", exclude_none=True)
            # The schema's own values of these are not the caller's: they are not sent.
            for name in _LEFT_TO_CORE:
                if name not in settings:
                    payload_dict.pop(name, None)
            resp = self.client.post("/v1/runs", json=payload_dict)
            resp.raise_for_status()
            run_out = ent_validator.Run(**resp.json())
            logging_utility.info(
                "Run created successfully: %s",
                run_out.id,
            )
            return run_out
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json(include_input=False))
            raise ValueError(f"Validation error: {e}") from e
        except httpx.HTTPStatusError:
            logging_utility.error("HTTP error during run creation")
            raise
        except Exception as e:
            logging_utility.error(
                "Unexpected error during run creation: %s",
                str(e),
            )
            raise

    def retrieve_run(self, run_id: str) -> Any:
        logging_utility.info("Retrieving run with id: %s", run_id)
        try:
            response = self.client.get(f"/v1/runs/{run_id}")
            response.raise_for_status()
            run_data = response.json()
            validated_run = ent_validator.RunReadDetailed(**run_data)
            return validated_run
        except (ValidationError, httpx.HTTPStatusError, Exception):
            raise

    def update_run_status(
        self,
        run_id: str,
        new_status: str,
    ) -> Any:
        logging_utility.info(
            "Updating run status for run_id=%s to %s",
            run_id,
            new_status,
        )
        update_data = {"status": new_status}
        try:
            validated_data = ent_validator.RunStatusUpdate(**update_data)
            response = self.client.put(
                f"/v1/runs/{run_id}/status",
                json=validated_data.dict(),
            )
            response.raise_for_status()
            return ent_validator.Run(**response.json())
        except Exception:
            raise

    def delete_run(self, run_id: str) -> Dict[str, Any]:
        logging_utility.info("Deleting run with id: %s", run_id)
        try:
            response = self.client.delete(f"/v1/runs/{run_id}")
            response.raise_for_status()
            return response.json()
        except Exception:
            raise

    def generate(
        self,
        run_id: str,
        model: str,
        prompt: str,
        stream: bool = False,
    ) -> Dict[str, Any]:
        try:
            run = self.retrieve_run(run_id)
            response = self.client.post(
                "/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": stream,
                    "context": run.meta_data.get("context", []),
                    "temperature": run.temperature,
                    "top_p": run.top_p,
                },
            )
            response.raise_for_status()
            return response.json()
        except Exception:
            raise

    def chat(
        self,
        run_id: str,
        model: str,
        messages: List[Dict[str, Any]],
        stream: bool = False,
    ) -> Dict[str, Any]:
        try:
            run = self.retrieve_run(run_id)
            response = self.client.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": messages,
                    "stream": stream,
                    "context": run.meta_data.get("context", []),
                    "temperature": run.temperature,
                    "top_p": run.top_p,
                },
            )
            response.raise_for_status()
            return response.json()
        except Exception:
            raise

    def cancel_run(self, run_id: str) -> Any:
        logging_utility.info("Cancelling run with id: %s", run_id)
        try:
            response = self.client.post(f"/v1/runs/{run_id}/cancel")
            response.raise_for_status()
            return ent_validator.Run(**response.json())
        except Exception:
            raise

    def steer(self, run_id: str, content: str) -> Dict[str, Any]:
        """Send a message to a coding Run while it works (steering, spec 016 tasks T079).

        Core keeps the message for the Run, which takes it in at its next turn boundary: after
        the results of the turn in progress and before its next model call, as a ``user`` message
        of its thread. The Run's stream then names it in a ``CodingSteeringEvent`` (``taken``);
        one that came after the Run's last turn is named ``left`` when the Run ends, and dropped.

        Only the owner of a coding Run that has not ended sends it messages: Core answers 404 for
        a Run that is not yours, 409 for one that does not use the coding tool or has ended, and
        409 while eight messages wait; a text is 1 to 8,192 characters. The answer is
        ``{"id": "steer_...", "run_id": ..., "waiting": n}``, whose ``id`` the event names.
        """
        if not isinstance(run_id, str) or not run_id or "/" in run_id:
            raise ValueError("run_id must be a Run's id.")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be the message's text.")
        response = self.client.post(
            f"/v1/runs/{run_id}/steering", json={"content": content}
        )
        response.raise_for_status()
        return response.json()

    def poll_and_execute_action(
        self,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        tool_executor: Callable[[str, Dict[str, Any]], str],
        actions_client: Any,
        messages_client: Any,
        timeout: float = 60.0,
        interval: float = 1.0,
    ) -> bool:
        if timeout <= 0 or interval <= 0:
            raise ValueError("Timeout and interval must be positive numbers.")

        if not callable(tool_executor):
            raise TypeError("tool_executor must be a callable function.")

        start_time = time.time()

        logging_utility.info(f"[SDK Helper] Monitoring run {run_id} for actions...")

        while (time.time() - start_time) < timeout:
            calls: List[_Call] = []

            try:
                left = self._left_over(run_id)
                state = "" if left else _state_of(self.retrieve_run(run_id))

                if state in _OVER:
                    return False

                if left:
                    calls = [left]
                elif state == StatusEnum.pending_action.value:
                    calls = [
                        self._named(action, run_id, thread_id, assistant_id)
                        for action in actions_client.get_pending_actions(run_id=run_id)
                    ]

            except Exception as e:
                logging_utility.error(
                    "[SDK Helper] Error polling run status: %s", loggable(e)
                )
                return False

            for call in calls:
                if not isinstance(call.tool_name, str):
                    logging_utility.error(
                        "[SDK Helper] action missing valid tool_name: %r",
                        call.tool_name,
                    )
                    return False

                try:
                    ended = self._handle(
                        call, tool_executor, actions_client, messages_client
                    )
                    return ended == StatusEnum.completed.value
                except ValueError as e:
                    if _status_of(e) != 409:
                        raise
                    # Another program has answered this call.

            time.sleep(interval)

        return False

    @staticmethod
    def _named(
        action: Dict[str, Any], run_id: str, thread_id: str, assistant_id: str
    ) -> _Call:
        """A call as Core names it to the programs that wait for one."""
        names = dict(
            thread_id=thread_id,
            tool_id=action["action_id"],
            tool_call_id=action.get("tool_call_id"),
            assistant_id=assistant_id,
        )
        return _Call(
            run_id, action.get("tool_name"), action.get("function_arguments"), names
        )

    @staticmethod
    def _ask(send: Callable[[], Any], what: str) -> None:
        """Send a request about a call, and the same one again where Core did not confirm it:
        it may have arrived, and Core takes it twice."""
        for again in (True, False):
            try:
                send()
                return
            except Exception as e:
                if not _not_confirmed(e):
                    raise
                if not again:
                    raise _NotConfirmed(f"Core did not confirm {what}: {e}") from e

    def _claim(self, actions_client: Any, action_id: str) -> None:
        """Say that the program runs a call. Core refuses that of a call that has its answer,
        which is then neither run nor answered."""
        self._ask(
            lambda: actions_client.update_action(
                action_id, status=StatusEnum.processing.value
            ),
            f"the claim of call {action_id}",
        )

    @staticmethod
    def _run(tool_executor: Callable[[str, Dict[str, Any]], str], call: _Call) -> None:
        """Run the application's function: the answer is what it returned, or its error."""
        arguments = call.arguments if isinstance(call.arguments, dict) else {}
        try:
            answer = tool_executor(call.tool_name, arguments)
            if not isinstance(answer, str):
                answer = json.dumps(answer)
            call.answer, call.status = answer, StatusEnum.completed.value
        except Exception as e:
            call.answer = json.dumps({"error": f"Error for '{call.tool_name}': {e}"})
            call.status = StatusEnum.failed.value

    def _hand_in(self, messages_client: Any, call: _Call) -> None:
        """Hand in the answer to a call."""
        try:
            self._ask(
                lambda: messages_client.submit_tool_output(
                    content=call.answer, role="tool", **call.names
                ),
                f"the answer to call {call.names['tool_id']}",
            )
        except Exception as e:
            # The SDK or Core refuses what the function returned, or it says nothing about that.
            refused = _http_error(e) is None or _status_of(e) in (400, 413, 422)
            if call.status == StatusEnum.failed.value or not refused:
                raise
            # The model learns why it does not read the result.
            call.answer = json.dumps({"error": f"The result was refused: {e}"})
            call.status = StatusEnum.failed.value
            self._hand_in(messages_client, call)

    def _handle(
        self,
        call: _Call,
        tool_executor: Callable[[str, Dict[str, Any]], str],
        actions_client: Any,
        messages_client: Any,
    ) -> Optional[str]:
        """Claim a call, run the application's function for it and hand in the answer. Says how
        the call ended.

        Where Core did not confirm the claim or the answer, or does not take it now (a key that
        is no longer valid, too many requests), the call is kept: the program's next try goes on
        from there, and a function that has run does not run again."""
        action_id = call.names["tool_id"]
        self._unfinished.pop(action_id, None)
        try:
            if call.answer is None:
                self._claim(actions_client, action_id)
                self._run(tool_executor, call)
            self._hand_in(messages_client, call)
        except Exception as e:
            if _not_confirmed(e) or _status_of(e) in (401, 429):
                self._unfinished[action_id] = call
            raise
        return call.status

    def _left_over(self, run_id: str) -> Optional[_Call]:
        """A call of the Run that an earlier try did not bring to its end. Where the function has
        not run yet, it no longer does once the Run is over."""
        for action_id, call in list(self._unfinished.items()):
            if call.run_id != run_id:
                continue
            if call.answer is None and _state_of(self.retrieve_run(run_id)) in _OVER:
                self._unfinished.pop(action_id, None)
                continue
            return call
        return None

    def _execute(
        self,
        call: _Call,
        tool_executor: Callable[[str, Dict[str, Any]], str],
        actions_client: Any,
        messages_client: Any,
    ) -> bool:
        """Bring a call to its end, and record how it ended."""
        action_id = call.names["tool_id"]
        call = self._unfinished.get(action_id, call)
        ended = self._handle(call, tool_executor, actions_client, messages_client)
        self._record_end(actions_client, action_id, ended)
        return True

    @staticmethod
    def _record_end(actions_client: Any, action_id: str, status: Optional[str]) -> None:
        """Record how a call ended whose answer Core has.

        The Run goes on with that answer. So a failure here is no failure of the call: an error
        would be a second answer, and Core refuses one.
        """
        try:
            actions_client.update_action(action_id, status=status)
        except Exception as e:
            logging_utility.warning(
                "[SDK Helper] Call %s is answered, but not recorded as %s: %s",
                action_id,
                status,
                loggable(e),
            )

    def execute_pending_action(
        self,
        run_id: str,
        thread_id: str,
        assistant_id: str,
        tool_executor: Callable[[str, Dict[str, Any]], str],
        actions_client: Any,
        messages_client: Any,
        streamed_args: Dict[str, Any],
        action_id: str,
        tool_name: str,
        tool_call_id: Optional[str] = None,
    ) -> bool:
        """Run the application's function for a call of the model and hand in its answer.

        True once Core has the answer, an error of the function included. Where Core does not
        confirm it this raises ``httpx.TransportError`` and can be called again: the function
        runs once."""
        names = dict(
            thread_id=thread_id,
            tool_id=action_id,
            tool_call_id=tool_call_id,
            assistant_id=assistant_id,
        )
        return self._execute(
            _Call(run_id, tool_name, streamed_args, names),
            tool_executor,
            actions_client,
            messages_client,
        )

    def execute_delegated_action(
        self,
        tool_name: str,
        args: Dict[str, Any],
        action_id: str,
        thread_id: str,
        assistant_id: str,
        tool_executor: Callable[[str, Dict[str, Any]], str],
        actions_client: Any,
        messages_client: Any,
        tool_call_id: Optional[str] = None,
    ) -> bool:
        """As ``execute_pending_action``, also for the call of an agent that works for another."""
        names = dict(
            thread_id=thread_id,
            tool_id=action_id,
            tool_call_id=tool_call_id,
            assistant_id=assistant_id,
        )
        return self._execute(
            _Call(None, tool_name, args, names),
            tool_executor,
            actions_client,
            messages_client,
        )

    def watch_run_events(
        self,
        run_id: str,
        tool_executor: Callable[[str, dict], str],
        actions_client: Any,
        messages_client: Any,
        assistant_id: str,
        thread_id: str,
    ) -> None:
        """Wait until the Run calls a function of the application, and answer that call."""
        call = self._left_over(run_id)
        if call is None:
            with self.client.stream(
                "GET",
                f"/v1/runs/{run_id}/events",
                timeout=httpx.Timeout(60, connect=10),
            ) as response:
                response.raise_for_status()
                for event in SSEClient(response.iter_bytes()).events():
                    if event.event == "action_required":
                        action = json.loads(event.data)
                        call = self._named(action, run_id, thread_id, assistant_id)
                        break
        if call is not None:
            self._execute(call, tool_executor, actions_client, messages_client)

    def list_runs(
        self,
        thread_id: str,
        limit: int = 20,
        order: str = "asc",
    ) -> Any:
        params: Dict[str, Union[str, int]] = {
            "limit": limit,
            "order": order if order in ("asc", "desc") else "asc",
        }

        resp = self.client.get(
            f"/v1/threads/{thread_id}/runs",
            params=params,
        )
        resp.raise_for_status()
        payload = resp.json()

        if isinstance(payload, dict) and "data" in payload:
            return ent_validator.RunListResponse(**payload)

        runs = [ent_validator.Run(**item) for item in payload]

        return ent_validator.RunListResponse(
            object="list",
            data=runs,
            has_more=False,
        )

    def list_all_runs(
        self,
        limit: int = 20,
        order: str = "asc",
        *,
        status: Optional[Union[str, StatusEnum]] = None,
    ) -> Any:
        """List runs owned by the authenticated user, optionally by status.

        Core applies the status filter before the limit. The filter requires
        a Core version that supports the status query parameter.
        """
        params: Dict[str, Union[str, int]] = {
            "limit": limit,
            "order": order if order in ("asc", "desc") else "asc",
        }

        if status is not None:
            params["status"] = StatusEnum(status).value

        resp = self.client.get(
            "/v1/runs",
            params=params,
        )
        resp.raise_for_status()
        payload = resp.json()

        if isinstance(payload, dict) and "data" in payload:
            return ent_validator.RunListResponse(**payload)

        runs = [ent_validator.Run(**item) for item in payload]

        return ent_validator.RunListResponse(
            object="list",
            data=runs,
            has_more=False,
        )

    # ================================================================
    # DURABLE EXECUTION LEDGER — OWNER-SCOPED READS
    # ================================================================

    def get_execution(
        self,
        run_id: str,
        limit: int = 50,
        after: Optional[str] = None,
    ) -> ExecutionPage:
        """Return typed execution epochs and their actor snapshots.

        Use page.next_cursor as `after` to fetch the next page.
        """
        params: Dict[str, Union[str, int]] = {"limit": limit}

        if after is not None:
            params["after"] = after

        response = self.client.get(
            f"/v1/runs/{run_id}/execution",
            params=params,
        )
        response.raise_for_status()
        return ExecutionPage.model_validate(response.json())

    def get_progress(self, run_id: str) -> AgentRunProgress:
        """How far an Agent Mode Run has got: turn, attempt, lease, Actions, checkpoint."""
        response = self.client.get(f"/v1/runs/{run_id}/harness")
        response.raise_for_status()
        return AgentRunProgress.model_validate(response.json())

    def list_delegations(
        self,
        run_id: str,
        limit: int = 50,
        after: Optional[str] = None,
    ) -> DelegationPage:
        """Return typed parent Action -> child Run delegation links."""
        params: Dict[str, Union[str, int]] = {"limit": limit}

        if after is not None:
            params["after"] = after

        response = self.client.get(
            f"/v1/runs/{run_id}/delegations",
            params=params,
        )
        response.raise_for_status()
        return DelegationPage.model_validate(response.json())

    def list_execution_events(
        self,
        run_id: str,
        limit: int = 50,
        after: Optional[int] = None,
    ) -> ExecutionEventPage:
        """Return typed forensic event metadata for an owned root Run.

        Evidence references are intentionally redacted by Core.
        """
        params: Dict[str, Union[str, int]] = {"limit": limit}

        if after is not None:
            params["after"] = after

        response = self.client.get(
            f"/v1/runs/{run_id}/execution-events",
            params=params,
        )
        response.raise_for_status()
        return ExecutionEventPage.model_validate(response.json())

    # ================================================================
    # EXISTING FIELD UPDATE METHOD
    # ================================================================

    def update_run_fields(
        self,
        run_id: str,
        **kwargs,
    ) -> Any:
        logging_utility.info(
            "Patching run %s fields: %s",
            run_id,
            list(kwargs.keys()),
        )

        try:
            resp = self.client.patch(
                f"/v1/runs/{run_id}/fields",
                json=kwargs,
            )
            resp.raise_for_status()
            return ent_validator.Run(**resp.json())
        except Exception:
            raise
