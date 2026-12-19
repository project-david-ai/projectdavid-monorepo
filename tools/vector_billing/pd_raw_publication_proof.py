"""Step 36D.3b. Run with run_proof.py in a disposable MySQL namespace.

Only the identity provider, source download and embedding model are fixtures.
Use the actual Core HTTP handlers, SQL writers and in-memory Qdrant client.
"""

import hashlib
import importlib.util
import inspect
import json
import os
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib.metadata import version
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from projectdavid_orm.projectdavid_orm import vector_inventory
from qdrant_client import QdrantClient, models
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.models.models import (
    AccountErasure,
    ApiKey,
    File,
    User,
    VectorStore,
    VectorStoreFile,
)
from src.api.entities_api.services.ingestion import inventory, visibility
from src.api.entities_api.services.ingestion.association_reconciliation import (
    detach_association,
    lock_active_store,
)
from src.api.entities_api.services.ingestion.embeddings import MODEL_IDENTITY
from src.api.entities_api.services.ingestion.execution import execute_claim
from src.api.entities_api.services.ingestion.lifecycle import (
    IngestionConflict,
    IngestionLifecycle,
    StoreStatus,
)
from src.api.entities_api.services.ingestion.payload_contract import (
    MANAGED_MARKER,
    RAW_MARKER,
)
from src.api.entities_api.services.ingestion.vector_writer import GenerationWriter
from src.api.entities_api.services.vector_runtime.vector_store_manager import (
    VectorStoreManager,
)


def load(name, path):
    # Load the router without initialising every unrelated router in the API.
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


route = load("vectors_router", "src/api/entities_api/routers/vectors_router.py")
revision = load("revision", "migrations/versions/9c71e4b8d205_vector_inventory.py")
receipts_revision = load(
    "receipts_revision", "migrations/versions/b6f3ac421d90_raw_publication_receipts.py"
)
lifecycle_revision = load(
    "lifecycle_revision", "migrations/versions/d7e4a1c92f60_inventory_lifecycle.py"
)
erasure_revision = load(
    "erasure_revision", "migrations/versions/e2b9a7d40c15_vector_erasure_cutoffs.py"
)
billing_revision = load(
    "billing_revision", "migrations/versions/c5e3a9138b72_vector_billing_transport.py"
)
URL = "/vector-stores/store/"
FILE = dict(file_id="raw-file", file_name="raw.txt", file_path="files/raw.txt")
RAW = dict(texts=["café"], vectors=[[1.0, 0.0]], metadata=[{}])
WITH_FILE = dict(RAW, file=FILE)


def sqlite_diagnostic(path):
    db = sa.create_engine(
        sa.URL.create("sqlite", database=str(path)),
        connect_args={"check_same_thread": False},
    )

    @sa.event.listens_for(db, "before_cursor_execute", retval=True)
    def adapt_dialect(conn, cursor, statement, params, context, many):
        # SQLite has neither MySQL locking reads nor a UTC microsecond clock.
        clock = "TIMESTAMPDIFF(MICROSECOND, '1970-01-01 00:00:00', UTC_TIMESTAMP(6))"
        return (
            statement.replace(" FOR UPDATE", "").replace(
                clock, str(time.time_ns() // 1000)
            ),
            params,
        )

    return db


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    print("qdrant-client distribution", version("qdrant-client"))
    if os.environ["PD_PROOF_MODE"] == "sqlite":
        db = sqlite_diagnostic(tmp_path_factory.mktemp("pd-proof") / "smoke.db")
        try:
            yield db
        finally:
            db.dispose()
        return
    assert os.environ["PD_PROOF_MODE"] == "mysql"
    # Only the launcher supplies this random database on a new, isolated server.
    name = os.environ["PD_PROOF_DB"]
    assert name.startswith("pd_proof_") and name.isidentifier()
    url = sa.URL.create(
        "mysql+pymysql",
        username="proof",
        password=os.environ["MYSQL_PASSWORD"],
        host="127.0.0.1",
        port=3306,
        database=name,
    )
    db = sa.create_engine(url, isolation_level="REPEATABLE READ")
    try:
        with db.connect() as c:
            assert c.exec_driver_sql(
                "SELECT DATABASE(), VERSION(), @@hostname"
            ).one() == (name, "8.0.45", os.environ["PD_PROOF_HOST"])
            assert not sa.inspect(c).get_table_names()
        for obj in (
            route.upsert_vectors,
            VectorStoreManager,
            inventory.record_raw,
            route.VectorStoreDBService,
            visibility.query_visible_store,
            vector_inventory,
        ):
            source = Path(inspect.getfile(obj)).resolve()
            print(source)
            assert source.is_relative_to(Path("/proof/core")) or source.is_relative_to(
                Path("/proof/orm")
            )
        yield db
    finally:
        db.dispose()


def migrate(c):
    ctx = MigrationContext.configure(c, opts={"compare_type": True})
    md = sa.MetaData()
    native, events, raw = vector_inventory.tables(md, lifecycle=False)
    with Operations.context(ctx), patch.object(
        revision.context, "is_offline_mode", return_value=False
    ):
        revision.upgrade()
        assert not compare_metadata(ctx, md)
        assert receipts_revision.down_revision == revision.revision
        receipts_revision.upgrade()
        receipts = vector_inventory.raw_receipts(md)
        assert not compare_metadata(ctx, md)
        c.execute(receipts.insert(), dict(batch_id="b", request_digest="d" * 64))
        with pytest.raises(RuntimeError, match="Refusing to discard"):
            receipts_revision.downgrade()
        assert c.scalar(sa.select(sa.func.count()).select_from(receipts)) == 1
        c.execute(receipts.delete())
        receipts_revision.downgrade()
        assert not sa.inspect(c).has_table(receipts.name)
        md.remove(receipts)
        for table in md.tables.values():
            if c.dialect.name == "mysql":
                ddl = c.exec_driver_sql(f"SHOW CREATE TABLE `{table.name}`").one()[1]
                assert "ENGINE=InnoDB" in ddl
                assert all(k.name in ddl for k in table.constraints if k.name)
        base = dict(payer="owner", store_id="store", digest="d" * 64)
        item = dict(base, assoc="a", source_id="s", generation="g")
        event = dict(
            item,
            op_key="op",
            owner_seq=1,
            store_seq=1,
            from_bytes=0,
            to_bytes=1,
            at_us=1,
            action_name="publish",
        )
        point = dict(
            base, point_id="p", collection_name="collection", batch_id="b", nbytes=1
        )
        for table, row in (
            (native, dict(item, nbytes=1)),
            (events, event),
            (raw, point),
        ):
            c.execute(table.insert(), row)
            with pytest.raises(RuntimeError, match="Refusing to discard"):
                revision.downgrade()
            assert set(sa.inspect(c).get_table_names()) == set(md.tables)
            assert c.scalar(sa.select(sa.func.count()).select_from(table)) == 1
            with pytest.raises(sa.exc.IntegrityError):
                c.execute(table.insert(), row)
            c.execute(table.delete())
            invalid = dict(row, to_bytes=-1) if table is events else dict(row, nbytes=0)
            with pytest.raises(sa.exc.DBAPIError) as error:
                c.execute(table.insert(), invalid)
            if c.dialect.name == "mysql":
                assert error.value.orig.args[0] == 3819
            else:
                assert "CHECK constraint failed" in str(error.value.orig)
        revision.downgrade()
        assert not sa.inspect(c).get_table_names()
        revision.upgrade()
        receipts_revision.upgrade()
        vector_inventory.raw_receipts(md)
        assert not compare_metadata(ctx, md)
        # Do not silently reinterpret inventory published before the lifecycle revision.
        c.execute(native.insert(), dict(item, nbytes=1))
        assert lifecycle_revision.down_revision == receipts_revision.revision
        with pytest.raises(RuntimeError, match="requires lifecycle reconciliation"):
            lifecycle_revision.upgrade()
        c.execute(native.delete())
        lifecycle_revision.upgrade()
        latest = sa.MetaData()
        vector_inventory.tables(latest)
        vector_inventory.raw_receipts(latest)
        vector_inventory.lifecycle_pauses(latest)
        assert not compare_metadata(ctx, latest)
        lifecycle_revision.downgrade()
        assert not compare_metadata(ctx, md)
        lifecycle_revision.upgrade()
        assert not compare_metadata(ctx, latest)
        assert erasure_revision.down_revision == lifecycle_revision.revision
        erasure_revision.upgrade()
        cutoffs = vector_inventory.erasure_cutoffs(latest)
        assert not compare_metadata(ctx, latest)
        c.execute(cutoffs.insert().values(subject_hash="a" * 64, at_us=1))
        with pytest.raises(RuntimeError, match="Refusing to discard"):
            erasure_revision.downgrade()
        c.execute(cutoffs.delete())
        erasure_revision.downgrade()
        assert not sa.inspect(c).has_table(cutoffs.name)
        erasure_revision.upgrade()
        assert not compare_metadata(ctx, latest)
        assert billing_revision.down_revision == erasure_revision.revision
        billing_revision.upgrade()
        vector_inventory.billing_transport_tables(latest)
        assert not compare_metadata(ctx, latest)
        billing_revision.downgrade()
        billing_revision.upgrade()
        assert not compare_metadata(ctx, latest)


@pytest.fixture(scope="session")
def schema(engine):
    with engine.begin() as c:
        migrate(c)
        for model in (User, AccountErasure, ApiKey, File, VectorStore, VectorStoreFile):
            model.__table__.create(c)
    return sessionmaker(bind=engine, autoflush=False)


def test_inventory_and_receipt_revisions(schema):
    with schema() as db:
        assert inventory.inventory_available(db)
        assert sa.inspect(db.connection()).has_table("pd_raw_bytes")
        assert sa.inspect(db.connection()).has_table("pd_raw_receipts")
        assert inventory.lifecycle_available(db)
        assert sa.inspect(db.connection()).has_table("pd_vector_erasure_cutoffs")


def state(sessions):
    with sessions() as db:
        rows = (
            db.execute(sa.text("SELECT * FROM pd_raw_bytes ORDER BY point_id"))
            .mappings()
            .all()
        )
        events = db.execute(
            sa.text(
                "SELECT owner_seq,store_seq,from_bytes,to_bytes FROM pd_native_events ORDER BY owner_seq"
            )
        ).all()
        files = db.execute(
            sa.select(VectorStoreFile.id, VectorStoreFile.file_path)
        ).all()
        return rows, events, files, db.get(VectorStore, "store").file_count


@pytest.fixture
def api(schema, monkeypatch):
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "1")
    with schema.begin() as db:
        db.add(User(id="owner"))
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
        partial(visibility.query_visible_store, session_factory=schema),
    )
    app = FastAPI()
    app.include_router(route.router)

    def get_db():
        with schema() as db:
            yield db

    app.dependency_overrides[route.get_db] = get_db
    app.dependency_overrides[route.get_api_key] = lambda: SimpleNamespace(
        user_id="owner"
    )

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

        def search(dim=2, filters=None, *, query=None):
            response = client.post(
                URL + "search",
                json=dict(
                    query_vector=(
                        query if query is not None else [1.0] + [0.0] * (dim - 1)
                    ),
                    top_k=100,
                    filters=filters,
                ),
            )
            assert response.status_code == 200, response.text
            hits = response.json()
            assert all(RAW_MARKER not in hit["metadata"] for hit in hits)
            return {hit["id"]: hit["text"] for hit in hits}

        try:
            yield SimpleNamespace(
                upload=upload,
                search=search,
                physical=physical,
                sessions=schema,
                manager=manager,
                state=partial(state, schema),
            )
        finally:
            manager.client.close()
            with schema.begin() as db:
                for table in (
                    "pd_storage_billing_intents",
                    "pd_storage_billing_owners",
                    "pd_vector_erasure_cutoffs",
                    "pd_inventory_pauses",
                    "pd_raw_receipts",
                    "pd_native_events",
                    "pd_raw_bytes",
                    "pd_native_bytes",
                ):
                    db.execute(User.metadata.tables[table].delete())
                for model in (VectorStoreFile, VectorStore, File, ApiKey, AccountErasure, User):
                    db.execute(sa.delete(model))


def verify_file(api):
    rows, events, files, count = api.state()
    assert files == [("raw-file", "files/raw.txt")] and count == 1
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


def test_A_publication(api):
    response = api.upload(WITH_FILE)
    assert response.status_code == 200, response.text
    assert response.json()["file"]["id"] == "raw-file"
    verify_file(api)
    assert len(api.physical()) == 1
    print("A | 1 physical, 1 visible, 13 bytes, 1 event, 1 file")


class LostAck(Exception):
    pass


def test_B_precommit(api):
    before = api.state()
    headers = {"Idempotency-Key": "retry-after-rollback"}

    def interrupt(db):
        assert len(api.physical()) == 1
        assert db.get(VectorStoreFile, "raw-file") is not None
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_native_events")) == 1
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 1
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 1
        with api.sessions() as reader:
            assert reader.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 0
        assert api.state() == before
        raise LostAck

    with patch.object(api.sessions.class_, "commit", interrupt), pytest.raises(LostAck):
        api.upload(WITH_FILE, headers)
    assert api.state() == ([], [], [], 0)
    assert not api.search()
    print("B | independent reader saw no partial writes, 0 visible after rollback")
    assert api.upload(WITH_FILE, headers).status_code == 200
    verify_file(api)


def test_C_real_file_conflict(api):
    assert api.upload(WITH_FILE).status_code == 200
    before = api.state()
    with pytest.raises(route.VectorStoreDBError) as error:
        api.upload(dict(WITH_FILE, texts=["changed"]))
    assert isinstance(error.value.__cause__, sa.exc.IntegrityError)
    if api.sessions.kw["bind"].dialect.name == "mysql":
        assert isinstance(error.value, route.DatabaseConflictError)
        assert error.value.__cause__.orig.args[0] == 1062
    assert api.state() == before
    assert len(api.physical()) == 2
    verify_file(api)
    print("C | duplicate file rejected, 2 physical, 1 visible, unchanged accounting")


def lost_ack(api, body, headers=None):
    commit = api.sessions.class_.commit

    def interrupt(db):
        commit(db)
        raise LostAck

    with patch.object(api.sessions.class_, "commit", interrupt), pytest.raises(LostAck):
        api.upload(body, headers)


def test_D_committed_evidence(api):
    lost_ack(api, WITH_FILE)
    row = verify_file(api)
    before = api.state()
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        assert inventory.record_raw(db, kind="publish", **row) is False
        for value in (True, False, 0, -1, 1.5, 2**63):
            with pytest.raises(inventory.InventoryConflict, match="invalid raw size"):
                inventory.record_raw(db, kind="publish", **dict(row, nbytes=value))
        with pytest.raises(
            inventory.InventoryConflict, match="conflicting raw receipt"
        ):
            inventory.record_raw(db, kind="publish", **dict(row, nbytes=14))
    assert api.state() == before
    print(
        "D | lost acknowledgement preserved file and point, SQL replay added 0 events"
    )


@pytest.mark.parametrize(
    "key,value",
    [
        (RAW_MARKER, True),
        (RAW_MARKER, None),
        (MANAGED_MARKER, True),
        ("text", "altered"),
    ],
)
def test_E_reserved_metadata(api, key, value):
    assert api.upload(dict(RAW, metadata=[{key: value}])).status_code == 422
    assert api.state() == ([], [], [], 0)
    assert not api.physical()


def test_F_G_visibility(api, monkeypatch):
    legacy = api.manager.add_to_store("collection", ["legacy"], [[1.0, 0.0]], [{}])[
        "point_ids"
    ][0]
    assert api.upload(WITH_FILE).status_code == 200
    published = api.state()[0][0].point_id
    orphan = api.manager.add_to_store(
        "collection", ["orphan"], [[1.0, 0.0]], [{}], metered=True
    )["point_ids"][0]
    assert set(api.physical()) == {legacy, published, orphan}
    before = api.state()
    for flag in ("1", "0"):
        monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", flag)
        assert api.search() == {legacy: "legacy", published: "café"}
        assert api.search(filters={"must": [{"has_id": [orphan]}]}) == {}
        assert api.state() == before
        print(f"F/G | shadow={flag}, legacy and published visible, orphan hidden")


def test_unconfirmed_qdrant_write(api):
    client = api.manager.client
    upsert = client.upsert

    def unconfirmed(**kwargs):
        assert kwargs["wait"] is True
        result = upsert(**kwargs)
        result.status = models.UpdateStatus.ACKNOWLEDGED
        return result

    with patch.object(client, "upsert", unconfirmed):
        assert api.upload(WITH_FILE).status_code == 503
    assert len(api.physical()) == 1 and not api.search()
    assert api.state() == ([], [], [], 0)


def test_H_mixed_inventory(api):
    # The public API excludes raw uploads to native stores. Seed only the
    # prior ledger state via the real writer, under its required tenant lock.
    claim = SimpleNamespace(
        user_id="owner",
        store_id="store",
        source_file_id="source",
        association_id="native",
        generation="gen",
    )
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        db.add(File(id="source", user_id="owner", filename="source.txt",
                    bytes=9, purpose="assistants"))
        db.flush()
        assert inventory.record(db, claim, "publish", (4105, "a" * 64))
    body = dict(texts=["猫", "🚀"], vectors=[[1.0, 0.0], [0.0, 1.0]], metadata=[{}, {}])
    response = api.upload(body)
    assert response.status_code == 200, response.text
    rows, events, files, count = api.state()
    assert events == [(1, 1, 0, 4105), (2, 2, 4105, 4116), (3, 3, 4116, 4128)]
    assert not files and count == 0
    assert len(rows) == 2 and len({row.batch_id for row in rows}) == 1
    physical = api.physical()
    # Both unit vectors must score strictly above the default zero cutoff.
    hits = api.search(query=[1.0, 1.0])
    assert set(hits) == set(physical) == {row.point_id for row in rows}
    assert set(hits.values()) == set(body["texts"])
    for row in rows:
        point = physical[row.point_id]
        text = hits[row.point_id]
        assert row.nbytes == {"猫": 11, "🚀": 12}[text]
        assert (
            row.digest
            == hashlib.sha256(
                json.dumps([text, {}, None]).encode()
                + struct.pack("<ff", *point.vector)
            ).hexdigest()
        )
    print("H | seeded native receipt + two raw points, 0 -> 4105 -> 4116 -> 4128")


def test_native_lifecycle(api, monkeypatch):
    text = "Café 猫"
    data = text.encode()
    assert len(data) == 9
    api.manager.client.delete_collection("collection")
    api.manager.create_store("collection", vector_size=1024)
    with api.sessions.begin() as db:
        store = lock_active_store(db, "owner", "store")
        store.embedding_model = MODEL_IDENTITY
        store.vector_size = 1024
        db.add(
            File(
                id="source",
                user_id="owner",
                filename="source.txt",
                bytes=len(data),
                purpose="assistants",
            )
        )
    lifecycle = IngestionLifecycle(api.sessions)
    assoc = lifecycle.admit("owner", "store", "source")
    assert lifecycle.admit("owner", "store", "source") == assoc
    claim = lifecycle.claim("owner", assoc)
    writer = GenerationWriter(api.manager.client)
    encoder = SimpleNamespace(
        identity=MODEL_IDENTITY,
        fits=lambda _: True,
        encode=lambda texts: [[1.0] + [0.0] * 1023 for _ in texts],
    )
    with pytest.raises(IngestionConflict, match="count mismatch"):
        lifecycle.complete(claim, 1, writer.count, evidence=(4105, "a" * 64))
    assert not api.search(1024) and not api.state()[1]
    assert (
        execute_claim(
            lifecycle,
            claim,
            encoder,
            writer,
            downloader=lambda _lc, _claim, path: path.write_bytes(data),
        )
        == 1
    )
    assert list(api.search(1024).values()) == [text]
    evidence = (4105, hashlib.sha256(len(data).to_bytes(8, "big") + data).hexdigest())
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        assert (
            db.execute(sa.text("SELECT nbytes,digest FROM pd_native_bytes")).one()
            == evidence
        )
        assert inventory.record(db, claim, "publish", evidence) is False
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "0")
    with api.sessions() as db:
        assert detach_association(db, "owner", "store", assoc)
        db.rollback()
    assert list(api.search(1024).values()) == [text]
    for _ in range(2):
        with api.sessions.begin() as db:
            assert detach_association(db, "owner", "store", assoc)
            assert db.get(File, "source") is not None
            assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_native_bytes")) == 0
    assert lifecycle.admit("owner", "store", "source") == assoc
    assert lifecycle.claim("owner", assoc).generation != claim.generation
    assert len(api.physical()) == 1 and not api.search(1024)
    assert api.state()[1] == [(1, 1, 0, 4105), (2, 2, 4105, 0)]


def test_raw_writer_detach(api):
    assert api.upload(RAW).status_code == 200
    (row,) = api.state()[0]
    with api.sessions() as db:
        lock_active_store(db, "owner", "store")
        assert inventory.record_raw(db, kind="detach", **row)
        assert len(api.state()[0]) == 1
        db.rollback()
    assert api.search() == {row.point_id: "café"}
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        assert inventory.record_raw(db, kind="detach", **row)
        assert inventory.record_raw(db, kind="detach", **row) is False
        assert inventory.record_raw(db, kind="publish", **row) is False
    assert not api.search()
    assert api.state() == ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)


def test_H_raw_384_dimensions(api):
    api.manager.client.delete_collection("collection")
    api.manager.create_store("collection", vector_size=384)
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store").vector_size = 384
    body = dict(RAW, vectors=[[1.0] + [0.0] * 383])
    assert api.upload(body).status_code == 200
    rows, events, files, count = api.state()
    assert not files and count == 0
    assert events == [(1, 1, 0, 1541)]
    (row,) = rows
    assert row.nbytes == 1541
    assert api.search(384) == {row.point_id: "café"}


def test_D_http_retry_after_lost_ack(api):
    # A client has only the request after losing the acknowledgement. No
    # reading generated SQL IDs to repair the request, no expected-failure mark.
    headers = {"Idempotency-Key": "proof-request-36d"}
    lost_ack(api, RAW, headers)
    before = api.state()
    assert before[1] == [(1, 1, 0, 13)]
    assert api.upload(RAW, headers).status_code == 200
    rows, events, _, _ = api.state()
    observed = (len(rows), len(events), events[-1].to_bytes, len(api.search()))
    print(
        "D retry | expected (points, events, bytes, visible) = (1,1,13,1), observed",
        observed,
    )
    assert observed == (
        1,
        1,
        13,
        1,
    ), "Repeated request counted again after lost commit acknowledgement"
    assert api.state() == before
    assert len(api.physical()) == 1


def test_keyed_file_replay_and_conflicts(api, monkeypatch):
    headers = {"Idempotency-Key": "file-request"}
    body = dict(WITH_FILE, file=dict(FILE, meta_data={"kind": "sample"}))
    lost_ack(api, body, headers)
    row = verify_file(api)
    before = api.state()
    with api.sessions() as db:
        batch, processed = db.execute(
            sa.text("SELECT batch_id,file_processed_at FROM pd_raw_receipts")
        ).one()
        assert batch == row.batch_id
        assert processed == db.get(VectorStoreFile, "raw-file").processed_at
    with patch.object(
        api.manager,
        "add_to_store",
        side_effect=AssertionError("duplicate Qdrant write"),
    ):
        for flag in ("1", "0"):
            monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", flag)
            response = api.upload(body, headers)
            assert response.status_code == 200
            assert response.json()["file"]["processed_at"] == processed
            assert response.json()["file"]["meta_data"] == {"kind": "sample"}
            for change in (
                dict(texts=["different"]),
                dict(vectors=[[0.0, 1.0]]),
                dict(metadata=[{"new": 1}]),
                dict(file=FILE),
                dict(file=None),
                dict(vector_name="other"),
            ):
                assert api.upload(dict(body, **change), headers).status_code == 409
    assert api.state() == before


def test_batch_retry_and_distinct_operations(api):
    headers = {"Idempotency-Key": "batch-one"}
    body = dict(
        texts=["a", "b"],
        vectors=[[1.0, 0.0], [1.0, 0.0]],
        metadata=[{"x": 1, "y": 2}, {}],
    )
    first = api.upload(body, headers)
    assert first.status_code == 200
    retry = api.upload(dict(body, metadata=[{"y": 2, "x": 1}, {}]), headers)
    assert retry.json() == first.json()
    assert len(api.physical()) == len(api.search()) == 2
    assert api.upload(body, {"Idempotency-Key": "batch-two"}).status_code == 200
    for _ in range(2):
        assert api.upload(body).status_code == 200
    rows, events, _, _ = api.state()
    assert len({r.batch_id for r in rows}) == 4
    assert len(events) == len(api.physical()) == len(api.search()) == 8
    with api.sessions() as db:
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 2


def test_invalid_keys(api):
    for values in ([""], [" "], ["a" * 256], ["one", "two"]):
        assert (
            api.upload(RAW, [("Idempotency-Key", v) for v in values]).status_code == 422
        )
    assert not api.physical()
    assert api.state() == ([], [], [], 0)


def test_key_scope_and_collection_replacement(api):
    headers = {"Idempotency-Key": "same-key"}
    with api.sessions.begin() as db:
        db.add(
            VectorStore(
                id="other",
                name="other",
                user_id="owner",
                collection_name="other",
                vector_size=2,
                distance_metric="COSINE",
                status=StoreStatus.active,
                config={},
                file_count=0,
            )
        )
    api.manager.create_store("other", vector_size=2)
    assert api.upload(RAW, headers).status_code == 200
    assert api.upload(RAW, headers, store_id="other").status_code == 200
    rows, events, _, _ = api.state()
    assert len({row.batch_id for row in rows}) == 2
    assert events == [(1, 1, 0, 13), (2, 1, 0, 13)]
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store").collection_name = "replacement"
    assert api.upload(RAW, headers).status_code == 409
    assert api.state()[1] == events


def test_keyed_retry_cannot_restore_detached_points(api):
    headers = {"Idempotency-Key": "detached"}
    first = api.upload(RAW, headers)
    assert first.status_code == 200
    (row,) = api.state()[0]
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        assert inventory.record_raw(db, kind="detach", **row)
    before = api.state()
    assert api.upload(RAW, headers).json() == first.json()
    assert api.state() == before
    assert len(api.physical()) == 1 and not api.search()


def test_concurrent_retry_after_stale_snapshot(api):
    if api.sessions.kw["bind"].dialect.name != "mysql":
        pytest.skip("Requires MySQL repeatable read and tenant locks")
    # Make both HTTP sessions see an empty receipt table before the tenant lock.
    barrier = Barrier(2, timeout=10)

    def snapshot(session, transaction, connection):
        assert connection.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 0
        barrier.wait()

    sa.event.listen(api.sessions, "after_begin", snapshot)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda _: api.upload(RAW, {"Idempotency-Key": "race"}), range(2)
                )
            )
    finally:
        sa.event.remove(api.sessions, "after_begin", snapshot)
    assert [r.status_code for r in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    assert len(api.physical()) == len(api.search()) == 1
    assert api.state()[1] == [(1, 1, 0, 13)]
