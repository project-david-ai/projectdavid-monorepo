"""HttpRunMonitor compares run statuses as the strings the server publishes.

The server publishes the *values* of ``StatusEnum``; the member ``pending_action`` is
published as ``"action_required"``. A run read carries its status as an enum member, and a
stand-in may carry a plain string, so both are exercised.
"""

from types import SimpleNamespace

import pytest
from projectdavid_common.schemas.runs_schema import RunStatus
from projectdavid_common.validation import StatusEnum

from projectdavid.utils import run_monitor
from projectdavid.utils.run_monitor import HttpRunMonitor

TERMINAL = ["cancelled", "completed", "expired", "failed"]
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

as_string_or_enum = pytest.mark.parametrize(
    "as_enum", [False, True], ids=["strings", "enum-members"]
)


class ScriptedRuns:
    """Serves one status per poll; a poll past the script is a test failure."""

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.polls = 0

    def retrieve_run(self, run_id):
        self.polls += 1
        if self.polls > len(self.statuses):
            raise AssertionError("the monitor kept polling after the script ended")
        status = self.statuses[self.polls - 1]
        return SimpleNamespace(
            status=status, dict=lambda: {"id": run_id, "status": status}
        )


def watch(
    monkeypatch,
    statuses,
    *,
    as_enum=False,
    actions=None,
    on_action=True,
    action_error=None,
):
    """Run the monitor loop over a scripted run; return what its callbacks received."""
    monkeypatch.setattr(run_monitor.time, "sleep", lambda seconds: None)
    if as_enum:
        statuses = [RunStatus(value) for value in statuses]

    seen = SimpleNamespace(change=[], complete=[], action=[], error=[], fetched=0)

    def get_pending_actions(run_id):
        seen.fetched += 1
        if actions is not None:
            return actions(run_id)
        return PENDING_ACTIONS

    def record_action(run_id, data, found):
        seen.action.append((data["status"], found))
        if action_error is not None:
            raise action_error

    runs = ScriptedRuns(statuses)
    monitor = HttpRunMonitor(
        run_id="run_1",
        runs_client=runs,
        actions_client=SimpleNamespace(get_pending_actions=get_pending_actions),
        on_status_change=lambda run_id, new, old, data: seen.change.append((new, old)),
        on_complete=lambda run_id, status, data: seen.complete.append(
            (status, data["status"])
        ),
        on_error=lambda run_id, message: seen.error.append(message),
        on_action_required=record_action if on_action else None,
        check_interval=0,
        initial_delay=0,
    )
    monitor._monitor_loop()
    seen.polls = runs.polls
    return seen


def test_the_comparison_constants_are_the_published_strings():
    assert HttpRunMonitor.ACTION_REQUIRED_STATUS == "action_required"
    assert HttpRunMonitor.ACTION_REQUIRED_STATUS == StatusEnum.pending_action.value
    assert HttpRunMonitor.TERMINAL_STATUSES == frozenset(TERMINAL)
    published = {member.value for member in StatusEnum}
    assert HttpRunMonitor.TERMINAL_STATUSES <= published
    assert HttpRunMonitor.ACTION_REQUIRED_STATUS in published


@as_string_or_enum
def test_a_run_that_waits_for_the_client_reports_its_pending_actions(
    monkeypatch, as_enum
):
    seen = watch(
        monkeypatch,
        ["queued", "in_progress", "action_required", "completed"],
        as_enum=as_enum,
    )

    assert seen.fetched == 1
    assert [found for _, found in seen.action] == [PENDING_ACTIONS]
    assert [status for status, _ in seen.action] == ["action_required"]
    assert [status for status, _ in seen.complete] == ["completed"]
    assert seen.error == []
    assert seen.polls == 4


@as_string_or_enum
@pytest.mark.parametrize("final", TERMINAL)
def test_every_terminal_status_completes_the_monitor(monkeypatch, final, as_enum):
    seen = watch(monkeypatch, ["in_progress", final], as_enum=as_enum)

    assert [status for status, _ in seen.complete] == [final]
    assert seen.polls == 2
    assert seen.fetched == 0
    assert seen.error == []


@as_string_or_enum
def test_the_completion_callback_receives_the_status_as_the_run_carried_it(
    monkeypatch, as_enum
):
    seen = watch(monkeypatch, ["completed"], as_enum=as_enum)

    status, _ = seen.complete[0]
    assert status == "completed"
    assert type(status) is (RunStatus if as_enum else str)


@pytest.mark.parametrize(
    "status", ["queued", "in_progress", "pending", "processing", "retrying"]
)
def test_other_statuses_neither_ask_for_actions_nor_end_the_monitor(
    monkeypatch, status
):
    seen = watch(monkeypatch, [status, status, "completed"])

    assert seen.fetched == 0
    assert seen.action == []
    assert [s for s, _ in seen.complete] == ["completed"]
    assert seen.polls == 3


def test_a_status_is_reported_once_whatever_form_it_arrives_in(monkeypatch):
    seen = watch(
        monkeypatch,
        ["queued", RunStatus.queued, StatusEnum.queued, "in_progress", "completed"],
    )

    assert seen.change == [
        ("queued", None),
        ("in_progress", "queued"),
        ("completed", "in_progress"),
    ]


def test_each_poll_that_finds_the_run_waiting_reports_the_actions_still_pending(
    monkeypatch,
):
    # The monitor is level-triggered: a client that has not answered is told again.
    seen = watch(
        monkeypatch, ["in_progress", "action_required", "action_required", "completed"]
    )

    assert seen.fetched == 2
    assert [status for status, _ in seen.action] == ["action_required"] * 2
    assert [status for status, _ in seen.complete] == ["completed"]


def test_without_an_action_callback_pending_actions_are_not_fetched(monkeypatch):
    seen = watch(monkeypatch, ["action_required", "completed"], on_action=False)

    assert seen.fetched == 0
    assert [s for s, _ in seen.complete] == ["completed"]
    assert seen.error == []


def test_a_failure_fetching_actions_is_reported_and_the_monitor_keeps_polling(
    monkeypatch,
):
    def fail(run_id):
        raise RuntimeError("actions unavailable")

    seen = watch(monkeypatch, ["action_required", "completed"], actions=fail)

    assert seen.error == ["Error fetching actions: actions unavailable"]
    assert seen.action == []
    assert [s for s, _ in seen.complete] == ["completed"]


def test_a_failure_in_the_action_callback_is_reported_and_the_monitor_keeps_polling(
    monkeypatch,
):
    # The fetch of the pending actions and the callback share one error path.
    seen = watch(
        monkeypatch,
        ["action_required", "completed"],
        action_error=RuntimeError("handler failed"),
    )

    assert seen.error == ["Error fetching actions: handler failed"]
    assert [found for _, found in seen.action] == [PENDING_ACTIONS]
    assert [status for status, _ in seen.complete] == ["completed"]


def test_a_failed_poll_is_reported_once_and_ends_the_monitor(monkeypatch):
    monkeypatch.setattr(run_monitor.time, "sleep", lambda seconds: None)
    errors = []

    class Unreachable:
        def retrieve_run(self, run_id):
            raise ConnectionError("core is down")

    monitor = HttpRunMonitor(
        run_id="run_1",
        runs_client=Unreachable(),
        actions_client=None,
        on_status_change=lambda *args: None,
        on_complete=lambda *args: errors.append("completed"),
        on_error=lambda run_id, message: errors.append(message),
        check_interval=0,
        initial_delay=0,
    )
    monitor._monitor_loop()

    assert errors == ["Run monitoring error: core is down"]
