import asyncio
import subprocess
import sys
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from projectdavid.clients.vectors import (
    DEFAULT_EMBEDDING_MODEL,
    NativeAttachmentRead,
    NativeVectorStoreRead,
    VectorStoreClient,
    VectorStoreClientError,
)


def store(**overrides):
    data = {
        "id": "store",
        "name": "test",
        "user_id": "owner",
        "collection_name": "collection",
        "vector_size": 1024,
        "distance_metric": "COSINE",
        "config": {},
        "status": "active",
        "file_count": 0,
        "created_at": 1,
        "embedding_model": DEFAULT_EMBEDDING_MODEL,
    }
    return {**data, **overrides}


def attachment(status="queued", **overrides):
    data = {
        "id": "vsf_test",
        "file_id": "vsf_test",
        "vector_store_id": "store",
        "file_name": "file.txt",
        "file_path": "file_test",
        "source_file_id": "file_test",
        "status": status,
        "meta_data": {},
        "created_at": 1,
        "indexed_chunk_count": 1 if status == "completed" else None,
        "attempt_count": 0 if status == "queued" else 1,
        "source_available": True,
    }
    return {**data, **overrides}


@pytest.fixture
def client():
    with VectorStoreClient(
        base_url="http://localhost:80", api_key="secret"
    ) as instance:
        yield instance


@pytest.mark.parametrize("admin", [False, True])
def test_create_native_store(client, admin):
    client._request = AsyncMock(return_value=store())
    result = (
        client.create_vector_store_for_user("owner", "test")
        if admin
        else client.create_vector_store("test")
    )
    args, kwargs = client._request.call_args
    assert args == ("POST", "/v1/vector-stores")
    assert kwargs["json"]["embedding_model"] == DEFAULT_EMBEDDING_MODEL
    assert kwargs["json"]["vector_size"] == 1024
    assert kwargs["json"]["distance_metric"] == "COSINE"
    assert kwargs.get("params") == ({"owner_id": "owner"} if admin else None)
    assert result.embedding_model == DEFAULT_EMBEDDING_MODEL


def test_constructor_has_no_local_processing(client):
    assert not hasattr(client, "file_processor")
    assert not hasattr(client, "vector_manager")


def test_attach_existing_source(client):
    client._request = AsyncMock(return_value=attachment())
    result = client.attach_file("store", "file_test")
    client._request.assert_awaited_once_with(
        "POST", "/v1/vector-stores/store/files", json={"source_file_id": "file_test"}
    )
    assert result.id == "vsf_test"
    assert result.source_file_id == "file_test"
    assert result.attempt_count == 0


def test_upload_then_attach_original_bytes(client, tmp_path, monkeypatch):
    path = tmp_path / "file.txt"
    path.write_bytes(b"cobalt lighthouse")
    requests = []
    original = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        if request.url.path == "/v1/uploads":
            assert request.headers["content-type"].startswith(
                "multipart/form-data; boundary="
            )
            assert b"cobalt lighthouse" in request.content
            assert b"assistants" in request.content
            return httpx.Response(201, json={"id": "file_test"})
        assert request.url.path == "/v1/vector-stores/store/files"
        assert request.content == b'{"source_file_id":"file_test"}' or __import__(
            "json"
        ).loads(request.content) == {"source_file_id": "file_test"}
        return httpx.Response(201, json=attachment())

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    result = client.add_file_to_vector_store("store", path)
    assert result.source_file_id == "file_test"
    assert len(requests) == 2
    assert all(r.headers["X-API-Key"] == "secret" for r in requests)


def test_failed_attachment_preserves_source_id(client, tmp_path):
    path = tmp_path / "file.txt"
    path.write_bytes(b"test")
    client._request = AsyncMock(
        side_effect=[{"id": "file_test"}, VectorStoreClientError("API 503")]
    )
    with pytest.raises(VectorStoreClientError, match="file_test"):
        client.add_file_to_vector_store("store", path)
    assert client._request.await_count == 2


def test_retrieve_attachment_and_list(client):
    completed = attachment("completed")
    client._request = AsyncMock(side_effect=[completed, [completed]])
    result = client.retrieve_vector_store_file("store", "vsf_test")
    assert result.indexed_chunk_count == 1
    assert result.source_available is True
    assert client.list_store_files("store")[0].source_file_id == "file_test"
    assert [call.args for call in client._request.await_args_list] == [
        ("GET", "/v1/vector-stores/store/files/vsf_test"),
        ("GET", "/v1/vector-stores/store/files"),
    ]


def test_wait_for_ingestion(client, monkeypatch):
    monkeypatch.setattr("projectdavid.clients.vectors.time.sleep", lambda _: None)
    client.retrieve_vector_store_file = Mock(
        side_effect=[
            NativeAttachmentRead.model_validate(attachment(status))
            for status in ("queued", "processing", "completed")
        ]
    )
    result = client.wait_for_ingestion("store", "vsf_test")
    assert result.indexed_chunk_count == 1
    assert client.retrieve_vector_store_file.call_count == 3


def test_wait_for_failed_ingestion(client):
    client.retrieve_vector_store_file = Mock(
        return_value=NativeAttachmentRead.model_validate(attachment("failed"))
    )
    with pytest.raises(VectorStoreClientError, match="failed"):
        client.wait_for_ingestion("store", "vsf_test")


def test_wait_for_ingestion_timeout(client, monkeypatch):
    monkeypatch.setattr(
        "projectdavid.clients.vectors.time.monotonic", Mock(side_effect=[0, 0, 2, 2])
    )
    client.retrieve_vector_store_file = Mock(
        return_value=NativeAttachmentRead.model_validate(attachment())
    )
    with pytest.raises(TimeoutError):
        client.wait_for_ingestion("store", "vsf_test", timeout=1)


def test_search_posts_text_not_query_vectors(client):
    hits = [
        {
            "id": "p",
            "text": "cobalt lighthouse",
            "score": 0.57,
            "metadata": {"source_file_id": "file_test"},
        }
    ]
    client._request = AsyncMock(return_value=hits)
    assert (
        client.search_vector_store("store", "calibration phrase", filters={"must": []})
        == hits
    )
    client._request.assert_awaited_once_with(
        "POST",
        "/v1/vector-stores/store/search",
        json={
            "query_text": "calibration phrase",
            "top_k": 5,
            "filters": {"must": []},
            "score_threshold": 0.0,
            "offset": 0,
        },
        timeout=180.0,
    )


def test_file_delete_by_association(client):
    client._request = AsyncMock(return_value=None)
    client.delete_file_from_vector_store("store", "vsf_test")
    client._request.assert_awaited_once_with(
        "DELETE", "/v1/vector-stores/store/files/vsf_test"
    )


@pytest.mark.parametrize("permanent", [False, True])
def test_store_delete_only_http(client, permanent):
    client._request = AsyncMock(return_value=None)
    assert client.delete_vector_store("store", permanent)["permanent"] is permanent
    client._request.assert_awaited_once_with(
        "DELETE", "/v1/vector-stores/store", params={"permanent": permanent}
    )


def test_legacy_store_not_reused(client):
    legacy = NativeVectorStoreRead.model_validate(
        store(name="file_search", embedding_model=None, vector_size=384)
    )
    native = NativeVectorStoreRead.model_validate(
        store(id="native", name="file_search")
    )
    client.list_my_vector_stores = Mock(return_value=[legacy, native])
    client.create_vector_store = Mock()
    assert client.get_or_create_file_search_store() == "native"
    client.create_vector_store.assert_not_called()
    client.list_my_vector_stores.return_value = [legacy]
    client.create_vector_store.return_value = native
    assert client.get_or_create_file_search_store() == "native"
    client.create_vector_store.assert_called_once_with("file_search")


def test_mutation_is_not_retried(client, monkeypatch):
    calls = []

    class Transport:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def request(self, *args, **kwargs):
            calls.append(args)
            raise httpx.ReadTimeout("response lost")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: Transport())
    with pytest.raises(VectorStoreClientError):
        asyncio.run(
            client._request(
                "POST",
                "/v1/vector-stores/store/files",
                json={"source_file_id": "file_test"},
            )
        )
    assert len(calls) == 1


def test_http_transport_uses_gateway_and_authentication(monkeypatch):
    monkeypatch.setenv("PROJECTDAVID_BASE_URL", "http://localhost:80")
    original = httpx.AsyncClient
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    with VectorStoreClient(api_key="secret") as client:
        assert client.list_my_vector_stores() == []
    assert requests[0].url == httpx.URL("http://localhost/v1/vector-stores")
    assert requests[0].headers["X-API-Key"] == "secret"


def test_sdk_vector_client_does_not_import_ml_or_qdrant():
    code = """
import sys
class NoLocalVectorRuntime:
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in {'sentence_transformers', 'torch', 'qdrant_client'}:
            raise AssertionError('Forbidden SDK import: ' + fullname)
        if fullname in {'projectdavid.clients.file_processor', 'projectdavid.clients.vector_store_manager', 'projectdavid.clients.base_vector_store'}:
            raise AssertionError('Forbidden SDK import: ' + fullname)
sys.meta_path.insert(0, NoLocalVectorRuntime())
from projectdavid.clients.vectors import VectorStoreClient
with VectorStoreClient(base_url='http://localhost:80', api_key='key') as client:
    assert not hasattr(client, 'file_processor')
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_entity_exposes_native_vector_client():
    from projectdavid import Entity

    entity = Entity(
        base_url="http://localhost:80",
        api_key="test-key",
    )

    assert entity._vectors_client is None

    vectors = entity.vectors

    try:
        assert isinstance(vectors, VectorStoreClient)
        assert entity.vectors is vectors
        assert vectors.base_url == "http://localhost:80"
        assert vectors.api_key == "test-key"
        assert not hasattr(vectors, "file_processor")
        assert not hasattr(entity, "file_processor_kwargs")
    finally:
        vectors.close()
