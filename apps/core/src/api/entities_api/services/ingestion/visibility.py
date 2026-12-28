"""SQL-authoritative publication boundary for native vector ingestion.

Callers must authorize the store owner before calling query_visible_store.
All destructive paths must share the tenant lock before worker activation.
"""

from datetime import datetime, timezone
from functools import partial

from sqlalchemy import column, inspect, or_, select, table

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import File, VectorStore, VectorStoreFile
from src.api.entities_api.services.erasure_state import require_mutable_user
from src.api.entities_api.services.ingestion.lifecycle import (
    IngestionConflict,
    Status,
    StoreStatus,
)
from src.api.entities_api.services.ingestion.payload_contract import (
    MANAGED_MARKER,
    RAW_MARKER,
)
from src.api.entities_api.services.ingestion.storage_entitlement import require_read

_RAW_BYTES = table(
    "pd_raw_bytes",
    column("point_id"),
    column("payer"),
    column("store_id"),
    column("collection_name"),
)


_PAUSES = table(
    "pd_inventory_pauses",
    column("unit_kind"),
    column("unit_id"),
    column("payer"),
    column("store_id"),
    column("generation"),
)


def _match(key, value):
    return {"key": key, "match": {"value": value}}


def published_generations(db, store_id, owner_id, now):
    """Current locking read; do not rely on a stale ORM identity-map snapshot."""
    statement = (
        select(
            VectorStoreFile.id,
            VectorStoreFile.ingestion_generation,
            VectorStoreFile.source_file_id,
        )
        .join(File, File.id == VectorStoreFile.source_file_id)
        .where(
            VectorStoreFile.vector_store_id == store_id,
            VectorStoreFile.status == Status.completed,
            VectorStoreFile.ingestion_generation.is_not(None),
            VectorStoreFile.indexed_chunk_count > 0,
            # Implied by the join; said here so that the index on (store, source file) is
            # read and the records of raw uploads, which have none, are not.
            VectorStoreFile.source_file_id.is_not(None),
            File.user_id == owner_id,
            File.deleted_at.is_(None),
            or_(File.expires_at.is_(None), File.expires_at > now),
        )
        # In that index's order: ordered by id, MySQL reads and locks every store's records.
        .order_by(VectorStoreFile.source_file_id)
        .with_for_update()
    )
    generations = list(db.execute(statement).tuples())
    if inspect(db.connection()).has_table("pd_inventory_pauses"):
        paused = set(
            db.execute(
                select(_PAUSES.c.unit_id, _PAUSES.c.generation)
                .where(
                    _PAUSES.c.unit_kind == "native",
                    _PAUSES.c.payer == owner_id,
                    _PAUSES.c.store_id == store_id,
                )
                .with_for_update()
            ).tuples()
        )
        generations = [row for row in generations if (row[0], row[1]) not in paused]
    return generations


def visibility_filter(
    generations, caller_filters=None, *, raw=False, hidden=(), include_legacy=True
):
    """Preserve unmarked vectors; expose only exact published native identities.

    With ``raw``, raw points are let in by their marker and the caller checks each one that
    comes back against its SQL row; ``hidden`` names those that failed, to leave them out.

    Nest caller conditions under AND so a caller's should/must_not cannot
    replace the publication boundary. Never fall back to an unfiltered query.
    """
    alternatives = []
    if include_legacy:
        alternatives.append(
            {
                "must": [
                    {"is_empty": {"key": MANAGED_MARKER}},
                    {"is_empty": {"key": RAW_MARKER}},
                ]
            }
        )

    if raw:
        alternatives.append({"must": [_match(RAW_MARKER, True)]})
    for association_id, generation, source_id in generations:
        alternatives.append(
            {
                "must": [
                    _match(MANAGED_MARKER, True),
                    _match("file_id", association_id),
                    _match("ingestion_generation", generation),
                    _match("source_file_id", source_id),
                ]
            }
        )
    required = [{"should": alternatives}] if alternatives else [{"has_id": []}]
    if caller_filters:
        required.append(caller_filters)
    if hidden:
        return {"must": required, "must_not": [{"has_id": list(hidden)}]}
    return {"must": required}


def _has_raw_rows(db, owner_id, store):
    if not inspect(db.connection()).has_table("pd_raw_bytes"):
        return False
    return (
        db.execute(
            select(_RAW_BYTES.c.point_id)
            .where(
                _RAW_BYTES.c.payer == owner_id,
                _RAW_BYTES.c.store_id == store.id,
                _RAW_BYTES.c.collection_name == store.collection_name,
            )
            .limit(1)
        ).first()
        is not None
    )


def _shown_raw(db, owner_id, store, point_ids):
    """Which of these raw points a search may show: recorded for this owner, store and
    collection, and not paused. A plain read is current here: every writer of these rows holds
    the owner's lock, which this transaction took before its first such read."""
    if not point_ids:
        return set()
    shown = set(
        db.execute(
            select(_RAW_BYTES.c.point_id).where(
                _RAW_BYTES.c.point_id.in_(point_ids),
                _RAW_BYTES.c.payer == owner_id,
                _RAW_BYTES.c.store_id == store.id,
                _RAW_BYTES.c.collection_name == store.collection_name,
            )
        ).scalars()
    )
    if shown and inspect(db.connection()).has_table("pd_inventory_pauses"):
        shown -= set(
            db.execute(
                select(_PAUSES.c.unit_id).where(
                    _PAUSES.c.unit_kind == "raw",
                    _PAUSES.c.unit_id.in_(sorted(shown)),
                    _PAUSES.c.payer == owner_id,
                    _PAUSES.c.store_id == store.id,
                )
            ).scalars()
        )
    return shown


def _search_with_raw(
    db,
    manager,
    owner_id,
    store,
    query_vector,
    filtering,
    *,
    top_k=5,
    offset=0,
    **query_options,
):
    """A search of a store with raw points. Qdrant is not given their ids, of which there may
    be any number: it lets every raw point in, each hit is checked against its row, and where
    hidden ones (left by a failed upload, or paused) took places, the search asks again without
    them. The rows read follow the number of hits asked for, not the number of points stored.
    """
    wanted = offset + top_k
    limit, hidden = wanted, []
    while True:
        hits = manager.query_store(
            store_name=store.collection_name,
            query_vector=query_vector,
            filters=filtering(raw=True, hidden=hidden),
            top_k=limit,
            offset=0,
            mark_raw=True,
            **query_options,
        )
        raw = [str(hit["id"]) for hit in hits if hit["raw"]]
        shown = _shown_raw(db, owner_id, store, raw)
        visible = [hit for hit in hits if not hit.pop("raw") or str(hit["id"]) in shown]
        if len(visible) >= wanted or len(hits) < limit:
            return visible[offset:wanted]
        hidden += [point for point in raw if point not in shown]
        limit *= 2


def store_identity(store):
    """Immutable physical and embedding identity for a two-phase text search."""
    return (
        store.collection_name,
        store.embedding_model,
        store.vector_size,
        store.distance_metric,
    )


def query_visible_store(
    manager,
    *,
    owner_id,
    store_id,
    query_vector,
    filters=None,
    session_factory=SessionLocal,
    expected_identity=None,
    **query_options,
):
    """Hold the owner/store transaction through the synchronous Qdrant read.

    owner_id is the previously authorized store owner, not untrusted input.
    This does not replace authorization at the HTTP or agent boundary.
    """
    with session_factory.begin() as db:
        require_mutable_user(db, owner_id)
        enrolled = require_read(db, owner_id)
        store = db.execute(
            select(VectorStore)
            .where(VectorStore.id == store_id, VectorStore.user_id == owner_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if (
            store is None
            or store.deleted_at is not None
            or store.status != StoreStatus.active
        ):
            raise IngestionConflict("Vector store unavailable.")
        if expected_identity is not None and store_identity(store) != expected_identity:
            raise IngestionConflict("Vector store identity changed during encoding.")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        generations = published_generations(db, store.id, owner_id, now)
        raw = _has_raw_rows(db, owner_id, store)
        if enrolled is not None and not generations and not raw:
            return []
        filtering = partial(
            visibility_filter,
            generations,
            filters,
            include_legacy=enrolled is None,
        )
        if raw:
            result = _search_with_raw(
                db,
                manager,
                owner_id,
                store,
                query_vector,
                filtering,
                **query_options,
            )
        else:
            result = manager.query_store(
                store_name=store.collection_name,
                query_vector=query_vector,
                filters=filtering(),
                **query_options,
            )
        if enrolled is not None:
            require_read(db, owner_id)
        return result
