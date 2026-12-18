"""Lifecycle accounting proof on the actual Core SQL writers and owner fence."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pd_raw_publication_proof import (
    RAW,
    api,  # noqa: F401 (imported pytest fixture)
    engine,  # noqa: F401 (imported pytest fixture)
    lifecycle_revision,
    load,
    schema,  # noqa: F401 (imported pytest fixture)
)

from src.api.entities_api.models.models import (
    File,
    VectorStore,
    VectorStoreFile,
)
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.ingestion import inventory
from src.api.entities_api.services.ingestion.association_reconciliation import (
    lock_active_store,
)
from src.api.entities_api.services.ingestion.lifecycle import Status, StoreStatus
from src.api.entities_api.services.ingestion.source_deletion import soft_delete_source
from src.api.entities_api.services.ingestion.store_deletion import (
    begin_store_deletion,
    finish_store_deletion,
)

EPOCH = datetime(1970, 1, 1)


def ledger(api):
    with api.sessions() as db:
        return db.execute(sa.text(
            "SELECT action_name,from_bytes,to_bytes,at_us FROM pd_native_events "
            "WHERE payer='owner' ORDER BY owner_seq"
        )).all()


def total(api):
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        return inventory.store_bytes(db, "owner", "store")


def delete_store(db, permanent=False):
    return begin_store_deletion(db, "owner", "store", "collection", permanent=permanent)


def seed_native(api, *, expires=None, size=4105):
    claim = SimpleNamespace(user_id="owner", store_id="store", source_file_id="source",
                            association_id="attached", generation="generation")
    with api.sessions.begin() as db:
        lock_active_store(db, "owner", "store")
        db.add(File(id="source", user_id="owner", filename="source.txt", bytes=9,
                    purpose="assistants", expires_at=expires))
        db.add(VectorStoreFile(id="attached", vector_store_id="store", source_file_id="source",
                               file_name="source.txt", file_path="source.txt",
                               status=Status.completed, ingestion_generation="generation",
                               indexed_chunk_count=1))
        db.flush()
        assert inventory.record(db, claim, "publish", (size, "a"*64))
    return claim


def test_soft_store_rollback_pause_and_permanent_detach(api):
    assert api.upload(RAW, headers={"Idempotency-Key": "stable"}).status_code == 200
    assert total(api) == 13
    with api.sessions() as db:
        assert delete_store(db)
        assert inventory.store_bytes(db, "owner", "store") == 0
        db.rollback()
    assert total(api) == 13
    assert len(api.search()) == 1
    with api.sessions.begin() as db:
        assert delete_store(db)
    assert total(api) == 0
    assert len(api.physical()) == 1
    with api.sessions.begin() as db:
        assert delete_store(db)
    assert [(e[0], e[1], e[2]) for e in ledger(api)] == [
        ("publish", 0, 13), ("suspend", 13, 0)
    ]
    with api.sessions.begin() as db:
        assert delete_store(db, permanent=True)
    assert [(e[0], e[1], e[2]) for e in ledger(api)][-1] == ("detach", 0, 0)
    assert total(api) == 0
    with api.sessions.begin() as db:
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_inventory_pauses")) == 0
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_receipts")) == 1
        assert db.scalar(sa.text("SELECT COUNT(*) FROM pd_raw_bytes")) == 0
        ctx = MigrationContext.configure(db.connection())
        with Operations.context(ctx), patch.object(
            lifecycle_revision.context, "is_offline_mode", return_value=False
        ):
            with pytest.raises(RuntimeError, match="Refusing to discard lifecycle evidence"):
                lifecycle_revision.downgrade()
        assert finish_store_deletion(db, "owner", "store", "collection",
                                     remove_collection=api.manager.client.delete_collection)
    print("L1 | rollback, retained point and receipt, idempotent pause, zero-delta permanent detach")


def test_nested_source_store_pause_and_guarded_resume(api):
    assert api.upload(RAW, headers={"Idempotency-Key": "stable"}).status_code == 200
    seed_native(api)
    assert total(api) == 4118
    with api.sessions.begin() as db:
        assert soft_delete_source(db, "owner", "source")
    assert total(api) == 13
    with api.sessions.begin() as db:
        assert delete_store(db)
    assert total(api) == 0
    # There is no public restore endpoint. Exercise only the internal hook
    # after a simulated authorized SQL restoration under the owner fence.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        store = db.get(VectorStore, "store")
        store.deleted_at = None
        store.status = StoreStatus.active
        db.flush()
    assert not api.search()  # Manual restoration cannot expose paused raw data.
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
        "publish", "publish", "suspend", "suspend", "resume", "resume"
    ]
    print("L2 | nested pause, independent eligibility and original keyed receipt retained")


def test_expiry_precedes_later_publication_and_never_resumes(api, monkeypatch):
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
    print("L3 | expired at the deadline, not the poll; subsequent event ordered")


def test_idle_expiry_committed_independently_of_physical_cleanup(api, monkeypatch):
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
    print("L4 | idle logical expiry committed before physical cleanup")


def test_late_expiry_fails_closed(api, monkeypatch):
    stamp = 1800000000 * 1000000
    clock = [stamp]
    monkeypatch.setattr(inventory, "clock_us", lambda db: clock[0])
    seed_native(api)
    clock[0] += 3000000
    assert api.upload(RAW).status_code == 200
    # Inject an invalid out-of-band edit that bypasses the owner event protocol.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.get(File, "source").expires_at = EPOCH + timedelta(microseconds=stamp + 1000000)
    with api.sessions() as db:
        require_mutable_user(db, "owner")
        with pytest.raises(inventory.InventoryConflict, match="nonmonotonic"):
            inventory.flush_due_expiries(db, "owner", clock[0])
        db.rollback()
    assert len(ledger(api)) == 2 and total(api) == 4118
    print("L5 | late evidence rejected; no fabricated historical event")
