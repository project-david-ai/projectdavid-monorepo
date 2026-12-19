"""Operator-controlled, exact-ID cleanup of unreachable marked points.

Discovery and physical checks are advisory until repeated under the owner
fence. Never remove a retained point (including suspended inventory), a
legacy point, or an identity whose ledger or locator is inconsistent.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import func, or_, select

from src.api.entities_api.models.models import File, User, VectorStore, VectorStoreFile
from src.api.entities_api.services.erasure_state import require_mutable_user

from .inventory import require
from .inventory_reconciliation import _raw_key, _table, schema_available, verify_owner
from .lifecycle import Status, StoreStatus
from .payload_contract import MANAGED_MARKER, RAW_MARKER
from .store_deletion import purge_started
from .vector_writer import point_id

_FIELDS = [
    RAW_MARKER,
    MANAGED_MARKER,
    "file_id",
    "source_file_id",
    "ingestion_generation",
    "chunk_index",
    "file_path",
]


@dataclass(frozen=True)
class Page:
    scanned: int
    candidates: int
    removed: int
    next_offset: str | int | None


def _raw_payload(payload):
    return payload.get(RAW_MARKER) is True and MANAGED_MARKER not in payload


def _native_payload(payload):
    return payload.get(MANAGED_MARKER) is True and RAW_MARKER not in payload


def _verify_retained(client, store, snapshot, db):
    """Check every metered locator against point presence or generation count.

    Does not fetch document text or embedding vectors. This is not a full
    cryptographic verification of remote content.
    """
    from qdrant_client import models

    raw = [r for r in snapshot.raw if r.store_id == store.id]
    for start in range(0, len(raw), 256):
        batch = raw[start : start + 256]
        observed = client.retrieve(
            collection_name=store.collection_name,
            ids=[r.point_id for r in batch],
            with_payload=_FIELDS,
            with_vectors=False,
        )
        found = {str(p.id): p.payload or {} for p in observed}
        require(
            set(found) == {r.point_id for r in batch}, "published raw point missing"
        )
        for row in batch:
            payload = found[row.point_id]
            require(
                _raw_payload(payload) and payload.get("file_path") == row.file_path,
                "published raw point identity conflict",
            )
    for row in snapshot.native:
        if row.store_id != store.id:
            continue
        expected = db.execute(
            select(VectorStoreFile.indexed_chunk_count)
            .where(VectorStoreFile.id == row.assoc)
            .with_for_update()
        ).scalar_one()
        predicate = models.Filter(
            must=[
                models.FieldCondition(key=key, match=models.MatchValue(value=value))
                for key, value in (
                    (MANAGED_MARKER, True),
                    ("file_id", row.assoc),
                    ("source_file_id", row.source_id),
                    ("ingestion_generation", row.generation),
                )
            ]
        )
        require(
            client.count(
                collection_name=store.collection_name,
                count_filter=predicate,
                exact=True,
            ).count
            == expected,
            "published managed generation count conflict",
        )


def _raw_orphan(db, store, point):
    identifier = str(point.id)
    try:
        parsed = UUID(identifier)
    except (ValueError, AttributeError):
        require(False, "invalid marked raw identity")
    require(
        parsed.version == 4 and str(parsed) == identifier, "invalid marked raw identity"
    )
    raw = _table("pd_raw_bytes")
    row = (
        db.execute(select(raw).where(raw.c.point_id == identifier).with_for_update())
        .mappings()
        .one_or_none()
    )
    if row is not None:
        require(
            (row.payer, row.store_id, row.collection_name)
            == (store.user_id, store.id, store.collection_name),
            "raw point ownership conflict",
        )
        return False
    # A compensated or failed upload may have no event whatsoever. If an
    # event exists, the owner audit must have verified its terminal detach.
    events = _table("pd_native_events")
    published = db.execute(
        select(events.c.payer, events.c.store_id, events.c.source_id)
        .where(events.c.op_key == _raw_key(identifier))
        .with_for_update()
    ).one_or_none()
    if published is not None:
        from .inventory_reconciliation import _hash

        require(
            tuple(published)
            == (store.user_id, store.id, _hash(["raw", store.collection_name])),
            "raw point historical ownership conflict",
        )
    return True


def _native_orphan(db, store, point, payload):
    association = payload.get("file_id")
    source = payload.get("source_file_id")
    generation = payload.get("ingestion_generation")
    index = payload.get("chunk_index")
    require(
        all(
            isinstance(v, str) and 0 < len(v) <= 64
            for v in (association, source, generation)
        )
        and isinstance(index, int)
        and not isinstance(index, bool)
        and index >= 0,
        "invalid marked managed identity",
    )
    require(
        str(point.id)
        == point_id(
            SimpleNamespace(association_id=association, generation=generation), index
        ),
        "invalid managed point identity",
    )
    source_owner = db.execute(
        select(File.user_id).where(File.id == source).with_for_update()
    ).scalar_one_or_none()
    require(
        source_owner is None or source_owner == store.user_id,
        "managed source ownership conflict",
    )
    native = _table("pd_native_bytes")
    retained = db.execute(
        select(native.c.payer, native.c.store_id)
        .where(native.c.assoc == association)
        .with_for_update()
    ).one_or_none()
    require(
        retained is None or tuple(retained) == (store.user_id, store.id),
        "managed inventory ownership conflict",
    )
    row = db.execute(
        select(VectorStoreFile)
        .where(VectorStoreFile.id == association)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is not None:
        require(
            row.vector_store_id == store.id and row.source_file_id == source,
            "managed association ownership conflict",
        )
        if (
            row.status in (Status.processing, Status.completed)
            and row.ingestion_generation == generation
        ):
            return False
    # The independent SQL audit has already ruled out any missing live
    # locator. A stale generation can never become current again.
    return True


def verify_opening_inventory(client, db, snapshot):
    """Never silently omit an unmarked legacy point from a new billing baseline."""
    for store in snapshot.stores.values():
        require(not purge_started(store), "store purge in progress")
        _verify_retained(client, store, snapshot, db)
        offset = None
        while True:
            points, cursor = client.scroll(
                collection_name=store.collection_name,
                limit=256,
                offset=offset,
                with_payload=_FIELDS,
                with_vectors=False,
            )
            for point in points:
                payload = point.payload or {}
                require(
                    _raw_payload(payload) or _native_payload(payload),
                    "unclassified vector requires reconciliation before enrollment",
                )
            if cursor is None:
                break
            require(cursor != offset, "opening inventory cursor did not advance")
            offset = cursor


def reconcile_page(
    client, sessions, payer, store_id, *, offset=None, limit=128, apply=False
):
    """One bounded physical scan/delete page, holding the same tenant fence."""
    from qdrant_client import models

    require(1 <= limit <= 256, "invalid reconciliation page size")
    with sessions.begin() as db:
        require_mutable_user(db, payer)
        snapshot = verify_owner(db, payer)
        store = snapshot.stores.get(store_id)
        require(
            store is not None
            and store.status in (StoreStatus.active, StoreStatus.deleted)
            and not purge_started(store),
            "store unavailable for reconciliation",
        )
        require(
            client.collection_exists(store.collection_name), "collection unavailable"
        )
        _verify_retained(client, store, snapshot, db)
        points, cursor = client.scroll(
            collection_name=store.collection_name,
            limit=limit,
            offset=offset,
            with_payload=_FIELDS,
            with_vectors=False,
        )
        require(
            cursor is None or cursor != offset, "reconciliation cursor did not advance"
        )
        orphan_ids = []
        # Validate the whole page before attempting any physical deletion.
        for point in points:
            payload = point.payload or {}
            if RAW_MARKER not in payload and MANAGED_MARKER not in payload:
                continue
            if _raw_payload(payload):
                if _raw_orphan(db, store, point):
                    orphan_ids.append(point.id)
            elif _native_payload(payload):
                if _native_orphan(db, store, point, payload):
                    orphan_ids.append(point.id)
            else:
                require(False, "ambiguous marked point")
        removed = 0
        if apply and orphan_ids:
            result = client.delete(
                collection_name=store.collection_name,
                points_selector=models.PointIdsList(points=orphan_ids),
                wait=True,
            )
            require(
                result.status == models.UpdateStatus.COMPLETED,
                "orphan cleanup unconfirmed",
            )
            remaining = client.retrieve(
                collection_name=store.collection_name,
                ids=orphan_ids,
                with_payload=False,
                with_vectors=False,
            )
            require(not remaining, "orphan cleanup absence unconfirmed")
            removed = len(orphan_ids)
        return Page(len(points), len(orphan_ids), removed, cursor)


def unowned_counts(db):
    """Advisory read-only counts of inventory with missing or foreign locators.

    No user row lock can be acquired for an absent owner. Never auto-repair
    these findings or infer their effective deletion time.
    """
    require(schema_available(db), "inventory schema unavailable")
    counts = {}
    for name in ("pd_native_bytes", "pd_raw_bytes", "pd_inventory_pauses"):
        inventory = _table(name)
        counts[name] = db.scalar(
            select(func.count())
            .select_from(
                inventory.outerjoin(
                    User.__table__, inventory.c.payer == User.id
                ).outerjoin(
                    VectorStore.__table__, inventory.c.store_id == VectorStore.id
                )
            )
            .where(
                or_(
                    User.id.is_(None),
                    VectorStore.id.is_(None),
                    VectorStore.user_id != inventory.c.payer,
                )
            )
        )
    return counts
