"""Disposable MySQL and in-memory Qdrant reconciliation acceptance."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from pd_inventory_lifecycle_proof import seed_native
from pd_raw_publication_proof import (
    RAW,
    api,  # noqa: F401 (imported pytest fixture)
    engine,  # noqa: F401 (imported pytest fixture)
    schema,  # noqa: F401 (imported pytest fixture)
)
from qdrant_client import models

from src.api.entities_api.models.models import ApiKey, File, User, VectorStore, VectorStoreFile
from src.api.entities_api.services import account_erasure
from src.api.entities_api.services.erasure_state import (
    PENDING, erasure_state, erasures, require_mutable_user, subject_hash,
)
from src.api.entities_api.services.ingestion import erasure_inventory, inventory
from src.api.entities_api.services.ingestion.inventory_reconciliation import verify_owner
from src.api.entities_api.services.ingestion.lifecycle import Status, StoreStatus
from src.api.entities_api.services.ingestion.payload_contract import MANAGED_MARKER, RAW_MARKER
from src.api.entities_api.services.ingestion.physical_reconciliation import (
    reconcile_page, unowned_counts,
)
from src.api.entities_api.services.ingestion.source_deletion import soft_delete_source
from src.api.entities_api.services.ingestion.source_reconciliation import SourceReconciler
from src.api.entities_api.services.ingestion.store_deletion import begin_store_deletion
from src.api.entities_api.services.ingestion.vector_writer import point_id


def sweep(api, **kwargs):
    return reconcile_page(api.manager.client, api.sessions, "owner", "store", **kwargs)


def raw_point(api, *, metered):
    return api.manager.add_to_store("collection", ["unattached"], [[1.0, 0.0]],
                                    [{}], metered=metered)["point_ids"][0]


def native_point(api, assoc, source, generation):
    identifier = point_id(SimpleNamespace(association_id=assoc, generation=generation), 0)
    api.manager.client.upsert("collection", points=[models.PointStruct(
        id=identifier, vector=[1.0, 0.0],
        payload={MANAGED_MARKER: True, "file_id": assoc, "source_file_id": source,
                 "ingestion_generation": generation, "chunk_index": 0}
    )], wait=True)
    return identifier


def test_raw_orphan_cleanup_preserves_suspended_and_legacy(api):
    assert api.upload(RAW, headers={"Idempotency-Key": "retain"}).status_code == 200
    retained = api.state()[0][0].point_id
    assert api.upload(RAW, headers={"Idempotency-Key": "detach"}).status_code == 200
    row = next(row for row in api.state()[0] if row.point_id != retained)
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert inventory.record_raw(db, kind="detach", **row)
        assert begin_store_deletion(db, "owner", "store", "collection", permanent=False)
    orphan = raw_point(api, metered=True)
    legacy = raw_point(api, metered=False)
    before = api.state()
    assert sweep(api).candidates == 2 and len(api.physical()) == 4
    # An unconfirmed delete is retryable; SQL history must never change.
    with patch.object(api.manager.client, "delete", side_effect=TimeoutError):
        with pytest.raises(TimeoutError):
            sweep(api, apply=True)
    assert api.state() == before
    assert sweep(api, apply=True).removed == 2
    assert set(api.physical()) == {retained, legacy}
    assert orphan not in api.physical() and row.point_id not in api.physical()
    assert sweep(api, apply=True).removed == 0 and api.state() == before
    print("R1 | raw rollback/detach orphans, failed cleanup retry, suspended and legacy preserved")


def test_native_orphans_preserve_current_processing_and_published(api):
    seed_native(api)
    published = native_point(api, "attached", "source", "generation")
    stale = native_point(api, "attached", "source", "old")
    missing = native_point(api, "missing-association", "source", "old")
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.add(File(id="processing-source", user_id="owner", filename="p", bytes=4,
                    purpose="assistants"))
        db.add(VectorStoreFile(id="processing-assoc", vector_store_id="store",
                               source_file_id="processing-source", file_name="p", file_path="p",
                               status=Status.processing, ingestion_generation="active-generation"))
    processing = native_point(api, "processing-assoc", "processing-source", "active-generation")
    before = api.state()
    assert sweep(api, apply=True).removed == 2
    assert set(api.physical()) == {published, processing}
    assert stale not in api.physical() and missing not in api.physical()
    assert api.state() == before
    print("R2 | exact generation identity; current processing and publication retained")


def test_missing_physical_publication_blocks_cleanup(api):
    assert api.upload(RAW).status_code == 200
    point = api.state()[0][0].point_id
    api.manager.delete_points("collection", [point])
    orphan = raw_point(api, metered=True)
    before = api.state()
    with pytest.raises(inventory.InventoryConflict, match="published raw point missing"):
        sweep(api, apply=True)
    assert set(api.physical()) == {orphan} and api.state() == before
    print("R3 | missing physical publication is not an inferred detach")


def test_missing_sql_inventory_blocks_orphan_cleanup(api):
    assert api.upload(RAW).status_code == 200
    point = api.state()[0][0].point_id
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.execute(sa.text("DELETE FROM pd_raw_bytes WHERE point_id=:p"), {"p": point})
    before = api.state()
    with pytest.raises(inventory.InventoryConflict, match="published inventory missing"):
        sweep(api, apply=True)
    assert set(api.physical()) == {point} and api.state() == before
    print("R4 | immutable ledger protects a missing inventory row")


def test_cross_tenant_marked_point_blocks_page(api):
    with api.sessions.begin() as db:
        db.add(User(id="other"))
        db.flush()
        db.add(VectorStore(id="other-store", user_id="other", name="other",
                           collection_name="other-collection", vector_size=2,
                           distance_metric="COSINE", status=StoreStatus.active, config={}))
        db.add(File(id="other-source", user_id="other", filename="private", bytes=5,
                    purpose="assistants"))
    orphan = raw_point(api, metered=True)
    foreign = native_point(api, "other-assoc", "other-source", "generation")
    with pytest.raises(inventory.InventoryConflict, match="ownership conflict"):
        sweep(api, apply=True)
    assert set(api.physical()) == {orphan, foreign}
    print("R5 | a foreign identity blocks the entire destructive page")


def configure_erasure(api, monkeypatch):
    monkeypatch.setattr(account_erasure, "SessionLocal", api.sessions)
    with api.sessions.begin() as db:
        db.add(ApiKey(prefix="fixture", hashed_key="fixture-not-a-secret",
                      user_id="owner", is_active=True))


def cutoff(api):
    with api.sessions() as db:
        return db.execute(sa.text(
            "SELECT at_us,accounted FROM pd_vector_erasure_cutoffs WHERE subject_hash=:s"
        ), {"s": subject_hash("owner")}).one_or_none()


def events(api):
    with api.sessions() as db:
        return db.execute(sa.text(
            "SELECT action_name,from_bytes,to_bytes,at_us FROM pd_native_events "
            "WHERE payer='owner' ORDER BY owner_seq"
        )).all()


def test_erasure_quarantine_closes_inventory_before_physical_drain(api, monkeypatch):
    configure_erasure(api, monkeypatch)
    assert api.upload(RAW, headers={"Idempotency-Key": "retain"}).status_code == 200
    seed_native(api)
    native_point(api, "attached", "source", "generation")
    with api.sessions.begin() as db:
        assert soft_delete_source(db, "owner", "source")
        stamp = inventory.clock_us(db)
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, True)
    final = events(api)
    assert final[-2:] == [("detach", 13, 13, stamp), ("detach", 13, 0, stamp)]
    assert account_erasure.begin_erasure("owner") == PENDING
    assert events(api) == final and len(api.physical()) == 2
    with api.sessions.begin() as db:
        assert erasure_state(db, "owner") == PENDING
        assert not db.scalar(sa.select(ApiKey.is_active))
        assert db.get(User, "owner") is not None
        erasure_inventory.assert_erasure_accounted(db, "owner")
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 1
        with pytest.raises(HTTPException):
            require_mutable_user(db, "owner")
    print("R6 | quarantine cutoff closes active and paused inventory once; credentials revoked")


def test_erasure_conflict_keeps_cutoff_and_retries_original_time(api, monkeypatch):
    configure_erasure(api, monkeypatch)
    assert api.upload(RAW).status_code == 200
    row = dict(api.state()[0][0])
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        stamp = inventory.clock_us(db)
        db.execute(sa.text("DELETE FROM pd_raw_bytes"))
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp)
    before = events(api)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, False) and events(api) == before
    storage = Mock()
    with pytest.raises(HTTPException) as error:
        account_erasure.erase_user(storage, "owner")
    assert error.value.status_code == 409
    storage._erase_physical_files.assert_not_called()
    storage._erase_vector_store_collections.assert_not_called()
    with api.sessions.begin() as db:
        assert not db.scalar(sa.select(ApiKey.is_active))
        assert erasure_state(db, "owner") == PENDING
        # Test-only restoration of the exact verified row, not a repair API.
        db.execute(User.metadata.tables["pd_raw_bytes"].insert().values(**row))
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp + 10000000)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, True)
    assert events(api)[-1] == ("detach", 13, 0, stamp)
    print("R7 | inconsistent history blocks cleanup, retries the original cutoff after repair")


def test_prior_pending_erasure_does_not_invent_cutoff(api, monkeypatch):
    configure_erasure(api, monkeypatch)
    assert api.upload(RAW).status_code == 200
    with api.sessions.begin() as db:
        db.execute(erasures.insert().values(subject_hash=subject_hash("owner"),
                                           state=PENDING, created_at=1))
    before = events(api)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) is None and events(api) == before
    with api.sessions() as db:
        with pytest.raises(inventory.InventoryConflict):
            erasure_inventory.assert_erasure_accounted(db, "owner")
    print("R8 | no invented cutoff for a pre-upgrade pending erasure")


def test_expiry_drained_at_erasure_cutoff(api, monkeypatch):
    configure_erasure(api, monkeypatch)
    stamp = 1800000000 * 1000000
    deadline = stamp + 1000000
    monkeypatch.setattr(inventory, "clock_us", lambda _: stamp)
    seed_native(api, expires=datetime(1970, 1, 1) + timedelta(microseconds=deadline))
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp + 2000000)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp + 2000000, True)
    assert events(api) == [
        ("publish", 0, 4105, stamp), ("suspend", 4105, 0, deadline),
        ("detach", 0, 0, stamp + 2000000),
    ]
    print("R9 | scheduled expiry precedes the exact erasure boundary")


def test_missing_source_does_not_fabricate_metered_detach(api):
    seed_native(api)
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.execute(sa.delete(File).where(File.id == "source"))
    before = events(api)
    with pytest.raises(inventory.InventoryConflict, match="requires reconciliation"):
        SourceReconciler(api.manager.client, api.sessions).tombstone("owner", "attached")
    assert events(api) == before
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        with pytest.raises(inventory.InventoryConflict, match="source ownership or locator"):
            verify_owner(db, "owner")
    print("R10 | inferred source loss is unresolved, never a fabricated historical detach")


def test_unowned_inventory_report_is_read_only(api):
    assert api.upload(RAW).status_code == 200
    with api.sessions.begin() as db:
        db.execute(sa.text("UPDATE pd_raw_bytes SET payer='missing-owner'"))
    before = events(api)
    with api.sessions() as db:
        assert unowned_counts(db)["pd_raw_bytes"] == 1
    assert events(api) == before and len(api.state()[0]) == 1
    print("R11 | orphaned SQL ownership detected without mutation")
