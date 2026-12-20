"""Messages to a working coding Run (spec 016 tasks T079, steering)."""

import json

import httpx
import pytest

from projectdavid import CodingSteeringEvent
from projectdavid.clients.runs import RunsClient
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)


def _client(handler):
    client = RunsClient(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_a_message_is_posted_to_the_runs_steering_route():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(
            202, json={"id": "steer_1", "run_id": "run_1", "waiting": len(seen)}
        )

    client = _client(handler)
    assert client.steer("run_1", "use pytest -x") == {
        "id": "steer_1",
        "run_id": "run_1",
        "waiting": 1,
    }
    assert seen == [("POST", "/v1/runs/run_1/steering", {"content": "use pytest -x"})]


@pytest.mark.parametrize(
    "status, detail",
    [
        (404, "Run not found."),
        (409, "Only a coding Run that has not ended takes messages."),
        (503, "Messages to a Run are not available now."),
    ],
)
def test_cores_refusal_reaches_the_caller(status, detail):
    def handler(_request):
        return httpx.Response(status, json={"detail": detail})

    with pytest.raises(httpx.HTTPStatusError) as raised:
        _client(handler).steer("run_1", "use pytest -x")
    assert raised.value.response.status_code == status


@pytest.mark.parametrize(
    "run_id, content, named",
    [
        ("", "text", "run_id"),
        ("run_1/../cancel", "text", "run_id"),
        (None, "text", "run_id"),
        ("run_1", "", "content"),
        ("run_1", "   \n", "content"),
        ("run_1", None, "content"),
    ],
)
def test_a_run_or_a_text_that_is_not_one_is_refused_before_any_request(
    run_id, content, named
):
    def handler(_request):
        raise AssertionError("no request may be sent")

    with pytest.raises(ValueError, match=named):
        _client(handler).steer(run_id, content)


@pytest.fixture
def stream():
    instance = SynchronousInferenceStream(inference=None)
    instance.run_id = "run_1"
    return instance


def test_the_frame_names_the_messages_a_boundary_took_in_or_the_run_left(stream):
    taken = stream._map_chunk_to_event(
        {
            "type": "coding_steering",
            "run_id": "run_1",
            "action_id": None,
            "status": "taken",
            "ids": ["steer_1", "steer_2"],
        }
    )
    assert isinstance(taken, CodingSteeringEvent)
    assert (taken.run_id, taken.status, taken.ids) == (
        "run_1",
        "taken",
        ["steer_1", "steer_2"],
    )
    assert taken.to_dict()["type"] == "coding_steering"

    left = stream._map_chunk_to_event(
        {
            "type": "coding_steering",
            "run_id": "run_1",
            "status": "left",
            "ids": ["steer_3"],
        }
    )
    assert (left.status, left.ids) == ("left", ["steer_3"])


def test_a_frame_of_the_wrong_shape_keeps_only_well_typed_values(stream):
    event = stream._map_chunk_to_event(
        {
            "type": "coding_steering",
            "run_id": "run_1",
            "status": 1,
            "ids": ["a", 2, None],
        }
    )
    assert isinstance(event, CodingSteeringEvent)
    assert (event.status, event.ids) == ("", ["a"])
    bare = stream._map_chunk_to_event(
        {"type": "coding_steering", "run_id": "run_1", "ids": "steer_1"}
    )
    assert bare.ids == [] and bare.status == ""
