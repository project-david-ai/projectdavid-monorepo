"""Core presents the stack's credentials to its own data stores.

The shipped compose files give Qdrant a key and Redis a password. A client that presents neither
is refused by its own store, so every place that builds one must take them from the environment.
Redis's password travels inside ``REDIS_URL``; Qdrant's key is passed here.
"""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

SOURCE = Path(__file__).resolve().parents[2] / "src"


def qdrant_constructions() -> list[tuple[str, ast.Call]]:
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in (
                "QdrantClient",
                "AsyncQdrantClient",
            ):
                found.append((path.relative_to(SOURCE).as_posix(), node))
    return found


def test_every_qdrant_client_of_core_presents_the_key():
    constructions = qdrant_constructions()
    assert len(constructions) >= 4, "the search no longer finds Core's clients"
    for path, call in constructions:
        keyed = [k for k in call.keywords if k.arg == "api_key"]
        assert keyed, f"{path}:{call.lineno}"
        assert "QDRANT_API_KEY" in ast.unparse(keyed[0].value), f"{path}:{call.lineno}"


@pytest.mark.parametrize("key", ["", "the-stack-key"])
def test_the_vector_store_sends_the_key_that_it_was_given(monkeypatch, key):
    from src.api.entities_api.services.vector_runtime import vector_store_manager

    client = Mock()
    monkeypatch.setattr(vector_store_manager, "QdrantClient", client)
    monkeypatch.setenv("QDRANT_API_KEY", key)
    vector_store_manager.VectorStoreManager("http://qdrant:6333")

    assert client.call_args.kwargs["api_key"] == (key or None)


def test_the_purge_daemon_sends_the_key_on_every_request(monkeypatch):
    from src.api.entities_api.daemons import purge_soft_deleted_vector_stores as daemon

    delete = Mock(return_value=httpx.Response(200, json={"result": True}))
    get = Mock(return_value=httpx.Response(404))
    monkeypatch.setattr(httpx, "delete", delete)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(daemon, "QDRANT_API_KEY", "the-stack-key")
    monkeypatch.setattr(daemon, "DRY_RUN", False)

    assert daemon.delete_qdrant_collection("collection")
    for call in (delete.call_args, get.call_args):
        assert call.kwargs["headers"] == {"api-key": "the-stack-key"}
