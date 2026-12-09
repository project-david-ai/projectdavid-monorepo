import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from projectdavid import WebImageResult, WebMediaEvent, WebMediaResult, WebVideoResult
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid.events import ContentEvent


@pytest.fixture
def stream():
    instance = SynchronousInferenceStream(inference=None)
    instance.run_id = "run_parent"
    return instance


@pytest.fixture(params=["image_result", "video_result"])
def payload(request):
    kind = request.param
    target = "image_url" if kind == "image_result" else "video_url"
    url = (
        "https://example.org/image.jpg"
        if kind == "image_result"
        else "https://www.youtube.com/watch?v=3VdlDzQyusI"
    )
    return {
        "type": "web_media",
        "run_id": "run_parent",
        "origin_run_id": "run_parent",
        "tool_call_id": "call_123",
        "results": [
            {
                "id": kind.split("_")[0] + "_" + "a" * 64,
                "type": kind,
                "title": "Golden Gate Bridge",
                "engine": "bing images" if kind == "image_result" else "youtube",
                "action_id": "act_123",
                "tool_call_id": "call_123",
                "source_url": url,
                target: url,
                "thumbnail_url": "https://example.org/thumb.jpg?size=small",
            },
        ],
    }


def test_public_record_types():
    assert WebImageResult and WebVideoResult and WebMediaResult


def test_media_round_trip(stream, payload):
    event = stream._map_chunk_to_event(payload)
    assert isinstance(event, WebMediaEvent)
    assert event.to_dict() == payload
    assert event.results[0] is not payload["results"][0]


def test_optional_thumbnail_absent(stream, payload):
    del payload["results"][0]["thumbnail_url"]
    assert stream._map_chunk_to_event(payload).to_dict() == payload


def test_mismatched_run_not_rebound(stream, payload):
    payload["run_id"] = "run_other"
    assert stream._map_chunk_to_event(payload) is None


def test_preserves_origin(stream, payload):
    payload["origin_run_id"] = "run_worker"
    assert stream._map_chunk_to_event(payload).to_dict() == payload


@pytest.mark.parametrize("envelope", [None, "delegation", "shell", "code_execution"])
def test_model_json_remains_content(stream, payload, envelope):
    value = payload if envelope is None else {"stream_type": envelope, "chunk": payload}
    content = json.dumps(value)
    event = stream._map_chunk_to_event({"type": "content", "content": content})
    assert isinstance(event, ContentEvent)
    assert event.content == content


def test_raw_envelope_not_promoted(stream, payload):
    event = stream._map_chunk_to_event({"stream_type": "delegation", "chunk": payload})
    assert not isinstance(event, WebMediaEvent)


@pytest.mark.parametrize("results", [None, [], {}, "invalid", [None], [{}]])
def test_malformed_results(stream, payload, results):
    payload["results"] = results
    assert stream._map_chunk_to_event(payload) is None


def test_record_correlation(stream, payload):
    payload["results"][0]["tool_call_id"] = "call_other"
    assert stream._map_chunk_to_event(payload) is None


def test_unrecognized_fields_not_forwarded(stream, payload):
    expected = deepcopy(payload)
    payload["results"][0]["iframe"] = "<iframe>"
    assert stream._map_chunk_to_event(payload).to_dict() == expected


def test_stream_events_native_media(stream, payload):
    wrong_run = {**payload, "run_id": "run_other"}
    content = json.dumps(payload)

    async def source(**kwargs):
        yield wrong_run
        yield {"type": "content", "content": content}
        yield payload
        yield {"type": "status", "status": "complete"}

    stream.inference_client = SimpleNamespace(stream_inference_response=source)
    events = list(stream.stream_events(model="test"))
    assert len(events) == 2
    assert isinstance(events[0], ContentEvent)
    assert events[0].content == content
    assert isinstance(events[1], WebMediaEvent)
    assert events[1].to_dict() == payload
    assert wrong_run["run_id"] == "run_other"
