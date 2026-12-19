"""Core-controlled funding, real HTTP/data-plane/SQL transaction, synthetic Portal peer.

The journal requires independent transactions; SQLite smoke cannot prove this.
"""
import os
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from unittest.mock import patch
from pd_raw_publication_proof import (
    RAW, api, billing_revision, engine, schema,  # noqa: F401 -- imported proof fixtures
)
from src.api.entities_api.clients.vector_storage_bridge import (
    HOUR_US, StorageBridgeUnavailable, StorageCreditUnavailable, VectorStorageBridge, fingerprint,
)
from src.api.entities_api.models.models import File, VectorStore
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.ingestion import inventory, storage_entitlement as billing, visibility
from src.api.entities_api.services.ingestion.lifecycle import StoreStatus

pytestmark = pytest.mark.skipif(
    os.environ.get("PD_PROOF_MODE") != "mysql", reason="MySQL journal proof required",
)


class Peer:
    """Synthetic financial authority; use actual transport response binding checks."""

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
        self.calls.append((action, body))
        if action == "close":
            assert self.seq == body["owner_seq"] and self.bytes == 0
            if self.fail == action:
                self.fail = None
                raise StorageBridgeUnavailable("lost closure acknowledgement")
            return dict(receipt_digest=fingerprint(dict(**body, amount_nanos=0)), amount_nanos="0")
        if action == "enroll":
            self.until = (body["at_us"] // HOUR_US + 1) * HOUR_US
            self.cursor = body["at_us"]
            return dict(payer=body["payer"], enrollment_digest=fingerprint(body),
                        enrolled_at_us=body["at_us"], initial_funded_until_us=self.until,
                        tariff_version="vector-storage-dev-v1")
        if action in ("authorize", "renew"):
            aid = body["authorization_id"]
            if self.reject:
                raise StorageCreditUnavailable("proof")
            if aid not in self.grants:
                if action == "authorize":
                    proposal = body["change"]
                    first = proposal[0] if isinstance(proposal, list) else proposal
                    assert first["owner_seq"] == self.seq + 1
                    evidence = dict(authorization_id=aid, proposal=body["change"],
                                    tariff_version="vector-storage-dev-v1",
                                    quoted_at_us=body["quoted_at_us"], valid_until_us=self.until,
                                    reserved_nanos=0)
                else:
                    until = (body["quoted_at_us"] // HOUR_US + 1) * HOUR_US
                    evidence = dict(kind="renewal", authorization_id=aid, owner=body["payer"],
                                    owner_seq=self.seq, indexed_bytes=self.bytes,
                                    quoted_at_us=body["quoted_at_us"], valid_until_us=until,
                                    reserved_nanos=0, tariff_version="vector-storage-dev-v1",
                                    cursor_us=self.cursor)
                self.grants[aid] = dict(authorization_id=aid, binding_digest=fingerprint(evidence),
                                       valid_until_us=evidence["valid_until_us"],
                                       reserved_nanos="0", state="pending")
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
                assert [e["owner_seq"] for e in events] == list(range(self.seq + 1, self.seq + 1 + len(events)))
                if change["to_bytes"] > change["from_bytes"]:
                    assert self.grants[body["authorization_id"]]["binding_digest"] == body["binding_digest"]
                self.seq += len(events)
                self.bytes += change["to_bytes"] - events[0]["from_bytes"]
                self.cursor = body["at_us"]
                self.receipts[op] = dict(op_key=op, owner_seq=self.seq, receipt_digest=fingerprint(body))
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
            return dict(authorization_id=body["authorization_id"], outcome_digest=fingerprint(evidence),
                        state="confirmed" if action == "confirm-renewal" else "rejected")
        if action == "cutoff":
            assert body["owner_seq"] == self.seq and body["indexed_bytes"] == self.bytes
            evidence = {k: v for k, v in body.items() if k != "payer"}
            evidence.update(owner=body["payer"], tariff_version="vector-storage-dev-v1")
            self.cursor = body["cutoff_us"]
            return dict(cutoff_us=self.cursor, receipt_digest=fingerprint(evidence), kind="funded")
        if action == "settle-day":
            return dict(day_end_us=body["day_end_us"], amount_nanos="0",
                        calculation_digest=fingerprint(body))
        raise AssertionError(action)


@pytest.fixture
def cohort(api, monkeypatch):
    # Start with a brand new owner, then establish a fresh store after the
    # durable enrollment. The shared fixture already provisioned the test collection.
    with api.sessions.begin() as db:
        db.execute(sa.delete(VectorStore).where(VectorStore.id == "store"))
    peer = Peer()
    bridge = VectorStorageBridge("https://proof.invalid", "a" * 64)
    monkeypatch.setattr(VectorStorageBridge, "load", lambda: bridge)
    monkeypatch.setattr(VectorStorageBridge, "_post", lambda self, action, body: peer.post(action, body))
    clock = SimpleNamespace(now=10 * HOUR_US + 1_000_000)
    # Both logical event timestamps and query checks use the same synthetic
    # clock; production uses the authoritative MySQL clock.
    monkeypatch.setattr(inventory, "clock_us", lambda db: clock.now)
    assert billing.enroll(api.sessions, "owner") == "enrolling"
    assert billing.reconcile_once(api.sessions, "owner") == "enrolled"
    with api.sessions.begin() as db:
        db.add(VectorStore(id="store", name="test", user_id="owner", collection_name="collection",
                           vector_size=2, distance_metric="COSINE", status=StoreStatus.active,
                           config={}, file_count=0))
    return api, peer, clock


def step(api, **kwargs):
    return billing.reconcile_once(api.sessions, "owner", **kwargs)


def test_funded_publication_receipt_recovery_and_hour_fence(cohort):
    api, peer, clock = cohort
    with api.sessions.begin() as db:
        ctx = MigrationContext.configure(db.connection())
        with Operations.context(ctx), patch.object(billing_revision.context, "is_offline_mode", return_value=False):
            with pytest.raises(RuntimeError, match="Refusing to discard"):
                billing_revision.downgrade()
    assert api.upload(RAW).status_code == 200
    assert len(api.search()) == 1
    assert api.upload(RAW).status_code == 503  # previous grant not reconciled
    peer.fail = "publication"
    with pytest.raises(StorageBridgeUnavailable):
        step(api)
    assert step(api) == "publication" and peer.seq == 1
    clock.now = peer.until
    with pytest.raises(StorageBridgeUnavailable):
        visibility.query_visible_store(api.manager, owner_id="owner", store_id="store",
                                       query_vector=[1.0, 0.0], session_factory=api.sessions)
    assert step(api) == "cutoff"
    assert step(api) == "renewal-prepared"
    assert step(api) == "renewal-grant"
    assert len(api.search()) == 1
    assert step(api) == "renewal-confirmed"
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication" and peer.seq == 2
    print("CORE | committed grant, lost publication ack, funded horizon, renewal")


def test_lost_grant_ack_fences_rollback_before_release(cohort):
    api, peer, _ = cohort
    peer.fail = "authorize"
    assert api.upload(RAW).status_code == 503
    assert not api.search() and not api.state()[0] and not api.physical()
    assert api.upload(RAW).status_code == 503
    assert step(api) == "rejected"
    assert [action for action, _ in peer.calls].count("reject") == 1
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication"
    print("CORE | durable grant intent survives rollback, positive rejection fence")


def test_insufficient_credit_and_flag_off_never_publish(cohort, monkeypatch):
    api, peer, _ = cohort
    peer.reject = True
    assert api.upload(RAW).status_code == 402
    assert not api.search() and not api.physical()
    peer.reject = False
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "0")
    assert api.upload(RAW).status_code == 503
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "1")
    batch = dict(texts=["a", "b"], vectors=[[1.0, 0.0]] * 2, metadata=[{}, {}])
    peer.reject = True
    assert api.upload(batch).status_code == 402
    assert not api.physical() and not api.state()[1]
    peer.reject = False
    assert not api.search()
    assert api.upload(RAW).status_code == 200
    assert step(api) == "publication"


def test_batch_request_limits_and_funding(cohort):
    api, peer, _ = cohort

    def batch(count, text="a"):
        return dict(texts=[text] * count, vectors=[[1.0, 0.0]] * count, metadata=[{}] * count)

    assert api.upload(batch(501)).status_code == 422
    assert api.upload(batch(500, "x" * 17000)).status_code == 422
    assert not peer.grants
    assert api.upload(batch(500)).status_code == 200
    assert len(peer.grants) == 1
    assert len(api.state()[1]) == 500
    assert step(api) == "publication"
    assert peer.seq == 500 and peer.bytes == 4500


def test_batch_replay_and_lost_publication(cohort):
    api, peer, _ = cohort
    batch = dict(texts=["a", "b"], vectors=[[1.0, 0.0]] * 2, metadata=[{}, {}])
    headers = {"Idempotency-Key": "funded-batch"}
    assert api.upload(batch, headers).status_code == 200
    assert api.upload(batch, headers).status_code == 200
    assert len(peer.grants) == 1 and len(api.search()) == 2
    assert api.state()[1] == [(1, 1, 0, 9), (2, 2, 9, 18)]
    peer.fail = "publication"
    with pytest.raises(StorageBridgeUnavailable):
        step(api)
    assert step(api) == "publication"
    assert peer.seq == 2 and peer.bytes == 18 and len(peer.receipts) == 1
    assert step(api) == "idle"


@pytest.mark.parametrize("failure", ["grant", "physical", "expiry"])
def test_batch_rollback_fences_all_points(cohort, failure):
    api, peer, clock = cohort
    batch = dict(texts=["a", "b"], vectors=[[1.0, 0.0]] * 2, metadata=[{}, {}])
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
        assert api.upload(batch).status_code == 503
    assert api.state() == ([], [], [], 0)
    assert len(api.physical()) == (0 if failure == "grant" else 2)
    if failure != "expiry":
        assert not api.search()
    assert step(api) == "rejected"
    assert len(peer.grants) == 1 and not peer.receipts
    assert [action for action, _ in peer.calls].count("reject") == 1


def test_enrollment_cannot_import_existing_inventory(api, monkeypatch):
    monkeypatch.setattr(VectorStorageBridge, "load",
                        lambda: VectorStorageBridge("https://proof.invalid", "a" * 64))
    assert api.upload(RAW).status_code == 200
    with pytest.raises(StorageBridgeUnavailable):
        billing.enroll(api.sessions, "owner")
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        assert billing.owner(db, "owner") is None
    assert len(api.search()) == 1


def test_native_publication_and_expiry_deletion(cohort):
    from datetime import datetime, timedelta

    from src.api.entities_api.services.ingestion.embeddings import MODEL_IDENTITY
    from src.api.entities_api.services.ingestion.lifecycle import IngestionLifecycle
    from src.api.entities_api.services.ingestion.vector_writer import GenerationWriter
    from src.api.entities_api.services.ingestion.execution import execute_claim

    api, peer, clock = cohort
    api.manager.client.delete_collection("collection")
    api.manager.create_store("collection", vector_size=1024)
    # Leave source expiry null: the worker's claim clock is real wall time,
    # while this proof deliberately advances the inventory/funding clock.
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        store = db.get(VectorStore, "store")
        store.vector_size = 1024
        store.embedding_model = MODEL_IDENTITY
        db.add(File(id="source", user_id="owner", filename="source.txt",
                    bytes=5, purpose="assistants"))
    lifecycle = IngestionLifecycle(api.sessions)
    assoc = lifecycle.admit("owner", "store", "source")
    claim = lifecycle.claim("owner", assoc)
    writer = GenerationWriter(api.manager.client)
    encoder = SimpleNamespace(identity=MODEL_IDENTITY, fits=lambda _: True,
                              encode=lambda texts: [[1.0] + [0.0] * 1023 for _ in texts])
    assert execute_claim(lifecycle, claim, encoder, writer,
                         downloader=lambda _lc, _claim, path: path.write_bytes(b"hello")) == 1
    assert len(api.search(1024)) == 1
    assert step(api) == "publication"
    assert peer.bytes == 4101
    with api.sessions.begin() as db:
        require_mutable_user(db, "owner")
        db.get(File, "source").expires_at = datetime(1970, 1, 1) + timedelta(microseconds=clock.now + 1)
    clock.now += 2
    assert step(api) == "expiry"
    assert step(api) == "publication"
    assert peer.bytes == 0
    print("CORE | native generation receipt and exact expiry reduction")


def test_existing_unmarked_inventory_blocks_activation(api, monkeypatch):
    monkeypatch.setattr(VectorStorageBridge, "load", lambda: object())
    api.manager.add_to_store("collection", ["legacy"], [[1.0, 0.0]], [{}])
    with pytest.raises(inventory.InventoryConflict, match="unclassified"):
        billing.enroll_existing(api.sessions, "owner", api.manager.client)
    with api.sessions() as db:
        assert billing.owner(db, "owner") is None
    assert len(api.physical()) == 1


def test_wallet_closure_replays_before_erasure(cohort, monkeypatch):
    from src.api.entities_api.daemons.reconcile_vector_storage_billing import advance
    from src.api.entities_api.services import erasure_state
    from src.api.entities_api.services.ingestion import erasure_inventory as erasure

    api, peer, clock = cohort
    assert api.upload(RAW).status_code == 200
    # Leave the committed publication unacknowledged when quarantine begins.
    clock.now += 500_000
    monkeypatch.setattr(erasure, "clock_us", lambda db: clock.now)
    monkeypatch.setattr(erasure, "time", SimpleNamespace(time_ns=lambda: clock.now * 1000))
    with api.sessions.begin() as db:
        erasure_state.lock_user(db, "owner")
        db.execute(erasure_state.erasures.insert().values(
            subject_hash=erasure_state.subject_hash("owner"), state=erasure_state.PENDING,
            created_at=clock.now // 1_000_000,
        ))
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
