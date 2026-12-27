"""The byte ledger through soft delete, resumption, expiry and deletion, on a MySQL server
(spec 008, FR-018): Core's SQL writers, handlers and owner lock, an in-memory Qdrant."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from qdrant_client import models

from vector_billing_support import (  # noqa: F401 (the fixtures are used by name)
    EPOCH,
    FILE,
    RAW,
    WITH_FILE,
    LostAck,
    api,
    ledger,
    load,
    record_id,
    revision,
    router,
    seed_native,
    sessions,
    vector_engine,
)

pytestmark = pytest.mark.mysql


KEPT = sa.text(
    "SELECT to_bytes FROM pd_native_events WHERE store_id='store' "
    "ORDER BY store_seq DESC LIMIT 1"
)
HELD = sa.text(
    "SELECT COALESCE(SUM(held.nbytes), 0) FROM ("
    " SELECT 'raw' AS kind, point_id AS unit, nbytes FROM pd_raw_bytes WHERE store_id='store'"
    " UNION ALL"
    " SELECT 'native', assoc, nbytes FROM pd_native_bytes WHERE store_id='store'"
    ") held LEFT JOIN pd_inventory_pauses p ON p.unit_kind=held.kind AND p.unit_id=held.unit "
    "WHERE p.unit_id IS NULL"
)


def stored(db):
    """The store's running total, which the ledger keeps, checked against a sum of the rows."""
    total = db.execute(KEPT).scalar() or 0
    assert total == int(db.execute(HELD).scalar())
    return total


def total(api):
    with api.sessions.begin() as db:
        return stored(db)


def delete_store(db, permanent=False):
    from src.api.entities_api.services.ingestion.store_deletion import (
        begin_store_deletion,
    )

    return begin_store_deletion(
        db, "owner", "store", "collection", permanent=permanent
    )


@pytest.mark.invariant("INV-KNW-19")
def test_a_soft_deleted_store_is_paused_and_its_purge_detaches_it(api):
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.store_deletion import (
        finish_store_deletion,
    )

    assert api.upload(RAW, headers={"Idempotency-Key": "stable"}).status_code == 200
    assert total(api) == 13
    with api.sessions() as db:
        assert delete_store(db)
        assert stored(db) == 0
        db.rollback()
    assert total(api) == 13
    assert len(api.search()) == 1
    for _ in range(2):  # the second time is the same state
        with api.sessions.begin() as db:
            assert delete_store(db)
    assert total(api) == 0
    assert len(api.physical()) == 1
    assert [(e[0], e[1], e[2]) for e in ledger(api)] == [
        ("publish", 0, 13),
        ("suspend", 13, 0),
    ]
    with api.sessions.begin() as db:
        assert delete_store(db, permanent=True)
    assert [(e[0], e[1], e[2]) for e in ledger(api)][-1] == ("detach", 0, 0)
    assert total(api) == 0
    lifecycle_revision = revision("d7e4a1c92f60_inventory_lifecycle")
    with api.sessions.begin() as db:
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_inventory_pauses")) == 0
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 1
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 0
        ctx = MigrationContext.configure(db.connection())
        with Operations.context(ctx), patch.object(
            lifecycle_revision.context, "is_offline_mode", return_value=False
        ):
            with pytest.raises(
                RuntimeError, match="Refusing to discard lifecycle evidence"
            ):
                lifecycle_revision.downgrade()
        assert finish_store_deletion(
            db,
            "owner",
            "store",
            "collection",
            remove_collection=api.manager.client.delete_collection,
        )


@pytest.mark.invariant("INV-KNW-19")
def test_each_pause_resumes_on_its_own_and_counts_once(api):
    from src.api.entities_api.models.models import File, VectorStore
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus
    from src.api.entities_api.services.ingestion.source_deletion import (
        soft_delete_source,
    )

    assert api.upload(RAW, headers={"Idempotency-Key": "stable"}).status_code == 200
    seed_native(api)
    assert total(api) == 4118
    with api.sessions.begin() as db:
        assert soft_delete_source(db, "owner", "source")
    assert total(api) == 13
    with api.sessions.begin() as db:
        assert delete_store(db)
    assert total(api) == 0
    # No public route restores a store: only the internal hook, after a restoration in SQL
    # under the owner's lock.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        store = db.get(VectorStore, "store")
        store.deleted_at = None
        store.status = StoreStatus.active
        db.flush()
    assert not api.search()  # a restoration by hand does not show paused data
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert inventory.resume_available_inventory(db, "owner", "store") == 1
        assert inventory.resume_available_inventory(db, "owner", "store") == 0
    assert len(api.search()) == 1 and total(api) == 13
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.get(File, "source").deleted_at = None
        db.flush()
        assert inventory.resume_available_inventory(db, "owner", "store") == 1
    assert total(api) == 4118
    assert api.upload(RAW, headers={"Idempotency-Key": "stable"}).status_code == 200
    assert total(api) == 4118
    assert [e[0] for e in ledger(api)] == [
        "publish",
        "publish",
        "suspend",
        "suspend",
        "resume",
        "resume",
    ]


@pytest.mark.invariant("INV-KNW-19")
def test_an_expiry_takes_effect_at_its_deadline_and_before_what_follows(
    api, monkeypatch
):
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory

    stamp = 1800000000 * 1000000
    clock = [stamp]
    monkeypatch.setattr(inventory, "clock_us", lambda db: clock[0])
    seed_native(api, expires=EPOCH + timedelta(microseconds=stamp + 1000000))
    clock[0] += 2000000
    assert api.upload(RAW).status_code == 200
    assert [(e[0], e[1], e[2], e[3]) for e in ledger(api)] == [
        ("publish", 0, 4105, stamp),
        ("suspend", 4105, 0, stamp + 1000000),
        ("publish", 0, 13, stamp + 2000000),
    ]
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert inventory.flush_due_expiries(db, "owner", clock[0]) == 0
        assert inventory.resume_available_inventory(db, "owner", "store") == 0
    assert total(api) == 13


@pytest.mark.invariant("INV-KNW-19")
def test_an_idle_expiry_is_recorded_before_the_bytes_are_removed(api, monkeypatch):
    from src.api.entities_api.models.models import File, VectorStoreFile
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.lifecycle import Status

    stamp = 1800000000 * 1000000
    monkeypatch.setattr(inventory, "clock_us", lambda db: stamp)
    seed_native(api, expires=EPOCH + timedelta(microseconds=stamp + 1000000))
    purge = load("expiry_daemon", "src/api/entities_api/daemons/purge_expired_files.py")
    monkeypatch.setattr(purge, "DRY_RUN", False)
    monkeypatch.setattr(purge, "clock_us", lambda db: stamp + 3000000)
    with api.sessions() as db:
        purge.account_expiries(db, EPOCH + timedelta(microseconds=stamp + 3000000))
    assert total(api) == 0
    assert ledger(api)[-1] == ("suspend", 4105, 0, stamp + 1000000)
    with api.sessions() as db:
        assert db.get(File, "source") is not None
        assert db.get(VectorStoreFile, "attached").status == Status.completed


@pytest.mark.invariant("INV-KNW-19")
def test_evidence_that_arrives_late_is_refused_and_no_history_is_made_up(
    api, monkeypatch
):
    from src.api.entities_api.models.models import File
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory

    stamp = 1800000000 * 1000000
    clock = [stamp]
    monkeypatch.setattr(inventory, "clock_us", lambda db: clock[0])
    seed_native(api)
    clock[0] += 3000000
    assert api.upload(RAW).status_code == 200
    # An edit that goes round the owner's event protocol.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.get(File, "source").expires_at = EPOCH + timedelta(
            microseconds=stamp + 1000000
        )
    with api.sessions() as db:
        require_mutable_user(db, "owner")
        with pytest.raises(inventory.InventoryConflict, match="nonmonotonic"):
            inventory.flush_due_expiries(db, "owner", clock[0])
        db.rollback()
    assert len(ledger(api)) == 2 and total(api) == 4118


@pytest.mark.invariant("INV-KNW-19", "INV-KNW-03")
def test_deleting_a_path_detaches_exactly_its_raw_points(api, monkeypatch):
    from src.api.entities_api.models.models import File
    from src.api.entities_api.services.ingestion.payload_contract import MANAGED_MARKER

    headers = {"Idempotency-Key": "path-delete"}
    first = api.upload(WITH_FILE, headers)
    assert first.status_code == 200, first.text
    old = api.state()[0][0].point_id
    case_path = "Files/RAW.txt"
    other = dict(RAW, file=dict(FILE, file_id="case-file", file_path=case_path))
    assert api.upload(other).status_code == 200
    other_id = next(row.point_id for row in api.state()[0] if row.point_id != old)
    # More than one raw record may name the very same path.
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
    assert files == [(router()._record_id("store", "case-file"), case_path)]
    assert count == 1
    assert api.search() == {other_id: "café"}
    assert set(api.physical()) == {other_id, managed}
    assert legacy not in api.physical() and old not in api.physical()
    with api.sessions() as db:
        assert db.get(File, "independent-source") is not None
    before = api.state()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.upload(WITH_FILE, headers).json() == first.json()
    assert api.state() == before


@pytest.mark.invariant("INV-KNW-19")
def test_a_deletion_that_is_not_committed_removes_nothing(api):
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


@pytest.mark.invariant("INV-KNW-19")
def test_the_points_are_removed_only_after_the_deletion_is_committed(api):
    headers = {"Idempotency-Key": "delete-retry"}
    first = api.upload(WITH_FILE, headers)
    assert first.status_code == 200
    old = next(iter(api.physical()))
    pending_cleanup = []

    def delayed(collection, ids):
        # Another session sees the deletion before the vector database is asked.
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
    # A cleanup that runs late cannot delete a new upload: it names the old points.
    api.manager.delete_points(*pending_cleanup[0])
    assert api.search() == {new: "café"}
    assert set(api.physical()) == {new}
    assert api.state()[1] == [(1, 1, 0, 13), (2, 2, 13, 0), (3, 3, 0, 13)]


@pytest.mark.invariant("INV-KNW-19")
def test_a_deletion_whose_acknowledgement_is_lost_can_be_repeated(api):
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
    # The detach event stays, for reconciliation.
    with api.sessions() as db:
        assert (
            db.execute(
                sa.text("SELECT assoc FROM pd_native_events WHERE action_name='detach'")
            ).scalar_one()
            == old
        )


@pytest.mark.invariant("INV-KNW-19")
def test_a_permanent_delete_detaches_every_raw_point_before_the_collection_goes(
    api, monkeypatch
):
    from src.api.entities_api.models.models import VectorStore
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus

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


@pytest.mark.invariant("INV-KNW-19")
def test_a_failed_legacy_cleanup_keeps_the_locator_and_not_the_metered_points(api):
    assert api.upload(WITH_FILE).status_code == 200
    old = next(iter(api.physical()))
    with patch.object(
        api.manager, "delete_file_from_store", side_effect=RuntimeError("remote down")
    ):
        assert api.delete(FILE["file_path"]).status_code == 503
    # The metered deletion is committed. A legacy point may remain, so its locator does too.
    assert api.state() == (
        [],
        [(1, 1, 0, 13), (2, 2, 13, 0)],
        [(record_id(), FILE["file_path"])],
        1,
    )
    assert old in api.physical()
    assert not api.search()
    assert api.delete(FILE["file_path"]).status_code == 204
    assert api.state() == ([], [(1, 1, 0, 13), (2, 2, 13, 0)], [], 0)
