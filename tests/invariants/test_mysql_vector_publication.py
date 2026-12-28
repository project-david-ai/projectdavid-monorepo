"""Raw vector uploads and their byte ledger on a MySQL server (spec 008, FR-013 and FR-018):
Core's handlers and SQL writers, an in-memory Qdrant."""

from __future__ import annotations

import hashlib
import json
import struct
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from qdrant_client import models

from vector_billing_support import (  # noqa: F401 (the fixtures are used by name)
    FILE,
    RAW,
    URL,
    WITH_FILE,
    LostAck,
    api,
    lost_ack,
    record_id,
    revision,
    sessions,
    vector_engine,
    verify_file,
)

pytestmark = pytest.mark.mysql

REVISIONS = (
    "9c71e4b8d205_vector_inventory",
    "b6f3ac421d90_raw_publication_receipts",
    "d7e4a1c92f60_inventory_lifecycle",
    "e2b9a7d40c15_vector_erasure_cutoffs",
    "c5e3a9138b72_vector_billing_transport",
)


@pytest.fixture
def scratch_database(mysql_database):
    """A second, empty database of this run's own, for the migrations that are played alone."""
    name = f"{mysql_database.name}_{uuid4().hex[:8]}"
    admin = sa.create_engine(mysql_database.address.set(database=None))
    with admin.begin() as db:
        db.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
    engine = sa.create_engine(mysql_database.address.set(database=name))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.exec_driver_sql(f"DROP DATABASE IF EXISTS `{name}`")
        admin.dispose()


@pytest.mark.invariant("INV-KNW-19")
def test_no_downgrade_of_the_ledger_discards_what_it_holds(scratch_database):
    from projectdavid_orm.projectdavid_orm import vector_inventory

    inv, receipts_rev, lifecycle_rev, erasure_rev, billing_rev = map(revision, REVISIONS)
    assert receipts_rev.down_revision == inv.revision
    assert lifecycle_rev.down_revision == receipts_rev.revision
    assert erasure_rev.down_revision == lifecycle_rev.revision
    assert billing_rev.down_revision == erasure_rev.revision

    with scratch_database.begin() as c:
        ctx = MigrationContext.configure(c, opts={"compare_type": True})
        md = sa.MetaData()
        native, events, raw = vector_inventory.tables(md, lifecycle=False)
        with Operations.context(ctx), patch.object(
            inv.context, "is_offline_mode", return_value=False
        ):
            inv.upgrade()
            assert not compare_metadata(ctx, md)

            receipts_rev.upgrade()
            receipts = vector_inventory.raw_receipts(md)
            assert not compare_metadata(ctx, md)
            c.execute(receipts.insert(), dict(batch_id="b", request_digest="d" * 64))
            with pytest.raises(RuntimeError, match="Refusing to discard"):
                receipts_rev.downgrade()
            assert c.scalar(sa.select(sa.func.count()).select_from(receipts)) == 1
            c.execute(receipts.delete())
            receipts_rev.downgrade()
            assert not sa.inspect(c).has_table(receipts.name)
            md.remove(receipts)
            for table in md.tables.values():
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
                base,
                point_id="p",
                collection_name="collection",
                batch_id="b",
                nbytes=1,
            )
            for table, row in (
                (native, dict(item, nbytes=1)),
                (events, event),
                (raw, point),
            ):
                c.execute(table.insert(), row)
                with pytest.raises(RuntimeError, match="Refusing to discard"):
                    inv.downgrade()
                assert set(sa.inspect(c).get_table_names()) == set(md.tables)
                assert c.scalar(sa.select(sa.func.count()).select_from(table)) == 1
                with pytest.raises(sa.exc.IntegrityError):
                    c.execute(table.insert(), row)
                c.execute(table.delete())
                invalid = dict(row, to_bytes=-1) if table is events else dict(row, nbytes=0)
                with pytest.raises(sa.exc.DBAPIError) as error:
                    c.execute(table.insert(), invalid)
                assert error.value.orig.args[0] == 3819  # CHECK constraint violated
            inv.downgrade()
            assert not sa.inspect(c).get_table_names()

            inv.upgrade()
            receipts_rev.upgrade()
            vector_inventory.raw_receipts(md)
            assert not compare_metadata(ctx, md)
            # Inventory published before the lifecycle revision is not reinterpreted.
            c.execute(native.insert(), dict(item, nbytes=1))
            with pytest.raises(RuntimeError, match="requires lifecycle reconciliation"):
                lifecycle_rev.upgrade()
            c.execute(native.delete())
            lifecycle_rev.upgrade()
            latest = sa.MetaData()
            vector_inventory.tables(latest)
            vector_inventory.raw_receipts(latest)
            vector_inventory.lifecycle_pauses(latest)
            assert not compare_metadata(ctx, latest)
            lifecycle_rev.downgrade()
            assert not compare_metadata(ctx, md)
            lifecycle_rev.upgrade()
            assert not compare_metadata(ctx, latest)

            erasure_rev.upgrade()
            cutoffs = vector_inventory.erasure_cutoffs(latest)
            assert not compare_metadata(ctx, latest)
            c.execute(cutoffs.insert().values(subject_hash="a" * 64, at_us=1))
            with pytest.raises(RuntimeError, match="Refusing to discard"):
                erasure_rev.downgrade()
            c.execute(cutoffs.delete())
            erasure_rev.downgrade()
            assert not sa.inspect(c).has_table(cutoffs.name)
            erasure_rev.upgrade()
            assert not compare_metadata(ctx, latest)

            billing_rev.upgrade()
            vector_inventory.billing_transport_tables(latest)
            assert not compare_metadata(ctx, latest)
            billing_rev.downgrade()
            billing_rev.upgrade()
            assert not compare_metadata(ctx, latest)


@pytest.mark.invariant("INV-KNW-19")
def test_a_publication_writes_the_point_its_event_and_its_file_record(api):
    response = api.upload(WITH_FILE)
    assert response.status_code == 200, response.text
    assert response.json()["file"]["id"] == record_id()
    verify_file(api)
    assert len(api.physical()) == 1


@pytest.mark.invariant("INV-KNW-19")
def test_nothing_is_recorded_or_visible_before_the_commit(api):
    from src.api.entities_api.models.models import VectorStoreFile

    before = api.state()
    headers = {"Idempotency-Key": "retry-after-rollback"}

    def interrupt(db):
        # Everything is staged in the one transaction, and no other session sees any of it.
        assert len(api.physical()) == 1
        assert db.get(VectorStoreFile, record_id()) is not None
        for table in ("pd_native_events", "pd_raw_bytes", "pd_raw_receipts"):
            assert db.scalar(sa.text(f"SELECT COUNT(*) FROM {table}")) == 1
        with api.sessions() as reader:
            assert reader.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 0
        assert api.state() == before
        raise LostAck

    with patch.object(api.sessions.class_, "commit", interrupt), pytest.raises(LostAck):
        api.upload(WITH_FILE, headers)
    assert api.state() == ([], [], [], 0)
    assert not api.search()
    assert api.upload(WITH_FILE, headers).status_code == 200
    verify_file(api)


@pytest.mark.invariant("INV-KNW-21")
def test_a_file_the_store_has_is_refused_before_anything_is_written(api):
    assert api.upload(WITH_FILE).status_code == 200
    before = api.state()
    refused = api.upload(dict(WITH_FILE, texts=["changed"]))
    assert refused.status_code == 409, refused.text
    assert api.state() == before
    assert len(api.physical()) == 1
    verify_file(api)


@pytest.mark.invariant("INV-KNW-19")
def test_a_replayed_sql_receipt_adds_no_event_and_another_is_refused(api):
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )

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


@pytest.mark.invariant("INV-KNW-04")
@pytest.mark.parametrize(
    "key,value",
    [("marker", True), ("marker", None), ("managed", True), ("text", "altered")],
)
def test_the_platforms_own_payload_keys_are_refused_in_raw_metadata(api, key, value):
    from src.api.entities_api.services.ingestion.payload_contract import (
        MANAGED_MARKER,
        RAW_MARKER,
    )

    key = {"marker": RAW_MARKER, "managed": MANAGED_MARKER}.get(key, key)
    assert api.upload(dict(RAW, metadata=[{key: value}])).status_code == 422
    assert api.state() == ([], [], [], 0)
    assert not api.physical()


@pytest.mark.invariant("INV-KNW-04")
def test_search_shows_published_and_legacy_points_and_no_orphan(api, monkeypatch):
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


@pytest.mark.invariant("INV-KNW-21", "INV-KNW-04")
def test_points_that_failed_uploads_left_take_no_place_from_published_ones(api):
    """The vector database is not given the ids of the raw points, so hidden ones are among
    its hits until they are checked: however many rank first, the search asks past them."""
    for _ in range(6):
        api.manager.add_to_store(
            "collection", ["orphan"], [[1.0, 0.0]], [{}], metered=True
        )
    body = dict(
        texts=["first", "second", "third"],
        vectors=[[0.9, 0.1], [0.8, 0.2], [0.7, 0.3]],
        metadata=[{}, {}, {}],
    )
    assert api.upload(body).status_code == 200
    assert list(api.search(top_k=2).values()) == ["first", "second"]
    assert list(api.search(top_k=1, offset=2).values()) == ["third"]
    assert list(api.search(top_k=5).values()) == ["first", "second", "third"]


@pytest.mark.invariant("INV-KNW-21")
def test_a_write_that_the_vector_database_did_not_confirm_publishes_nothing(api):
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


@pytest.mark.invariant("INV-KNW-19")
def test_native_and_raw_bytes_share_one_ledger(api):
    from src.api.entities_api.models.models import File
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )

    # The public API takes no raw upload into a native store: the earlier ledger state is
    # seeded by the real writer under its required tenant lock.
    claim = SimpleNamespace(
        user_id="owner",
        store_id="store",
        source_file_id="source",
        association_id="native",
        generation="gen",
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
            )
        )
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


@pytest.mark.invariant("INV-KNW-19", "INV-KNW-04")
def test_a_native_generation_is_published_and_detached_with_its_bytes(api, monkeypatch):
    from src.api.entities_api.models.models import File
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        detach_association,
        lock_active_store,
    )
    from src.api.entities_api.services.ingestion.embeddings import MODEL_IDENTITY
    from src.api.entities_api.services.ingestion.execution import execute_claim
    from src.api.entities_api.services.ingestion.lifecycle import (
        IngestionConflict,
        IngestionLifecycle,
    )
    from src.api.entities_api.services.ingestion.vector_writer import GenerationWriter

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


@pytest.mark.invariant("INV-KNW-19")
def test_a_raw_detach_is_recorded_once_or_not_at_all(api):
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )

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


@pytest.mark.invariant("INV-KNW-19")
def test_a_stored_vector_of_384_dimensions_is_counted_in_full(api):
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )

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


@pytest.mark.invariant("INV-KNW-21")
def test_a_retry_after_a_lost_acknowledgement_counts_nothing_twice(api):
    # The client has only its request after losing the acknowledgement.
    headers = {"Idempotency-Key": "lost-ack"}
    lost_ack(api, RAW, headers)
    before = api.state()
    assert before[1] == [(1, 1, 0, 13)]
    assert api.upload(RAW, headers).status_code == 200
    rows, events, _, _ = api.state()
    assert (len(rows), len(events), events[-1].to_bytes, len(api.search())) == (
        1,
        1,
        13,
        1,
    )
    assert api.state() == before
    assert len(api.physical()) == 1


@pytest.mark.invariant("INV-KNW-21")
def test_a_keyed_retry_replays_the_file_and_another_request_is_refused(
    api, monkeypatch
):
    from src.api.entities_api.models.models import VectorStoreFile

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
        assert processed == db.get(VectorStoreFile, record_id()).processed_at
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


@pytest.mark.invariant("INV-KNW-21")
def test_a_batch_is_counted_once_by_its_key_and_again_without_one(api):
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


@pytest.mark.invariant("INV-KNW-21")
def test_an_invalid_key_is_refused_before_anything_is_written(api):
    for values in ([""], [" "], ["a" * 256], ["one", "two"]):
        assert (
            api.upload(RAW, [("Idempotency-Key", v) for v in values]).status_code == 422
        )
    assert not api.physical()
    assert api.state() == ([], [], [], 0)


@pytest.mark.invariant("INV-KNW-21")
def test_a_key_belongs_to_its_store_and_to_its_collection(api):
    from src.api.entities_api.models.models import VectorStore
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus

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


@pytest.mark.invariant("INV-KNW-21", "INV-KNW-19")
def test_a_keyed_retry_never_restores_detached_points(api):
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        lock_active_store,
    )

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


@pytest.mark.invariant("INV-KNW-21")
def test_two_retries_that_meet_publish_once(api):
    # Both requests see an empty receipt table before the tenant lock.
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
