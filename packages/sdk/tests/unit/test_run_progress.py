"""The SDK's read of an Agent Mode Run's progress (``GET /v1/runs/{run_id}/harness``)."""

import httpx
import pytest

from projectdavid.clients.runs import RunsClient

ANSWERS = [
    {
        "object": "agent_run.progress",
        "run_id": "run_1",
        "agent_mode": True,
        "status": "in_progress",
        "turn": 3,
        "turn_budget": 200,
        "attempt": 1,
        "attempts": 1,
        "epoch": {"id": "epoch_1", "state": "running"},
        "lease": {"state": "held", "seconds_since_seen": 2},
        "actions": {"completed": 2},
        "last_checkpoint": None,
        "failure": None,
        "resumable": False,
    },
    {
        "object": "agent_run.progress",
        "run_id": "run_1",
        "agent_mode": False,
        "status": "completed",
    },
]


@pytest.mark.parametrize("answer", ANSWERS, ids=["agent", "ordinary"])
def test_the_progress_of_a_run_is_read(answer):
    seen: list = []

    def core(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json=answer)

    client = RunsClient(base_url="http://core.invalid", api_key="key")
    client.client = httpx.Client(
        base_url="http://core.invalid", transport=httpx.MockTransport(core)
    )

    progress = client.get_progress("run_1")

    assert seen == [("GET", "/v1/runs/run_1/harness")]
    assert progress.agent_mode is answer["agent_mode"]
    assert progress.status == answer["status"]
    assert progress.turn == answer.get("turn")
    assert progress.actions == answer.get("actions")


def test_the_progress_of_another_accounts_run_is_an_error():
    client = RunsClient(base_url="http://core.invalid", api_key="key")
    client.client = httpx.Client(
        base_url="http://core.invalid",
        transport=httpx.MockTransport(lambda request: httpx.Response(404, json={})),
    )
    with pytest.raises(httpx.HTTPStatusError):
        client.get_progress("run_of_another")
