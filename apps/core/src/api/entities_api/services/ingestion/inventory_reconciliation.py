"""Independent inventory verification, with no inferred accounting mutations.

All current reads require the canonical owner lock. A mismatch is an
InventoryConflict, not authority to fabricate a missing event or delete data.
"""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from types import SimpleNamespace

from sqlalchemy import inspect, or_, select

from src.api.entities_api.models.models import Base, File, VectorStore, VectorStoreFile

from .inventory import require
from .lifecycle import Status, StoreStatus

_TABLES = (
    "pd_native_bytes",
    "pd_raw_bytes",
    "pd_native_events",
    "pd_inventory_pauses",
    "pd_raw_receipts",
)
CUTOFF_TABLE = "pd_vector_erasure_cutoffs"


def schema_available(db):
    inspector = inspect(db.connection())
    present = [inspector.has_table(name) for name in _TABLES]
    require(not any(present) or all(present), "incomplete reconciliation schema")
    return all(present)


def cutoff_available(db):
    return inspect(db.connection()).has_table(CUTOFF_TABLE)


def _table(name):
    return Base.metadata.tables[name]


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _native_key(payer, store, assoc, source, generation, action="publish"):
    return _hash(dict(p=payer, s=store, a=assoc, f=source, g=generation, k=action))


def _raw_key(point, action="publish"):
    return _hash(["raw-point-v1", point, action])


def _event_identity(event):
    return (
        event.payer,
        event.store_id,
        event.assoc,
        event.source_id,
        event.generation,
        event.digest,
    )


def _event_key(event, kind, action="publish"):
    if kind == "raw":
        return _raw_key(event.assoc, action)
    return _native_key(
        event.payer,
        event.store_id,
        event.assoc,
        event.source_id,
        event.generation,
        action,
    )


@dataclass
class Unit:
    kind: str
    identity: tuple
    size: int
    paused_at: int | None = None


@dataclass
class Snapshot:
    stores: dict
    native: list
    raw: list
    live: dict
    totals: dict
    last_us: int
    event_count: int


def _replay(events, payer):
    """Independently replay a complete owner stream including zero-delta detaches."""
    live = {}
    published = set()
    totals = defaultdict(int)
    store_versions = defaultdict(int)
    last = 0
    for seq, event in enumerate(events, 1):
        require(
            event.payer == payer and event.owner_seq == seq, "owner sequence conflict"
        )
        require(event.at_us >= last, "nonmonotonic owner evidence")
        last = event.at_us
        sid = event.store_id
        require(event.store_seq == store_versions[sid] + 1, "store sequence conflict")
        store_versions[sid] += 1
        require(event.from_bytes == totals[sid], "store byte chain conflict")
        action = event.action_name
        require(
            action in ("publish", "detach", "suspend", "resume"),
            "unknown inventory action",
        )
        candidates = []
        for kind in ("native", "raw"):
            pub = _event_key(event, kind)
            op = (
                _event_key(event, kind, action)
                if action in ("publish", "detach")
                else _hash(["lifecycle-v1", pub, seq])
            )
            if event.op_key == op:
                candidates.append((kind, pub))
        require(len(candidates) == 1, "inventory operation identity conflict")
        kind, key = candidates[0]
        identity = _event_identity(event)
        delta = int(event.to_bytes - event.from_bytes)
        if action == "publish":
            require(
                key not in published and delta > 0, "duplicate or invalid publication"
            )
            published.add(key)
            live[key] = Unit(kind, identity, delta)
        else:
            unit = live.get(key)
            require(
                unit is not None and unit.identity == identity,
                "missing or conflicting publication",
            )
            if action == "detach":
                require(
                    delta == (-unit.size if unit.paused_at is None else 0),
                    "detach byte conflict",
                )
                del live[key]
            elif action == "suspend":
                require(
                    unit.paused_at is None and delta == -unit.size,
                    "suspend byte conflict",
                )
                unit.paused_at = event.at_us
            else:
                require(
                    unit.paused_at is not None and delta == unit.size,
                    "resume byte conflict",
                )
                unit.paused_at = None
        require(0 <= event.to_bytes < 2**63, "invalid store byte total")
        totals[sid] = int(event.to_bytes)
    return live, dict(totals), last


def _scoped_rows(db, name, payer, store_ids, *, ordered_by=None):
    table = _table(name)
    statement = select(table).where(
        or_(table.c.payer == payer, table.c.store_id.in_(store_ids))
    )
    if ordered_by is not None:
        statement = statement.order_by(table.c[ordered_by])
    return db.execute(statement.with_for_update()).mappings().all()


def verify_owner(db, payer):
    """Compare immutable evidence to current SQL inventory under the owner fence.

    This deliberately fails closed on gaps, cross-owner store-ID reuse,
    missing locators, and unexpected state. Do not certify a settlement cutoff
    using this function alone: the expiry boundary must also be drained.
    """
    require(schema_available(db), "inventory schema unavailable")
    stores = {
        s.id: s
        for s in db.execute(
            select(VectorStore)
            .where(VectorStore.user_id == payer)
            .order_by(VectorStore.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalars()
    }
    store_ids = list(stores)
    events = _scoped_rows(
        db, "pd_native_events", payer, store_ids, ordered_by="owner_seq"
    )
    native = _scoped_rows(db, "pd_native_bytes", payer, store_ids, ordered_by="assoc")
    raw = _scoped_rows(db, "pd_raw_bytes", payer, store_ids, ordered_by="point_id")
    pauses = _scoped_rows(db, "pd_inventory_pauses", payer, store_ids)
    live, totals, last = _replay(events, payer)
    seen = set()
    expected_pauses = set()
    for kind, rows in (("native", native), ("raw", raw)):
        for row in rows:
            store = stores.get(row.store_id)
            require(
                row.payer == payer and store is not None,
                "inventory ownership or store locator conflict",
            )
            if kind == "native":
                assoc, source, generation, digest = (
                    row.assoc,
                    row.source_id,
                    row.generation,
                    row.digest,
                )
                key = _native_key(payer, store.id, assoc, source, generation)
                link = db.execute(
                    select(VectorStoreFile)
                    .where(VectorStoreFile.id == assoc)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                ).scalar_one_or_none()
                require(
                    link is not None
                    and link.vector_store_id == store.id
                    and link.source_file_id == source
                    and link.ingestion_generation == generation
                    and link.status == Status.completed
                    and (link.indexed_chunk_count or 0) > 0,
                    "managed inventory locator conflict",
                )
                source_row = db.execute(
                    select(File.user_id, File.deleted_at)
                    .where(File.id == source)
                    .with_for_update()
                ).one_or_none()
                require(
                    source_row is not None and source_row.user_id == payer,
                    "managed source ownership or locator conflict",
                )
            else:
                assoc, generation = row.point_id, row.batch_id
                require(
                    row.collection_name == store.collection_name,
                    "raw collection identity conflict",
                )
                source = _hash(["raw", row.collection_name])
                digest = _hash(
                    [
                        payer,
                        store.id,
                        row.collection_name,
                        assoc,
                        generation,
                        row.file_path,
                        row.nbytes,
                        row.digest,
                    ]
                )
                key = _raw_key(assoc)
            unit = live.get(key)
            require(
                unit is not None
                and unit.kind == kind
                and unit.identity
                == (payer, store.id, assoc, source, generation, digest)
                and unit.size == row.nbytes
                and key not in seen,
                "inventory receipt conflict",
            )
            seen.add(key)
            if unit.paused_at is not None:
                expected_pauses.add(
                    (kind, assoc, payer, store.id, generation, unit.paused_at)
                )
            if store.deleted_at is not None or store.status != StoreStatus.active:
                require(unit.paused_at is not None, "unpaused hidden store inventory")
            if kind == "native" and source_row.deleted_at is not None:
                require(unit.paused_at is not None, "unpaused hidden source inventory")
    require(seen == set(live), "published inventory missing")
    actual = {
        (r.unit_kind, r.unit_id, r.payer, r.store_id, r.generation, r.at_us)
        for r in pauses
    }
    require(actual == expected_pauses, "inventory pause evidence conflict")
    return Snapshot(stores, native, raw, live, totals, last, len(events))


def detach_for_erasure(db, payer, stamp):
    """Close all retained published identities at the durable quarantine boundary."""
    from .inventory import flush_due_expiries, record, record_raw

    snapshot = verify_owner(db, payer)
    require(stamp >= snapshot.last_us, "erasure cutoff precedes existing evidence")
    # Drain only deadlines at or before the fixed cutoff, never the retry clock.
    flush_due_expiries(db, payer, stamp)
    for row in snapshot.native:
        require(
            record(
                db,
                SimpleNamespace(
                    user_id=payer,
                    store_id=row.store_id,
                    association_id=row.assoc,
                    source_file_id=row.source_id,
                    generation=row.generation,
                ),
                "detach",
                stamp=stamp,
            ),
            "native erasure detach replay conflict",
        )
    for row in snapshot.raw:
        require(
            record_raw(db, kind="detach", stamp=stamp, **row),
            "raw erasure detach replay conflict",
        )
    verified = verify_owner(db, payer)
    require(
        not verified.live and not any(verified.totals.values()),
        "incomplete erasure accounting",
    )


def require_managed_reclaim_safe(db, store, row, *, missing_source=False):
    """Guard the existing worker's lightweight generation cleanup.

    An associated live receipt must match the current generation, and every
    published generation without a terminal detach must still have inventory.
    A missing source cannot establish a billable removal time by itself.
    """
    from .inventory import inventory_available

    if not inventory_available(db):
        return
    events = _table("pd_native_events")
    stream = (
        db.execute(
            select(events)
            .where(
                events.c.assoc == row.id,
                events.c.payer == store.user_id,
                events.c.store_id == store.id,
                events.c.action_name.in_(("publish", "detach")),
            )
            .order_by(events.c.owner_seq)
            .with_for_update()
        )
        .mappings()
        .all()
    )
    live = {}
    for event in stream:
        if event.op_key != _event_key(event, "native", event.action_name):
            require(
                event.op_key == _event_key(event, "raw", event.action_name),
                "managed operation identity conflict",
            )
            continue  # Raw point ID in its distinct operation namespace.
        key = _event_key(event, "native")
        if event.action_name == "publish":
            require(key not in live, "duplicate managed publication evidence")
            live[key] = event
        else:
            require(
                key in live and _event_identity(live[key]) == _event_identity(event),
                "managed detach evidence conflict",
            )
            del live[key]
    native = _table("pd_native_bytes")
    receipt = (
        db.execute(select(native).where(native.c.assoc == row.id).with_for_update())
        .mappings()
        .one_or_none()
    )
    if receipt is None:
        require(not live, "published managed inventory missing")
        return
    require(not missing_source, "missing metered source requires reconciliation")
    require(
        row.status == Status.completed
        and (receipt.payer, receipt.store_id, receipt.source_id, receipt.generation)
        == (store.user_id, store.id, row.source_file_id, row.ingestion_generation),
        "managed reconciliation inventory conflict",
    )
    key = _native_key(
        receipt.payer,
        receipt.store_id,
        receipt.assoc,
        receipt.source_id,
        receipt.generation,
    )
    require(
        set(live) == {key}
        and live[key].digest == receipt.digest
        and live[key].to_bytes - live[key].from_bytes == receipt.nbytes,
        "managed publication evidence conflict",
    )
