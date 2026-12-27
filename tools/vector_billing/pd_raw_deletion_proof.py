"""Raw deletion acceptance against the same disposable MySQL/Qdrant fixture."""

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pd_raw_publication_proof import (
    FILE,
    RAW,
    RECORD,
    WITH_FILE,
    LostAck,
    api as publication_api,  # noqa: F401 (imported pytest fixture)
    engine,  # noqa: F401 (imported pytest fixture)
    route,
    schema,  # noqa: F401 (imported pytest fixture)
)
from qdrant_client import models

from src.api.entities_api.models.models import File, VectorStore
from src.api.entities_api.services.ingestion.lifecycle import StoreStatus
from src.api.entities_api.services.ingestion.payload_contract import MANAGED_MARKER


@pytest.fixture
def api(publication_api, monkeypatch):  # noqa: F811
    """Use the real router and the original proof's database and Qdrant."""
    app = FastAPI()
    app.include_router(route.router)
    principal = SimpleNamespace(user_id="owner")
    monkeypatch.setattr(route, "_is_admin", lambda *args: False)

    def get_db():
        with publication_api.sessions() as db:
            yield db

    app.dependency_overrides[route.get_db] = get_db
    app.dependency_overrides[route.get_api_key] = lambda: principal
    with TestClient(app) as client:
        publication_api.principal = principal
        publication_api.delete = lambda path, store_id="store": client.delete(
            f"/vector-stores/{store_id}/files", params={"file_path": path}
        )
        publication_api.purge = lambda: client.delete(
            "/vector-stores/store", params={"permanent": True}
        )
        yield publication_api


def test_raw_path_deletion_exact_scope_and_flag_off(api, monkeypatch):
    headers = {"Idempotency-Key": "path-delete"}
    first = api.upload(WITH_FILE, headers)
    assert first.status_code == 200, first.text
    old = api.state()[0][0].point_id
    case_path = "Files/RAW.txt"
    other = dict(RAW, file=dict(FILE, file_id="case-file", file_path=case_path))
    assert api.upload(other).status_code == 200
    other_id = next(row.point_id for row in api.state()[0] if row.point_id != old)
    # Multiple raw locators at the very same path are allowed.
    another = dict(RAW, file=dict(FILE, file_id="second-file"))
    assert api.upload(another).status_code == 200
    legacy = api.manager.add_to_store(
        "collection", ["legacy"], [[1.0, 0.0]], [{"file_path": FILE["file_path"]}]
    )["point_ids"][0]
    # A managed generation at the same payload path is never selected.
    managed = str(uuid.uuid4())
    api.manager.client.upsert(
        "collection",
        points=[
            models.PointStruct(
                id=managed,
                vector=[1.0, 0.0],
                payload={MANAGED_MARKER: True, "file_path": FILE["file_path"]},
            )
        ],
        wait=True,
    )
    with api.sessions.begin() as db:
        db.add(
            File(
                id="independent-source",
                user_id="owner",
                filename="raw.txt",
                bytes=13,
                purpose="assistants",
            )
        )
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "0")
    api.principal.user_id = "other-owner"
    before = api.state()
    assert api.delete(FILE["file_path"]).status_code == 404
    assert api.state() == before
    api.principal.user_id = "owner"

    assert api.delete(FILE["file_path"]).status_code == 204
    rows, events, files, count = api.state()
    assert [row.point_id for row in rows] == [other_id]
    assert events == [
        (1, 1, 0, 13),
        (2, 2, 13, 26),
        (3, 3, 26, 39),
        (4, 4, 39, 26),
        (5, 5, 26, 13),
    ]
    assert files == [(route._record_id("store", "case-file"), case_path)] and count == 1
    assert api.search() == {other_id: "café"}
    assert set(api.physical()) == {other_id, managed}
    assert legacy not in api.physical() and old not in api.physical()
    with api.sessions() as db:
        assert db.get(File, "independent-source") is not None
    before = api.state()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.upload(WITH_FILE, headers).json() == first.json()
    assert api.state() == before
    print(
        "DELETE | exact path, legacy cleanup, tenant isolation, flag off and keyed replay"
    )


def test_raw_path_deletion_rollback(api):
    assert api.upload(WITH_FILE).status_code == 200
    before = api.state()
    old = next(iter(api.physical()))

    def interrupt(db):
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 0
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_native_events")) == 2
        assert api.state() == before
        assert old in api.physical()
        raise LostAck

    with patch.object(api.sessions.class_, "commit", interrupt):
        assert api.delete(FILE["file_path"]).status_code == 503
    assert api.state() == before
    assert api.search() == {old: "café"}
    assert set(api.physical()) == {old}
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.state() == ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)


def test_raw_path_deletion_cleanup_failure_and_new_upload(api):
    headers = {"Idempotency-Key": "delete-retry"}
    first = api.upload(WITH_FILE, headers)
    assert first.status_code == 200
    old = next(iter(api.physical()))
    pending_cleanup = []

    def delayed(collection, ids):
        # An independent reader must see the logical deletion before remote IO.
        assert api.state() == ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)
        assert set(api.physical()) == {old}
        pending_cleanup.append((collection, ids))
        raise RuntimeError("Simulated remote cleanup failure")

    with patch.object(api.manager, "delete_points", delayed):
        assert api.delete(FILE["file_path"]).status_code == 204
    assert pending_cleanup == [("collection", [old])]
    assert not api.search() and set(api.physical()) == {old}
    before = api.state()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.upload(WITH_FILE, headers).json() == first.json()
    assert api.state() == before

    assert (
        api.upload(WITH_FILE, {"Idempotency-Key": "new-generation"}).status_code == 200
    )
    new = api.state()[0][0].point_id
    assert new != old
    api.manager.delete_points(*pending_cleanup[0])
    assert api.search() == {new: "café"}
    assert set(api.physical()) == {new}
    assert api.state()[1] == [(1, 1, 0, 13), (2, 2, 13, 0), (3, 3, 0, 13)]
    print("DELETE | delayed exact-ID cleanup cannot delete a new upload")


def test_raw_path_deletion_lost_commit_ack(api):
    assert api.upload(WITH_FILE).status_code == 200
    old = next(iter(api.physical()))
    commit = api.sessions.class_.commit

    def lost(db):
        commit(db)
        raise LostAck

    with patch.object(api.sessions.class_, "commit", lost):
        assert api.delete(FILE["file_path"]).status_code == 503
    after = ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)
    assert api.state() == after
    assert old in api.physical() and not api.search()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.state() == after
    # The immutable detach event is retained for reconciliation.
    with api.sessions() as db:
        assert (
            db.execute(
                sa.text("SELECT assoc FROM pd_native_events WHERE action_name='detach'")
            ).scalar_one()
            == old
        )


def test_permanent_store_delete_detaches_all_raw_before_cleanup(api, monkeypatch):
    assert api.upload(WITH_FILE, {"Idempotency-Key": "purge-file"}).status_code == 200
    assert api.upload(RAW, {"Idempotency-Key": "purge-unbound"}).status_code == 200
    before = api.state()
    assert before[1] == [(1, 1, 0, 13), (2, 2, 13, 26)]
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "0")

    def check_intent(name):
        assert name == "collection"
        with api.sessions() as db:
            assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 0
            assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 2
            store = db.get(VectorStore, "store")
            assert store.status == StoreStatus.deleted
            assert store.config["_pd_permanent_delete"] is True
            assert db.execute(
                sa.text("SELECT to_bytes FROM pd_native_events ORDER BY owner_seq")
            ).scalars().all() == [13, 26, 13, 0]
        raise RuntimeError("Simulated collection removal failure")

    with patch.object(api.manager, "delete_store", check_intent):
        assert api.purge().status_code == 503
    assert len(api.physical()) == 2
    assert api.purge().status_code == 204
    assert not api.manager.client.collection_exists("collection")
    with api.sessions() as db:
        assert db.get(VectorStore, "store") is None
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 0
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 2
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_native_events")) == 4
    print(
        "PURGE | pathless and file-linked raw inventory detached before remote deletion"
    )


def test_raw_deletion_when_legacy_cleanup_unavailable(api):
    assert api.upload(WITH_FILE).status_code == 200
    old = next(iter(api.physical()))
    with patch.object(
        api.manager, "delete_file_from_store", side_effect=RuntimeError("remote down")
    ):
        assert api.delete(FILE["file_path"]).status_code == 503
    # The metered deletion has committed; possible legacy data retains its
    # metadata locator while Qdrant availability/cleanup is uncertain.
    assert api.state() == (
        [],
        [(1, 1, 0, 13), (2, 2, 13, 0)],
        [(RECORD, FILE["file_path"])],
        1,
    )
    assert old in api.physical()
    assert not api.search()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.state() == ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)
