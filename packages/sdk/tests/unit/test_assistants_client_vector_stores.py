"""Core links an Assistant's vector stores when it creates it; the SDK adds no step of its own."""

from unittest.mock import MagicMock

from test_assistants_client_reasoning_effort import _client_with_capture

from projectdavid.clients import assistants_client


def test_creating_an_assistant_with_vector_stores_sends_one_request_and_warns_of_nothing(
    monkeypatch,
):
    warnings = MagicMock()
    monkeypatch.setattr(assistants_client.logging_utility, "warning", warnings)
    client, captured = _client_with_capture()

    client.create_assistant(
        name="search",
        model="projectdavid/kimi-k3.1",
        tools=[{"type": "file_search"}],
        tool_resources={"file_search": {"vector_store_ids": ["vect_1"]}},
    )

    assert [(method, url) for method, url, _ in captured] == [
        ("POST", "/v1/assistants")
    ]
    assert captured[0][2]["json"]["tool_resources"] == {
        "file_search": {"vector_store_ids": ["vect_1"]}
    }
    warnings.assert_not_called()
