"""What may be removed from the vector database, and the cut-off that an account erasure takes,
on a MySQL server (spec 008, FR-018 and FR-019): Core's SQL writers, the sweep of unattached
points and the erasure, an in-memory Qdrant."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from vector_billing_support import (  # noqa: F401 (the fixtures are used by name)
    EPOCH,
    RAW,
    api,
    native_point,
    raw_point,
    seed_native,
    sessions,
    vector_engine,
)

pytestmark = pytest.mark.mysql


def sweep(api, **kwargs):
    from src.api.entities_api.services.ingestion.physical_reconciliation import (
        reconcile_page,
    )

    return reconcile_page(
        api.manager.client, api.sessions, "owner", "store", **kwargs
    )


@pytest.mark.invariant("INV-KNW-19")
def test_the_sweep_removes_orphans_and_keeps_paused_and_legacy_points(api):
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.store_deletion import (
        begin_store_deletion,
    )

    assert api.upload(RAW, headers={"Idempotency-Key": "retain"}).status_code == 200
    retained = api.state()[0][0].point_id
    assert api.upload(RAW, headers={"Idempotency-Key": "detach"}).status_code == 200
    row = next(row for row in api.state()[0] if row.point_id != retained)
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert inventory.record_raw(db, kind="detach", **row)
        assert begin_store_deletion(
            db, "owner", "store", "collection", permanent=False
        )
    orphan = raw_point(api, metered=True)
    legacy = raw_point(api, metered=False)
    before = api.state()
    assert sweep(api).candidates == 2 and len(api.physical()) == 4
    # A removal that was not confirmed can be repeated; the SQL history never changes.
    with patch.object(api.manager.client, "delete", side_effect=TimeoutError):
        with pytest.raises(TimeoutError):
            sweep(api, apply=True)
    assert api.state() == before
    assert sweep(api, apply=True).removed == 2
    assert set(api.physical()) == {retained, legacy}
    assert orphan not in api.physical() and row.point_id not in api.physical()
    assert sweep(api, apply=True).removed == 0 and api.state() == before


@pytest.mark.invariant("INV-KNW-19")
def test_the_sweep_keeps_the_generation_that_is_published_or_being_built(api):
    from src.api.entities_api.models.models import File, VectorStoreFile
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion.lifecycle import Status

    seed_native(api)
    published = native_point(api, "attached", "source", "generation")
    stale = native_point(api, "attached", "source", "old")
    missing = native_point(api, "missing-association", "source", "old")
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.add(
            File(
                id="processing-source",
                user_id="owner",
                filename="p",
                bytes=4,
                purpose="assistants",
            )
        )
        db.add(
            VectorStoreFile(
                id="processing-assoc",
                vector_store_id="store",
                source_file_id="processing-source",
                file_name="p",
                file_path="p",
                status=Status.processing,
                ingestion_generation="active-generation",
            )
        )
    processing = native_point(
        api, "processing-assoc", "processing-source", "active-generation"
    )
    before = api.state()
    assert sweep(api, apply=True).removed == 2
    assert set(api.physical()) == {published, processing}
    assert stale not in api.physical() and missing not in api.physical()
    assert api.state() == before


@pytest.mark.invariant("INV-KNW-19")
def test_a_published_point_that_is_missing_stops_the_sweep(api):
    from src.api.entities_api.services.ingestion import inventory

    assert api.upload(RAW).status_code == 200
    point = api.state()[0][0].point_id
    api.manager.delete_points("collection", [point])
    orphan = raw_point(api, metered=True)
    before = api.state()
    with pytest.raises(inventory.InventoryConflict, match="published raw point missing"):
        sweep(api, apply=True)
    assert set(api.physical()) == {orphan} and api.state() == before


@pytest.mark.invariant("INV-KNW-19")
def test_an_inventory_row_that_the_ledger_names_and_sql_lacks_stops_the_sweep(api):
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory

    assert api.upload(RAW).status_code == 200
    point = api.state()[0][0].point_id
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.execute(sa.text("DELETE FROM pd_raw_bytes WHERE point_id=:p"), {"p": point})
    before = api.state()
    with pytest.raises(inventory.InventoryConflict, match="published inventory missing"):
        sweep(api, apply=True)
    assert set(api.physical()) == {point} and api.state() == before


@pytest.mark.invariant("INV-KNW-19", "INV-KNW-03")
def test_a_point_of_another_owner_stops_the_whole_page(api):
    from projectdavid_orm import User
    from src.api.entities_api.models.models import File, VectorStore
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.lifecycle import StoreStatus

    with api.sessions.begin() as db:
        db.add(User(id="other", email_verified=False, is_admin=False))
        db.flush()
        db.add(
            VectorStore(
                id="other-store",
                user_id="other",
                name="other",
                collection_name="other-collection",
                vector_size=2,
                distance_metric="COSINE",
                status=StoreStatus.active,
                config={},
                file_count=0,
            )
        )
        db.add(
            File(
                id="other-source",
                user_id="other",
                filename="private",
                bytes=5,
                purpose="assistants",
            )
        )
    orphan = raw_point(api, metered=True)
    foreign = native_point(api, "other-assoc", "other-source", "generation")
    with pytest.raises(inventory.InventoryConflict, match="ownership conflict"):
        sweep(api, apply=True)
    assert set(api.physical()) == {orphan, foreign}


@pytest.mark.invariant("INV-KNW-19")
def test_a_source_that_is_gone_is_never_turned_into_a_detach(api):
    from src.api.entities_api.models.models import File
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion.inventory_reconciliation import (
        verify_owner,
    )
    from src.api.entities_api.services.ingestion.source_reconciliation import (
        SourceReconciler,
    )
    from vector_billing_support import ledger

    seed_native(api)
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.execute(sa.delete(File).where(File.id == "source"))
    before = ledger(api)
    with pytest.raises(inventory.InventoryConflict, match="requires reconciliation"):
        SourceReconciler(api.manager.client, api.sessions).tombstone("owner", "attached")
    assert ledger(api) == before
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        with pytest.raises(
            inventory.InventoryConflict, match="source ownership or locator"
        ):
            verify_owner(db, "owner")


@pytest.mark.invariant("INV-KNW-19")
def test_the_report_of_rows_without_an_owner_changes_nothing(api):
    from src.api.entities_api.services.ingestion.physical_reconciliation import (
        unowned_counts,
    )
    from vector_billing_support import ledger

    assert api.upload(RAW).status_code == 200
    with api.sessions.begin() as db:
        db.execute(sa.text("UPDATE pd_raw_bytes SET payer='missing-owner'"))
    before = ledger(api)
    with api.sessions() as db:
        assert unowned_counts(db)["pd_raw_bytes"] == 1
    assert ledger(api) == before and len(api.state()[0]) == 1


# --- the erasure of an account ------------------------------------------------------------------


@pytest.fixture
def erasure_api(api, monkeypatch):
    """The same owner with a key, so that the erasure has one to revoke."""
    from src.api.entities_api.models.models import ApiKey
    from src.api.entities_api.services import account_erasure

    monkeypatch.setattr(account_erasure, "SessionLocal", api.sessions)
    with api.sessions.begin() as db:
        db.add(
            ApiKey(
                prefix="fixture",
                hashed_key="fixture-not-a-secret",
                user_id="owner",
                is_active=True,
            )
        )
    return api


def cutoff(api):
    from src.api.entities_api.services.erasure_state import subject_hash

    with api.sessions() as db:
        return db.execute(
            sa.text(
                "SELECT at_us,accounted FROM pd_vector_erasure_cutoffs "
                "WHERE subject_hash=:s"
            ),
            {"s": subject_hash("owner")},
        ).one_or_none()


@pytest.mark.invariant("INV-KNW-20", "INV-KNW-19")
def test_the_quarantine_closes_the_inventory_before_anything_is_drained(
    erasure_api, monkeypatch
):
    from projectdavid_orm import User
    from src.api.entities_api.models.models import ApiKey
    from src.api.entities_api.services import account_erasure
    from src.api.entities_api.services.erasure_state import (
        PENDING,
        erasure_state,
        require_mutable_user,
    )
    from src.api.entities_api.services.ingestion import erasure_inventory, inventory
    from src.api.entities_api.services.ingestion.source_deletion import (
        soft_delete_source,
    )
    from vector_billing_support import ledger

    api = erasure_api
    assert api.upload(RAW, headers={"Idempotency-Key": "retain"}).status_code == 200
    seed_native(api)
    native_point(api, "attached", "source", "generation")
    with api.sessions.begin() as db:
        assert soft_delete_source(db, "owner", "source")
        stamp = inventory.clock_us(db)
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, True)
    final = ledger(api)
    assert final[-2:] == [("detach", 13, 13, stamp), ("detach", 13, 0, stamp)]
    assert account_erasure.begin_erasure("owner") == PENDING
    assert ledger(api) == final and len(api.physical()) == 2
    with api.sessions.begin() as db:
        assert erasure_state(db, "owner") == PENDING
        assert not db.scalar(sa.select(ApiKey.is_active))
        assert db.get(User, "owner") is not None
        erasure_inventory.assert_erasure_accounted(db, "owner")
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 1
        with pytest.raises(HTTPException):
            require_mutable_user(db, "owner")


@pytest.mark.invariant("INV-KNW-20")
def test_an_inconsistent_history_blocks_the_erasure_and_keeps_its_cut_off(
    erasure_api, monkeypatch
):
    from src.api.entities_api.models.models import ApiKey
    from src.api.entities_api.services import account_erasure
    from src.api.entities_api.services.erasure_state import (
        PENDING,
        erasure_state,
        require_mutable_user,
    )
    from src.api.entities_api.services.ingestion import erasure_inventory, inventory
    from vector_billing_support import ledger

    api = erasure_api
    assert api.upload(RAW).status_code == 200
    row = dict(api.state()[0][0])
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        stamp = inventory.clock_us(db)
        db.execute(sa.text("DELETE FROM pd_raw_bytes"))
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp)
    before = ledger(api)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, False) and ledger(api) == before
    storage = Mock()
    with pytest.raises(HTTPException) as error:
        account_erasure.erase_user(storage, "owner")
    assert error.value.status_code == 409
    storage._erase_physical_files.assert_not_called()
    storage._erase_vector_store_collections.assert_not_called()
    with api.sessions.begin() as db:
        assert not db.scalar(sa.select(ApiKey.is_active))
        assert erasure_state(db, "owner") == PENDING
        # The exact row is put back by hand: no API repairs it.
        columns = ", ".join(row)
        values = ", ".join(f":{name}" for name in row)
        db.execute(
            sa.text(f"INSERT INTO pd_raw_bytes ({columns}) VALUES ({values})"), row
        )
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp + 10000000)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp, True)
    assert ledger(api)[-1] == ("detach", 13, 0, stamp)


@pytest.mark.invariant("INV-KNW-20")
def test_an_erasure_from_before_the_ledger_gets_no_made_up_cut_off(erasure_api):
    from src.api.entities_api.services import account_erasure
    from src.api.entities_api.services.erasure_state import (
        PENDING,
        erasures,
        subject_hash,
    )
    from src.api.entities_api.services.ingestion import erasure_inventory, inventory
    from vector_billing_support import ledger

    api = erasure_api
    assert api.upload(RAW).status_code == 200
    with api.sessions.begin() as db:
        db.execute(
            erasures.insert().values(
                subject_hash=subject_hash("owner"), state=PENDING, created_at=1
            )
        )
    before = ledger(api)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) is None and ledger(api) == before
    with api.sessions() as db:
        with pytest.raises(inventory.InventoryConflict):
            erasure_inventory.assert_erasure_accounted(db, "owner")


@pytest.mark.invariant("INV-KNW-20", "INV-KNW-19")
def test_an_expiry_that_is_due_comes_before_the_cut_off(erasure_api, monkeypatch):
    from src.api.entities_api.services import account_erasure
    from src.api.entities_api.services.erasure_state import PENDING
    from src.api.entities_api.services.ingestion import erasure_inventory, inventory
    from vector_billing_support import ledger

    api = erasure_api
    stamp = 1800000000 * 1000000
    deadline = stamp + 1000000
    monkeypatch.setattr(inventory, "clock_us", lambda _: stamp)
    seed_native(api, expires=EPOCH + timedelta(microseconds=deadline))
    monkeypatch.setattr(erasure_inventory, "clock_us", lambda _: stamp + 2000000)
    assert account_erasure.begin_erasure("owner") == PENDING
    assert cutoff(api) == (stamp + 2000000, True)
    assert ledger(api) == [
        ("publish", 0, 4105, stamp),
        ("suspend", 4105, 0, deadline),
        ("detach", 0, 0, stamp + 2000000),
    ]
