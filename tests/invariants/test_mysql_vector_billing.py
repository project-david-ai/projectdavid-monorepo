"""Storage billing of enrolled owners on a MySQL server (spec 008, FR-019): Core's writers, its
journal in a transaction of its own, the real transport's binding checks and a synthetic billing
service. SQLite cannot show this: the journal must commit beside the publication."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations

from vector_billing_support import (  # noqa: F401 (the fixtures are used by name)
    EPOCH,
    RAW,
    api,
    cohort,
    revision,
    sessions,
    vector_engine,
)

pytestmark = pytest.mark.mysql

BATCH = dict(texts=["a", "b"], vectors=[[1.0, 0.0]] * 2, metadata=[{}, {}])


def step(api, **kwargs):
    from src.api.entities_api.services.ingestion import storage_entitlement as billing

    return billing.reconcile_once(api.sessions, "owner", **kwargs)


@pytest.mark.invariant("INV-KNW-20")
def test_growth_is_funded_before_it_is_visible_and_the_hour_ends_it(cohort):
    from src.api.entities_api.clients.vector_storage_bridge import (
        StorageBridgeUnavailable,
    )
    from src.api.entities_api.services.ingestion import visibility

    api, peer, clock = cohort
    billing_revision = revision("c5e3a9138b72_vector_billing_transport")
    with api.sessions.begin() as db:
        ctx = MigrationContext.configure(db.connection())
        with Operations.context(ctx), patch.object(
            billing_revision.context, "is_offline_mode", return_value=False
        ):
            with pytest.raises(RuntimeError, match="Refusing to discard"):
                billing_revision.downgrade()
    assert api.upload(RAW).status_code == 200
    assert len(api.search()) == 1
    assert api.upload(RAW).status_code == 503  # the last grant is not reconciled
    peer.fail = "publication"
    with pytest.raises(StorageBridgeUnavailable):
        step(api)
    assert step(api) == "publication" and peer.seq == 1
    clock.now = peer.until
    with pytest.raises(StorageBridgeUnavailable):
        visibility.query_visible_store(
            api.manager,
            owner_id="owner",
            store_id="store",
            query_vector=[1.0, 0.0],
            session_factory=api.sessions,
        )
    assert step(api) == "cutoff"
    assert step(api) == "renewal-prepared"
    assert step(api) == "renewal-grant"
    assert len(api.search()) == 1
    assert step(api) == "renewal-confirmed"
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication" and peer.seq == 2


@pytest.mark.invariant("INV-KNW-20")
def test_a_grant_whose_reply_is_lost_is_rejected_before_it_is_used(cohort):
    api, peer, _ = cohort
    peer.fail = "authorize"
    assert api.upload(RAW).status_code == 503
    assert not api.search() and not api.state()[0] and not api.physical()
    assert api.upload(RAW).status_code == 503
    assert step(api) == "rejected"
    assert [action for action, _ in peer.calls].count("reject") == 1
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication"


@pytest.mark.invariant("INV-KNW-20")
def test_without_credit_or_without_the_ledger_nothing_is_published(cohort, monkeypatch):
    api, peer, _ = cohort
    peer.reject = True
    assert api.upload(RAW).status_code == 402
    assert not api.search() and not api.physical()
    peer.reject = False
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "0")
    assert api.upload(RAW).status_code == 503
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "1")
    peer.reject = True
    assert api.upload(BATCH).status_code == 402
    assert not api.physical() and not api.state()[1]
    peer.reject = False
    assert not api.search()
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication"


@pytest.mark.invariant("INV-KNW-20")
def test_a_batch_is_bounded_and_funded_as_one(cohort):
    api, peer, _ = cohort

    def batch(count, text="a"):
        return dict(
            texts=[text] * count,
            vectors=[[1.0, 0.0]] * count,
            metadata=[{}] * count,
        )

    assert api.upload(batch(501)).status_code == 422
    assert api.upload(batch(500, "x" * 17000)).status_code == 422
    assert not peer.grants
    assert api.upload(batch(500)).status_code == 200
    assert len(peer.grants) == 1
    assert len(api.state()[1]) == 500
    assert step(api) == "publication"
    assert peer.seq == 500 and peer.bytes == 4500


@pytest.mark.invariant("INV-KNW-20", "INV-KNW-21")
def test_a_funded_batch_is_charged_once_however_often_it_is_sent(cohort):
    from src.api.entities_api.clients.vector_storage_bridge import (
        StorageBridgeUnavailable,
    )

    api, peer, _ = cohort
    headers = {"Idempotency-Key": "funded-batch"}
    assert api.upload(BATCH, headers).status_code == 200
    assert api.upload(BATCH, headers).status_code == 200
    assert len(peer.grants) == 1 and len(api.search()) == 2
    assert api.state()[1] == [(1, 1, 0, 9), (2, 2, 9, 18)]
    peer.fail = "publication"
    with pytest.raises(StorageBridgeUnavailable):
        step(api)
    assert step(api) == "publication"
    assert peer.seq == 2 and peer.bytes == 18 and len(peer.receipts) == 1
    assert step(api) == "idle"


@pytest.mark.invariant("INV-KNW-20")
@pytest.mark.parametrize("failure", ["grant", "physical", "expiry"])
def test_a_batch_that_fails_is_released_as_one(cohort, failure):
    api, peer, clock = cohort
    original = api.manager.add_to_store

    def upsert(*args, **kwargs):
        result = original(*args, **kwargs)
        if failure == "physical":
            raise RuntimeError("lost physical write response")
        clock.now = peer.until
        return result

    if failure == "grant":
        peer.fail = "authorize"
    with patch.object(api.manager, "add_to_store", side_effect=upsert):
        assert api.upload(BATCH).status_code == 503
    assert api.state() == ([], [], [], 0)
    assert len(api.physical()) == (0 if failure == "grant" else 2)
    if failure != "expiry":
        assert not api.search()
    assert step(api) == "rejected"
    assert len(peer.grants) == 1 and not peer.receipts
    assert [action for action, _ in peer.calls].count("reject") == 1


@pytest.mark.invariant("INV-KNW-20")
def test_an_owner_with_stored_bytes_is_not_enrolled_as_new(api, monkeypatch):
    from src.api.entities_api.clients.vector_storage_bridge import (
        StorageBridgeUnavailable,
        VectorStorageBridge,
    )
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion import storage_entitlement as billing

    monkeypatch.setattr(
        VectorStorageBridge,
        "load",
        lambda: VectorStorageBridge("https://proof.invalid", "a" * 64),
    )
    assert api.upload(RAW).status_code == 200
    with pytest.raises(StorageBridgeUnavailable):
        billing.enroll(api.sessions, "owner")
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert billing.owner(db, "owner") is None
    assert len(api.search()) == 1


@pytest.mark.invariant("INV-KNW-20")
def test_bytes_that_no_row_classifies_block_the_enrollment(api, monkeypatch):
    from src.api.entities_api.clients.vector_storage_bridge import VectorStorageBridge
    from src.api.entities_api.services.ingestion import inventory
    from src.api.entities_api.services.ingestion import storage_entitlement as billing

    monkeypatch.setattr(VectorStorageBridge, "load", lambda: object())
    api.manager.add_to_store("collection", ["legacy"], [[1.0, 0.0]], [{}])
    with pytest.raises(inventory.InventoryConflict, match="unclassified"):
        billing.enroll_existing(api.sessions, "owner", api.manager.client)
    with api.sessions() as db:
        assert billing.owner(db, "owner") is None
    assert len(api.physical()) == 1


@pytest.mark.invariant("INV-KNW-20")
def test_a_publication_and_its_expiry_are_both_delivered(cohort):
    from src.api.entities_api.models.models import File, VectorStore
    from src.api.entities_api.services.erasure_state import require_mutable_user
    from src.api.entities_api.services.ingestion.embeddings import MODEL_IDENTITY
    from src.api.entities_api.services.ingestion.execution import execute_claim
    from src.api.entities_api.services.ingestion.lifecycle import IngestionLifecycle
    from src.api.entities_api.services.ingestion.vector_writer import GenerationWriter

    api, peer, clock = cohort
    api.manager.client.delete_collection("collection")
    api.manager.create_store("collection", vector_size=1024)
    # The source gets no expiry yet: the worker's claim clock is the real one, while this test
    # moves the clock of the ledger.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        store = db.get(VectorStore, "store")
        store.vector_size = 1024
        store.embedding_model = MODEL_IDENTITY
        db.add(
            File(
                id="source",
                user_id="owner",
                filename="source.txt",
                bytes=5,
                purpose="assistants",
            )
        )
    lifecycle = IngestionLifecycle(api.sessions)
    assoc = lifecycle.admit("owner", "store", "source")
    claim = lifecycle.claim("owner", assoc)
    writer = GenerationWriter(api.manager.client)
    encoder = SimpleNamespace(
        identity=MODEL_IDENTITY,
        fits=lambda _: True,
        encode=lambda texts: [[1.0] + [0.0] * 1023 for _ in texts],
    )
    assert (
        execute_claim(
            lifecycle,
            claim,
            encoder,
            writer,
            downloader=lambda _lc, _claim, path: path.write_bytes(b"hello"),
        )
        == 1
    )
    assert len(api.search(1024)) == 1
    assert step(api) == "publication"
    assert peer.bytes == 4101
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.get(File, "source").expires_at = EPOCH + timedelta(
            microseconds=clock.now + 1
        )
    clock.now += 2
    assert step(api) == "expiry"
    assert step(api) == "publication"
    assert peer.bytes == 0


@pytest.mark.invariant("INV-KNW-20")
def test_an_erasure_waits_until_the_storage_account_is_closed(cohort, monkeypatch):
    from src.api.entities_api.clients.vector_storage_bridge import (
        HOUR_US,
        StorageBridgeUnavailable,
    )
    from src.api.entities_api.daemons.reconcile_vector_storage_billing import advance
    from src.api.entities_api.services import erasure_state
    from src.api.entities_api.services.ingestion import erasure_inventory as erasure
    from src.api.entities_api.services.ingestion import inventory

    api, peer, clock = cohort
    assert api.upload(RAW).status_code == 200
    # The committed publication is not yet delivered when the quarantine begins.
    clock.now += 500_000
    monkeypatch.setattr(erasure, "clock_us", lambda db: clock.now)
    monkeypatch.setattr(
        erasure, "time", SimpleNamespace(time_ns=lambda: clock.now * 1000)
    )
    with api.sessions.begin() as db:
        erasure_state.lock_user(db, "owner")
        db.execute(
            erasure_state.erasures.insert().values(
                subject_hash=erasure_state.subject_hash("owner"),
                state=erasure_state.PENDING,
                created_at=clock.now // 1_000_000,
            )
        )
        erasure.prepare_erasure_accounting(db, "owner", newly_quarantined=True)
    assert not api.state()[0]
    peer.fail = "close"
    with pytest.raises(StorageBridgeUnavailable, match="lost closure"):
        advance(api.sessions, "owner")
    with api.sessions() as db:
        with pytest.raises(inventory.InventoryConflict):
            erasure.assert_erasure_accounted(db, "owner")
    clock.now += 25 * HOUR_US
    assert advance(api.sessions, "owner") == "wallet-closed"
    with api.sessions() as db:
        erasure.assert_erasure_accounted(db, "owner")
    attempts = [body for action, body in peer.calls if action == "close"]
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert all(action != "renew" for action, _ in peer.calls)
