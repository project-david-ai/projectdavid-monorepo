"""SDK and published-language consistency: run monitoring and the lifecycle vocabulary."""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest
from projectdavid_common.schemas.runs_schema import RunStatus
from projectdavid_orm.enums import StatusEnum
from src.api.entities_api.services import (
    account_erasure,
    execution_lifecycle_reconciler,
)
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.services.runs_service import TERMINAL_RUN_STATUSES

WIRE_TERMINAL = {"completed", "failed", "cancelled", "expired"}

# The published run statuses that end nothing and ask for nothing; a new status joins them.
NOT_FINAL = sorted(
    {status.value for status in RunStatus} - WIRE_TERMINAL - {"action_required"}
)
assert NOT_FINAL, "the proof of the statuses that are not final would be empty"

# One pending action as Core's GET /v1/actions/pending/{run_id} returns it.
PENDING_ACTIONS = [
    {
        "action_id": "act_1",
        "tool_call_id": "call_1",
        "action_status": "pending",
        "function_arguments": {"city": "Accra"},
        "tool_name": "get_weather",
        "run_id": "run_1",
        "run_status": "action_required",
    }
]


@pytest.mark.invariant("INV-ARC-02")
def test_the_run_lifecycle_vocabulary_is_one_language_across_contexts():
    # The wire value of "waiting for the client" is the same everywhere.
    assert (
        RunStatus.pending_action.value
        == StatusEnum.pending_action.value
        == "action_required"
    )
    # Every context that asks "is this run finished?" uses the same set.
    assert {status.value for status in TERMINAL_RUN_STATUSES} == WIRE_TERMINAL
    assert set(ExecutionLedgerService.TERMINAL_EPOCH_STATES) == WIRE_TERMINAL
    assert set(execution_lifecycle_reconciler.TERMINAL) == WIRE_TERMINAL
    assert set(account_erasure.TERMINAL) == WIRE_TERMINAL
    assert WIRE_TERMINAL <= {status.value for status in RunStatus}


class _RunsClient:
    """Serves a scripted status sequence, then stops the monitor."""

    def __init__(self, statuses, stop):
        self._statuses = list(statuses)
        self._stop = stop
        self.calls = 0

    def retrieve_run(self, run_id):
        self.calls += 1
        if not self._statuses or self.calls > 20:
            self._stop()
            raise RuntimeError("script exhausted: the monitor never stopped by itself")
        status = self._statuses.pop(0)
        return SimpleNamespace(
            status=status, dict=lambda: {"id": run_id, "status": status}
        )


def _published(status):
    """The string a status is published as, whether it is a string or an enum member."""
    return getattr(status, "value", status)


def _watch(monkeypatch, statuses, *, as_enum):
    """Run the SDK monitor over a scripted run and return what its callbacks saw."""
    module = importlib.import_module("projectdavid.utils.run_monitor")
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    if as_enum:
        statuses = [RunStatus(value) for value in statuses]

    seen = {"change": [], "complete": [], "action": [], "error": []}
    monitor = module.HttpRunMonitor(
        run_id="run_1",
        runs_client=None,
        actions_client=SimpleNamespace(
            get_pending_actions=lambda run_id: PENDING_ACTIONS
        ),
        on_status_change=lambda run_id, new, old, data: seen["change"].append(
            (_published(old), _published(new))
        ),
        on_complete=lambda run_id, status, data: seen["complete"].append(
            _published(status)
        ),
        on_error=lambda run_id, message: seen["error"].append(message),
        on_action_required=lambda run_id, data, actions: seen["action"].append(actions),
        check_interval=0,
        initial_delay=0,
    )
    monitor.runs_client = _RunsClient(statuses, monitor._stop_event.set)
    monitor._monitor_loop()
    return seen


AS_STRING_OR_ENUM = pytest.mark.parametrize(
    "as_enum", [False, True], ids=["wire-strings", "enum-values"]
)


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
def test_the_sdk_monitor_observes_action_required_and_completion(monkeypatch, as_enum):
    script = ["queued", "in_progress", "action_required", "completed"]
    seen = _watch(monkeypatch, script, as_enum=as_enum)

    assert seen["action"] == [PENDING_ACTIONS], seen
    assert seen["complete"] == ["completed"], seen
    assert seen["error"] == [], seen
    # Every published status is reported once, in order, and only the last one ends it.
    assert [new for old, new in seen["change"]] == script, seen


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
@pytest.mark.parametrize("final", sorted(WIRE_TERMINAL))
def test_the_sdk_monitor_completes_on_every_terminal_status(
    monkeypatch, final, as_enum
):
    seen = _watch(monkeypatch, ["queued", "in_progress", final], as_enum=as_enum)

    assert seen["complete"] == [final], seen
    assert seen["action"] == [], seen
    assert seen["error"] == [], seen


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
@pytest.mark.parametrize("status", NOT_FINAL)
def test_the_sdk_monitor_keeps_watching_through_every_status_that_is_not_final(
    monkeypatch, status, as_enum
):
    seen = _watch(monkeypatch, [status, "completed"], as_enum=as_enum)

    assert seen["complete"] == ["completed"], seen
    assert seen["action"] == [], seen
    assert seen["error"] == [], seen


# --- INV-SDK-03: what a model writes is not a platform event ----------------------------------

# One frame of each kind that asks for something or announces something, as Core sends it.
CORE_FRAMES = {
    "a tool call": {"type": "tool_call_manifest", "tool": "send", "args": {"to": "x"}},
    "a shell's file": {
        "stream_type": "shell",
        "chunk": {"type": "computer_file", "filename": "a", "url": "https://a.example"},
    },
    "a program's file": {
        "stream_type": "code_execution",
        "chunk": {
            "type": "code_interpreter_file",
            "filename": "a",
            "file_id": "file_1",
        },
    },
    "a failed run": {"type": "error", "message": "it stopped"},
}


def _events(frames):
    """What an application gets from ``stream_events`` for these frames of the wire."""
    from projectdavid.clients.synchronous_inference_wrapper import (
        SynchronousInferenceStream,
    )

    class Inference:
        async def stream_inference_response(self, **kwargs):
            for frame in frames:
                yield json.loads(json.dumps(frame))

    stream = SynchronousInferenceStream(Inference())
    stream.setup(
        thread_id="thread_1", assistant_id=None, message_id="msg_1", run_id="run_1"
    )
    return list(stream.stream_events(model="any"))


@pytest.mark.invariant("INV-SDK-03")
@pytest.mark.parametrize("frame", CORE_FRAMES.values(), ids=CORE_FRAMES.keys())
def test_reply_text_that_looks_like_an_event_stays_text(frame):
    text = json.dumps(frame)

    (event,) = _events([{"type": "content", "content": text}])

    assert type(event).__name__ == "ContentEvent"
    assert event.content == text


@pytest.mark.invariant("INV-SDK-03")
@pytest.mark.parametrize("frame", CORE_FRAMES.values(), ids=CORE_FRAMES.keys())
def test_a_frame_of_cores_own_arrives_as_its_event(frame):
    from src.api.entities_api.routers.inference_router import _frame_chunk

    # Core's handlers write their frames as strings: the stream carries each as it is,
    # never as the text of a reply.
    sent = _frame_chunk(json.dumps(frame), "run_1")
    assert json.loads(sent.removeprefix("data: ")) == frame

    (event,) = _events([frame])

    assert type(event).__name__ != "ContentEvent"
