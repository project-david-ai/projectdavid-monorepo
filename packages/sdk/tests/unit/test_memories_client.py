"""Memory across sessions, the client's side (Core's spec 020)."""

import json

import httpx
import pytest

from projectdavid import Entity, MemoryStatusEvent
from projectdavid.clients.memories_client import MemoriesClient
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid.clients.threads_client import ThreadsClient

NOTE = {
    "id": "mem_1",
    "object": "memory",
    "end_user": "ada",
    "content": "Prefers metric units.",
    "assistant_id": "asst_1",
    "thread_id": "thread_1",
    "created_at": 1790000000,
}


def _client(cls, handler):
    client = cls(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_the_entity_offers_the_client():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert isinstance(entity.memories, MemoriesClient)
    assert entity.memories is entity.memories


def test_notes_are_listed_and_deleted_by_the_routes_of_core():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [NOTE],
                    "has_more": False,
                    "last_id": "mem_1",
                },
            )
        if request.url.path == "/v1/memories":
            return httpx.Response(200, json={"object": "memory.deleted", "deleted": 2})
        return httpx.Response(
            200, json={"id": "mem_1", "object": "memory.deleted", "deleted": True}
        )

    with _client(MemoriesClient, handler) as client:
        page = client.list_memories(end_user="ada", limit=5, after="mem_0")
        assert [note.content for note in page.data] == ["Prefers metric units."]
        assert page.last_id == "mem_1" and not page.has_more
        client.list_memories()
        assert client.delete_memory("mem_1").deleted
        assert client.delete_memories(end_user="ada").deleted == 2
        assert client.delete_memories(delete_all=True).deleted == 2

    assert seen == [
        (
            "GET",
            "/v1/memories",
            {"limit": "5", "end_user": "ada", "after": "mem_0"},
        ),
        ("GET", "/v1/memories", {"limit": "20"}),
        ("DELETE", "/v1/memories/mem_1", {}),
        ("DELETE", "/v1/memories", {"end_user": "ada"}),
        ("DELETE", "/v1/memories", {"all": "true"}),
    ]


def test_a_deletion_that_names_nothing_or_both_is_not_sent():
    def handler(request):
        raise AssertionError("nothing may be sent")

    with _client(MemoriesClient, handler) as client:
        with pytest.raises(ValueError):
            client.delete_memories()
        with pytest.raises(ValueError):
            client.delete_memories(end_user="ada", delete_all=True)
        with pytest.raises(ValueError):
            client.delete_memory("")


def test_a_thread_names_its_end_user_in_its_metadata():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["meta_data"])
        return httpx.Response(
            200,
            json={
                "id": "thread_1",
                "created_at": 1,
                "meta_data": seen[-1],
                "object": "thread",
                "tool_resources": {},
                "owner_id": "user_1",
            },
        )

    with _client(ThreadsClient, handler) as client:
        client.create_thread(end_user="ada")
        client.create_thread(meta_data={"title": "x"}, end_user="ada")
        with pytest.raises(ValueError):
            client.create_thread(meta_data={"end_user": "bob"}, end_user="ada")

    assert seen == [{"end_user": "ada"}, {"title": "x", "end_user": "ada"}]


@pytest.fixture
def stream():
    instance = SynchronousInferenceStream(inference=None)
    instance.run_id = "run_1"
    return instance


@pytest.mark.parametrize(
    "chunk, expected",
    [
        (
            {
                "type": "memory_status",
                "state": "saved",
                "memory_id": "mem_1",
                "content": "Prefers metric units.",
            },
            ("saved", "mem_1", "Prefers metric units.", None),
        ),
        (
            {"type": "memory_status", "state": "off", "reason": "no_end_user"},
            ("off", None, None, "no_end_user"),
        ),
    ],
)
def test_what_a_run_did_with_its_memory_is_an_event(stream, chunk, expected):
    event = stream._map_chunk_to_event(chunk)

    assert isinstance(event, MemoryStatusEvent)
    assert event.run_id == "run_1"
    assert (event.state, event.memory_id, event.content, event.reason) == expected
