"""What the proofs of the vector inventory, raw uploads and storage billing share (specs/008-knowledge,
FR-013, FR-018, FR-019): Core's real routes and SQL writers on the suite's MySQL server, an
in-memory Qdrant, a fixture principal and a synthetic billing service.

Only the identity, the source download, the embedding model and the billing service are stand-ins.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import struct
from datetime import datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy.orm import sessionmaker

from conftest import CODE_ROOT

CORE = CODE_ROOT / "apps/core"
URL = "/vector-stores/store/"
FILE = dict(file_id="raw-file", file_name="raw.txt", file_path="files/raw.txt")
RAW = dict(texts=["café"], vectors=[[1.0, 0.0]], metadata=[{}])
WITH_FILE = dict(RAW, file=FILE)


def load(name: str, path: str):
    """A module of Core by its path (a migration revision or a daemon), loaded anew."""
    spec = importlib.util.spec_from_file_location(name, CORE / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def revision(name: str):
    return load(f"revision_{name}", f"migrations/versions/{name}.py")


def router():
    return importlib.import_module("src.api.entities_api.routers.vectors_router")


def record_id() -> str:
    """The record's key is the server's, made of the store and the client's file id (GAP-188)."""
    return router()._record_id("store", FILE["file_id"])


@pytest.fixture(scope="session")
def vector_engine(mysql_database):
    engine = sa.create_engine(
        mysql_database.address, hide_parameters=True, isolation_level="REPEATABLE READ"
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def sessions(mysql_database, vector_engine):
    """Sessions on an empty database as Core's migrations build it."""
    from src.api.entities_api.db import database as core_database

    mysql_database.holds({})
    factory = sessionmaker(bind=vector_engine, autoflush=False)
    previous = core_database.SessionLocal.kw.get("bind")
    core_database.SessionLocal.configure(bind=vector_engine)
    try:
        yield factory
    finally:
        core_database.SessionLocal.configure(bind=previous)
        mysql_database.holds({})


def state(sessions):
    """The raw points, the inventory events, the file records and the store's file count."""
    from src.api.entities_api.models.models import VectorStore, VectorStoreFile

    with sessions() as db:
        rows = (
            db.execute(sa.text("SELECT * FROM pd_raw_bytes ORDER BY point_id"))
            .mappings()
            .all()
        )
        events = db.execute(
            sa.text(
                "SELECT owner_seq,store_seq,from_bytes,to_bytes FROM pd_native_events "
                "ORDER BY owner_seq"
            )
        ).all()
        files = db.execute(
            sa.select(VectorStoreFile.id, VectorStoreFile.file_path)
        ).all()
        return rows, events, files, db.get(VectorStore, "store").file_count


@pytest.fixture
def api(sessions, monkeypatch):
    """Core's vector routes for one owner and one two-dimensional store."""
    from projectdavid_orm import User
    from src.api.entities_api.models.models import VectorStore
    from src.api.entities_api.services.ingestion import visibility
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus
    from src.api.entities_api.services.ingestion.payload_contract import RAW_MARKER
    from src.api.entities_api.services.vector_runtime.vector_store_manager import (
        VectorStoreManager,
    )

    route = router()
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "1")
    with sessions.begin() as db:
        db.add(User(id="owner", email_verified=False, is_admin=False))
        db.flush()
        db.add(
            VectorStore(
                id="store",
                name="test",
                user_id="owner",
                collection_name="collection",
                vector_size=2,
                distance_metric="COSINE",
                status=StoreStatus.active,
                config={},
                file_count=0,
            )
        )
    manager = VectorStoreManager.__new__(VectorStoreManager)
    manager.client = QdrantClient(":memory:")
    manager.create_store("collection", vector_size=2)
    monkeypatch.setattr(route, "get_vector_runtime", lambda: manager)
    monkeypatch.setattr(
        route,
        "query_visible_store",
        partial(visibility.query_visible_store, session_factory=sessions),
    )
    app = FastAPI()
    app.include_router(route.router)

    def get_db():
        with sessions() as db:
            yield db

    principal = SimpleNamespace(user_id="owner")
    app.dependency_overrides[route.get_db] = get_db
    app.dependency_overrides[route.get_api_key] = lambda: principal

    def physical():
        points, cursor = manager.client.scroll(
            "collection", limit=100, with_vectors=True
        )
        assert cursor is None
        return {p.id: p for p in points}

    with TestClient(app) as client:

        def upload(body, headers=None, *, store_id="store"):
            return client.post(
                f"/vector-stores/{store_id}/vectors", json=body, headers=headers
            )

        def search(dim=2, filters=None, *, query=None, top_k=100, offset=0):
            response = client.post(
                URL + "search",
                json=dict(
                    query_vector=(
                        query if query is not None else [1.0] + [0.0] * (dim - 1)
                    ),
                    top_k=top_k,
                    offset=offset,
                    filters=filters,
                ),
            )
            assert response.status_code == 200, response.text
            hits = response.json()
            assert all(RAW_MARKER not in hit["metadata"] for hit in hits)
            return {hit["id"]: hit["text"] for hit in hits}

        def delete(path, store_id="store"):
            return client.delete(
                f"/vector-stores/{store_id}/files", params={"file_path": path}
            )

        def purge():
            return client.delete("/vector-stores/store", params={"permanent": True})

        try:
            yield SimpleNamespace(
                upload=upload,
                search=search,
                physical=physical,
                delete=delete,
                purge=purge,
                principal=principal,
                sessions=sessions,
                manager=manager,
                state=partial(state, sessions),
            )
        finally:
            manager.client.close()


def verify_file(api):
    """The one raw file that ``WITH_FILE`` publishes: recorded, counted, visible and intact."""
    from src.api.entities_api.services.ingestion.payload_contract import RAW_MARKER

    rows, events, files, count = api.state()
    assert files == [(record_id(), "files/raw.txt")] and count == 1
    assert events == [(1, 1, 0, 13)]
    (row,) = rows
    assert (
        row.payer,
        row.store_id,
        row.collection_name,
        row.file_path,
        row.nbytes,
    ) == ("owner", "store", "collection", "files/raw.txt", 13)
    assert api.search() == {row.point_id: "café"}
    point = api.physical()[row.point_id]
    assert point.payload == dict(FILE, text="café", **{RAW_MARKER: True})
    assert (
        row.digest
        == hashlib.sha256(
            json.dumps(["café", FILE, None], sort_keys=True).encode()
            + struct.pack("<ff", *point.vector)
        ).hexdigest()
    )
    return row


EPOCH = datetime(1970, 1, 1)


def seed_native(api, *, expires=None, size=4105):
    """A published native generation in the ledger, recorded by the real writer."""
    from src.api.entities_api.models.models import File, VectorStoreFile
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )
    from src.api.entities_api.services.ingestion.lifecycle import Status

    claim = SimpleNamespace(
        user_id="owner",
        store_id="store",
        source_file_id="source",
        association_id="attached",
        generation="generation",
    )
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        db.add(
            File(
                id="source",
                user_id="owner",
                filename="source.txt",
                bytes=9,
                purpose="assistants",
                expires_at=expires,
            )
        )
        db.add(
            VectorStoreFile(
                id="attached",
                vector_store_id="store",
                source_file_id="source",
                file_name="source.txt",
                file_path="source.txt",
                status=Status.completed,
                ingestion_generation="generation",
                indexed_chunk_count=1,
            )
        )
        db.flush()
        assert inventory.record(db, claim, "publish", (size, "a" * 64))
    return claim


def raw_point(api, *, metered):
    """A point that no SQL row names."""
    return api.manager.add_to_store(
        "collection", ["unattached"], [[1.0, 0.0]], [{}], metered=metered
    )["point_ids"][0]


def native_point(api, assoc, source, generation):
    """The first point of a native generation, written to the vector database alone."""
    from qdrant_client import models
    from src.api.entities_api.services.ingestion.payload_contract import MANAGED_MARKER
    from src.api.entities_api.services.ingestion.vector_writer import point_id

    identifier = point_id(
        SimpleNamespace(association_id=assoc, generation=generation), 0
    )
    api.manager.client.upsert(
        "collection",
        points=[
            models.PointStruct(
                id=identifier,
                vector=[1.0, 0.0],
                payload={
                    MANAGED_MARKER: True,
                    "file_id": assoc,
                    "source_file_id": source,
                    "ingestion_generation": generation,
                    "chunk_index": 0,
                },
            )
        ],
        wait=True,
    )
    return identifier


def ledger(api):
    """The owner's events, in their order."""
    with api.sessions() as db:
        return db.execute(
            sa.text(
                "SELECT action_name,from_bytes,to_bytes,at_us FROM pd_native_events "
                "WHERE payer='owner' ORDER BY owner_seq"
            )
        ).all()


class LostAck(Exception):
    """The database committed, and the caller never learned it."""


def lost_ack(api, body, headers=None):
    commit = api.sessions.class_.commit

    def interrupt(db):
        commit(db)
        raise LostAck

    with patch.object(api.sessions.class_, "commit", interrupt), pytest.raises(LostAck):
        api.upload(body, headers)


class Peer:
    """A synthetic billing service; the transport's own response binding checks are used."""

    def __init__(self):
        self.calls = []
        self.fail = None
        self.reject = False
        self.grants = {}
        self.seq = 0
        self.bytes = 0
        self.until = 0
        self.cursor = 0
        self.receipts = {}

    def post(self, action, body):
        from src.api.entities_api.clients.vector_storage_bridge import (
            HOUR_US,
            StorageBridgeUnavailable,
            StorageCreditUnavailable,
            fingerprint,
        )

        self.calls.append((action, body))
        if action == "close":
            assert self.seq == body["owner_seq"] and self.bytes == 0
            if self.fail == action:
                self.fail = None
                raise StorageBridgeUnavailable("lost closure acknowledgement")
            return dict(
                receipt_digest=fingerprint(dict(**body, amount_nanos=0)), amount_nanos="0"
            )
        if action == "enroll":
            self.until = (body["at_us"] // HOUR_US + 1) * HOUR_US
            self.cursor = body["at_us"]
            return dict(
                payer=body["payer"],
                enrollment_digest=fingerprint(body),
                enrolled_at_us=body["at_us"],
                initial_funded_until_us=self.until,
                tariff_version="vector-storage-dev-v1",
            )
        if action in ("authorize", "renew"):
            aid = body["authorization_id"]
            if self.reject:
                raise StorageCreditUnavailable("proof")
            if aid not in self.grants:
                if action == "authorize":
                    proposal = body["change"]
                    first = proposal[0] if isinstance(proposal, list) else proposal
                    assert first["owner_seq"] == self.seq + 1
                    evidence = dict(
                        authorization_id=aid,
                        proposal=body["change"],
                        tariff_version="vector-storage-dev-v1",
                        quoted_at_us=body["quoted_at_us"],
                        valid_until_us=self.until,
                        reserved_nanos=0,
                    )
                else:
                    until = (body["quoted_at_us"] // HOUR_US + 1) * HOUR_US
                    evidence = dict(
                        kind="renewal",
                        authorization_id=aid,
                        owner=body["payer"],
                        owner_seq=self.seq,
                        indexed_bytes=self.bytes,
                        quoted_at_us=body["quoted_at_us"],
                        valid_until_us=until,
                        reserved_nanos=0,
                        tariff_version="vector-storage-dev-v1",
                        cursor_us=self.cursor,
                    )
                self.grants[aid] = dict(
                    authorization_id=aid,
                    binding_digest=fingerprint(evidence),
                    valid_until_us=evidence["valid_until_us"],
                    reserved_nanos="0",
                    state="pending",
                )
            if self.fail == action:
                self.fail = None
                raise StorageBridgeUnavailable("lost grant acknowledgement")
            return self.grants[aid]
        if action == "publication":
            proposal = body["change"]
            events = proposal if isinstance(proposal, list) else [proposal]
            change = events[-1]
            op = change["op_key"]
            if op not in self.receipts:
                assert [e["owner_seq"] for e in events] == list(
                    range(self.seq + 1, self.seq + 1 + len(events))
                )
                if change["to_bytes"] > change["from_bytes"]:
                    assert (
                        self.grants[body["authorization_id"]]["binding_digest"]
                        == body["binding_digest"]
                    )
                self.seq += len(events)
                self.bytes += change["to_bytes"] - events[0]["from_bytes"]
                self.cursor = body["at_us"]
                self.receipts[op] = dict(
                    op_key=op, owner_seq=self.seq, receipt_digest=fingerprint(body)
                )
            if self.fail == action:
                self.fail = None
                raise StorageBridgeUnavailable("lost receipt acknowledgement")
            return self.receipts[op]
        if action in ("reject", "reject-renewal", "confirm-renewal"):
            evidence = {k: v for k, v in body.items() if k != "payer"}
            if action != "reject":
                evidence["kind"] = "confirm" if action == "confirm-renewal" else "reject"
            if action == "confirm-renewal":
                self.cursor = body["at_us"]
                self.until = self.grants[body["authorization_id"]]["valid_until_us"]
            return dict(
                authorization_id=body["authorization_id"],
                outcome_digest=fingerprint(evidence),
                state="confirmed" if action == "confirm-renewal" else "rejected",
            )
        if action == "cutoff":
            assert body["owner_seq"] == self.seq and body["indexed_bytes"] == self.bytes
            evidence = {k: v for k, v in body.items() if k != "payer"}
            evidence.update(owner=body["payer"], tariff_version="vector-storage-dev-v1")
            self.cursor = body["cutoff_us"]
            return dict(
                cutoff_us=self.cursor, receipt_digest=fingerprint(evidence), kind="funded"
            )
        if action == "settle-day":
            return dict(
                day_end_us=body["day_end_us"],
                amount_nanos="0",
                calculation_digest=fingerprint(body),
            )
        raise AssertionError(action)


@pytest.fixture
def cohort(api, monkeypatch):
    """An owner enrolled into storage billing, with a synthetic service and clock."""
    from src.api.entities_api.clients.vector_storage_bridge import (
        HOUR_US,
        VectorStorageBridge,
    )
    from src.api.entities_api.models.models import VectorStore
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion import storage_entitlement as billing
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus

    # A brand new owner: enrol, then make a fresh store after the durable enrollment. The
    # ``api`` fixture already provisioned the test collection.
    with api.sessions.begin() as db:
        db.execute(sa.delete(VectorStore).where(VectorStore.id == "store"))
    peer = Peer()
    bridge = VectorStorageBridge("https://proof.invalid", "a" * 64)
    monkeypatch.setattr(VectorStorageBridge, "load", lambda: bridge)
    monkeypatch.setattr(
        VectorStorageBridge, "_post", lambda self, action, body: peer.post(action, body)
    )
    clock = SimpleNamespace(now=10 * HOUR_US + 1_000_000)
    # Both the logical event times and the query checks use the same synthetic clock;
    # production uses the database's clock.
    monkeypatch.setattr(inventory, "clock_us", lambda db: clock.now)
    assert billing.enroll(api.sessions, "owner") == "enrolling"
    assert billing.reconcile_once(api.sessions, "owner") == "enrolled"
    with api.sessions.begin() as db:
        db.add(
            VectorStore(
                id="store",
                name="test",
                user_id="owner",
                collection_name="collection",
                vector_size=2,
                distance_metric="COSINE",
                status=StoreStatus.active,
                config={},
                file_count=0,
            )
        )
    return api, peer, clock
