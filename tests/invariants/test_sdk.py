"""SDK and published-language consistency: run monitoring and the lifecycle vocabulary."""

from __future__ import annotations

import importlib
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

from invariant_support import gap

WIRE_TERMINAL = {"completed", "failed", "cancelled", "expired"}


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


@pytest.mark.invariant("PI-11")
@gap(
    "GAP-09",
    "the SDK run monitor never recognises action_required or a terminal status",
)
@pytest.mark.parametrize("as_enum", [False, True], ids=["wire-strings", "enum-values"])
def test_the_sdk_monitor_observes_action_required_and_completion(monkeypatch, as_enum):
    module = importlib.import_module("projectdavid.utils.run_monitor")
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    script = ["queued", "in_progress", "action_required", "completed"]
    if as_enum:
        script = [RunStatus(value) for value in script]

    events = {"complete": [], "action": [], "error": []}
    monitor = module.HttpRunMonitor(
        run_id="run_1",
        runs_client=None,
        actions_client=SimpleNamespace(
            get_pending_actions=lambda run_id: [{"id": "act_1"}]
        ),
        on_status_change=lambda *args: None,
        on_complete=lambda run_id, status, data: events["complete"].append(str(status)),
        on_error=lambda run_id, message: events["error"].append(message),
        on_action_required=lambda run_id, data, actions: events["action"].append(
            actions
        ),
        check_interval=0,
        initial_delay=0,
    )
    monitor.runs_client = _RunsClient(script, monitor._stop_event.set)
    monitor._monitor_loop()

    assert events["action"] == [[{"id": "act_1"}]], events
    assert len(events["complete"]) == 1 and events["complete"][0].endswith(
        "completed"
    ), events
    assert events["error"] == [], events
