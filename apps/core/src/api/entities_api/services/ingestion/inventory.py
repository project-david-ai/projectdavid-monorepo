"""Shadow inventory writer. Caller must hold the native tenant fence.
Never commits or opens a separate transaction. Not activated by this module.
"""

import hashlib
import json

from sqlalchemy import column, inspect, select, table, text


class InventoryConflict(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise InventoryConflict(message)


def inventory_available(db):
    """Maintenance follows physical schema availability, not publication flag."""
    inspector = inspect(db.connection())
    present = inspector.has_table("pd_native_bytes")
    require(
        present == inspector.has_table("pd_native_events"), "partial inventory schema"
    )
    return present


def store_bytes(db, payer, store_id):
    """Current logical byte total across managed and raw inventory."""
    params = {"p": payer, "s": store_id}
    total = sum(
        int(row[0])
        for row in db.execute(
            text(
                "SELECT nbytes FROM pd_native_bytes "
                "WHERE payer=:p AND store_id=:s FOR UPDATE"
            ),
            params,
        )
    )
    if inspect(db.connection()).has_table("pd_raw_bytes"):
        total += sum(
            int(row[0])
            for row in db.execute(
                text(
                    "SELECT nbytes FROM pd_raw_bytes "
                    "WHERE payer=:p AND store_id=:s FOR UPDATE"
                ),
                params,
            )
        )
    return total


def record(db, claim, kind, evidence=None):
    """Same caller transaction and owner lock as native publication or detach."""

    def sql(query, params):
        return db.execute(text(query), params)

    stamp = int(
        db.scalar(
            text(
                "SELECT TIMESTAMPDIFF(MICROSECOND, '1970-01-01 00:00:00', UTC_TIMESTAMP(6))"
            )
        )
    )
    require(kind in ("publish", "detach"), "unknown operation")
    key = dict(
        p=claim.user_id,
        s=claim.store_id,
        a=claim.association_id,
        f=claim.source_file_id,
        g=claim.generation,
        k=kind,
    )
    key["op"] = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    found = sql(
        "SELECT digest, from_bytes, to_bytes FROM pd_native_events WHERE op_key=:op FOR UPDATE",
        key,
    ).fetchone()
    if found:
        if kind == "publish":
            require(
                evidence
                and found[0] == evidence[1]
                and int(found[2] - found[1]) == evidence[0],
                "conflicting receipt",
            )
        return False
    row = sql(
        """SELECT payer,store_id,source_id,generation,nbytes,digest
                 FROM pd_native_bytes WHERE assoc=:a FOR UPDATE""",
        key,
    ).fetchone()
    owner_tail = sql(
        """SELECT owner_seq,at_us FROM pd_native_events
                        WHERE payer=:p ORDER BY owner_seq DESC LIMIT 1 FOR UPDATE""",
        key,
    ).fetchone()
    seq, latest = owner_tail if owner_tail else (0, 0)
    store_tail = sql(
        """SELECT store_seq FROM pd_native_events WHERE store_id=:s
                        ORDER BY store_seq DESC LIMIT 1 FOR UPDATE""",
        key,
    ).fetchone()
    version = store_tail[0] if store_tail else 0
    before = store_bytes(db, key["p"], key["s"])
    require(stamp >= latest, "nonmonotonic effective time")
    if kind == "publish":
        require(row is None and evidence and evidence[0] > 0, "invalid publication")
        size, fingerprint = evidence
        after = before + size
        sql(
            """INSERT INTO pd_native_bytes(assoc,payer,store_id,source_id,generation,nbytes,digest)
               VALUES(:a,:p,:s,:f,:g,:amount,:fingerprint)""",
            dict(key, amount=size, fingerprint=fingerprint),
        )
    else:
        require(
            row and tuple(row[:4]) == (key["p"], key["s"], key["f"], key["g"]),
            "wrong generation on detach",
        )
        after, fingerprint = before - row[4], row[5]
        require(
            sql(
                "DELETE FROM pd_native_bytes WHERE assoc=:a AND generation=:g", key
            ).rowcount
            == 1,
            "lost detach",
        )
    sql(
        """INSERT INTO pd_native_events(op_key,payer,store_id,assoc,source_id,generation,
           action_name,digest,owner_seq,store_seq,from_bytes,to_bytes,at_us)
           VALUES(:op,:p,:s,:a,:f,:g,:k,:fingerprint,:owner_seq,:store_seq,:lo,:hi,:stamp)""",
        dict(
            key,
            fingerprint=fingerprint,
            owner_seq=seq + 1,
            store_seq=version + 1,
            lo=before,
            hi=after,
            stamp=stamp,
        ),
    )
    return True


def detach_association_inventory(db, store, row):
    """Detach only recorded inventory; caller holds the canonical tenant fence."""
    from types import SimpleNamespace

    found = db.execute(
        text(
            "SELECT payer,store_id,source_id,generation FROM pd_native_bytes WHERE assoc=:a FOR UPDATE"
        ),
        {"a": row.id},
    ).fetchone()
    if found is None:
        receipts = (
            db.execute(
                text(
                    "SELECT action_name FROM pd_native_events WHERE assoc=:a AND generation=:g FOR UPDATE"
                ),
                {"a": row.id, "g": row.ingestion_generation},
            )
            .scalars()
            .all()
        )
        require(
            "publish" not in receipts or "detach" in receipts,
            "published inventory missing",
        )
        return False  # Legacy attachment or already detached.
    require(
        tuple(found)
        == (store.user_id, store.id, row.source_file_id, row.ingestion_generation),
        "inventory identity mismatch",
    )
    return record(
        db,
        SimpleNamespace(
            user_id=store.user_id,
            store_id=store.id,
            association_id=row.id,
            source_file_id=row.source_file_id,
            generation=row.ingestion_generation,
        ),
        "detach",
    )


def raw_request_identity(store, key, data):
    """Scope the key to the locked owner/store and bind the physical generation."""

    def digest(value):
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    batch_id = digest(["raw-upload-v1", store.user_id, store.id, key])
    request_digest = digest([store.collection_name, data.model_dump(mode="json")])
    return batch_id, request_digest


def raw_receipt(db, batch_id, *, shadow):
    """Current read under the owner lock, even after shadow publication stops."""
    if not inspect(db.connection()).has_table("pd_raw_receipts"):
        require(not shadow, "raw receipt schema unavailable")
        return None
    return db.execute(
        text(
            "SELECT request_digest, file_processed_at FROM pd_raw_receipts "
            "WHERE batch_id=:batch FOR UPDATE"
        ),
        {"batch": batch_id},
    ).one_or_none()


def save_raw_receipt(db, batch_id, request_digest, file_processed_at):
    """The caller commits this with the points, events and optional file."""
    db.execute(
        text(
            "INSERT INTO pd_raw_receipts(batch_id, request_digest, file_processed_at) "
            "VALUES (:batch, :digest, :processed)"
        ),
        {"batch": batch_id, "digest": request_digest, "processed": file_processed_at},
    )


def record_raw(
    db,
    *,
    payer,
    store_id,
    collection_name,
    point_id,
    batch_id,
    file_path,
    nbytes,
    digest,
    kind,
):
    """Record one immutable raw point under the caller's tenant fence.

    Caller must roll back on any exception and verify remote publication before
    publishing. A replay never resurrects a detached point.
    """
    require(kind in ("publish", "detach"), "unknown raw operation")
    require(
        all(
            isinstance(v, str) and 0 < len(v) <= 64
            for v in (payer, store_id, point_id, batch_id)
        ),
        "invalid raw identity",
    )
    require(
        isinstance(collection_name, str) and 0 < len(collection_name) <= 255,
        "invalid collection identity",
    )
    require(file_path is None or isinstance(file_path, str), "invalid raw path")
    require(
        isinstance(nbytes, int) and not isinstance(nbytes, bool) and 0 < nbytes < 2**63,
        "invalid raw size",
    )
    require(
        isinstance(digest, str)
        and len(digest) == 64
        and all(c in "0123456789abcdef" for c in digest),
        "invalid raw digest",
    )
    require(
        inventory_available(db) and inspect(db.connection()).has_table("pd_raw_bytes"),
        "raw inventory schema unavailable",
    )

    def sql(query, params):
        return db.execute(text(query), params)

    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    # Bind all immutable evidence, including the physical collection and path.
    receipt = fingerprint(
        [
            payer,
            store_id,
            collection_name,
            point_id,
            batch_id,
            file_path,
            nbytes,
            digest,
        ]
    )
    key = dict(
        p=payer,
        s=store_id,
        a=point_id,
        f=fingerprint(["raw", collection_name]),
        g=batch_id,
        k=kind,
        amount=nbytes,
        fingerprint=receipt,
        collection=collection_name,
        path=file_path,
        digest=digest,
    )
    # Globally unique point identity: even a replay under another owner must fail.
    key["op"] = fingerprint(["raw-point-v1", point_id, kind])
    publish_key = fingerprint(["raw-point-v1", point_id, "publish"])
    found = sql(
        """SELECT digest,from_bytes,to_bytes FROM pd_native_events
                   WHERE op_key=:op FOR UPDATE""",
        key,
    ).fetchone()
    if found:
        delta = nbytes if kind == "publish" else -nbytes
        require(
            found[0] == receipt and int(found[2] - found[1]) == delta,
            "conflicting raw receipt",
        )
        return False
    row = sql(
        """SELECT payer,store_id,collection_name,batch_id,file_path,nbytes,digest
                 FROM pd_raw_bytes WHERE point_id=:a FOR UPDATE""",
        key,
    ).fetchone()
    if kind == "publish":
        require(row is None, "raw point already exists without receipt")
    else:
        require(
            row is not None
            and tuple(row)
            == (payer, store_id, collection_name, batch_id, file_path, nbytes, digest),
            "raw detach identity mismatch",
        )
        published = sql(
            """SELECT digest,from_bytes,to_bytes FROM pd_native_events
                           WHERE op_key=:op FOR UPDATE""",
            {"op": publish_key},
        ).fetchone()
        require(
            published
            and published[0] == receipt
            and int(published[2] - published[1]) == nbytes,
            "raw publication evidence missing",
        )
    owner_tail = sql(
        """SELECT owner_seq,at_us FROM pd_native_events WHERE payer=:p
                        ORDER BY owner_seq DESC LIMIT 1 FOR UPDATE""",
        key,
    ).fetchone()
    seq, latest = owner_tail if owner_tail else (0, 0)
    store_tail = sql(
        """SELECT store_seq FROM pd_native_events WHERE store_id=:s
                        ORDER BY store_seq DESC LIMIT 1 FOR UPDATE""",
        key,
    ).fetchone()
    version = store_tail[0] if store_tail else 0
    before = store_bytes(db, payer, store_id)
    stamp = int(
        db.scalar(
            text(
                "SELECT TIMESTAMPDIFF(MICROSECOND, '1970-01-01 00:00:00', UTC_TIMESTAMP(6))"
            )
        )
    )
    require(stamp >= latest, "nonmonotonic effective time")
    if kind == "publish":
        after = before + nbytes
        sql(
            """INSERT INTO pd_raw_bytes(point_id,payer,store_id,collection_name,batch_id,file_path,nbytes,digest)
               VALUES(:a,:p,:s,:collection,:g,:path,:amount,:digest)""",
            key,
        )
    else:
        after = before - nbytes
        require(
            sql("DELETE FROM pd_raw_bytes WHERE point_id=:a", key).rowcount == 1,
            "lost raw detach",
        )
    require(0 <= after < 2**63, "invalid store byte total")
    sql(
        """INSERT INTO pd_native_events(op_key,payer,store_id,assoc,source_id,generation,
           action_name,digest,owner_seq,store_seq,from_bytes,to_bytes,at_us)
           VALUES(:op,:p,:s,:a,:f,:g,:k,:fingerprint,:owner_seq,:store_seq,:lo,:hi,:stamp)""",
        dict(
            key,
            owner_seq=seq + 1,
            store_seq=version + 1,
            lo=before,
            hi=after,
            stamp=stamp,
        ),
    )
    return True


def detach_raw_inventory(db, store, *, file_path=None):
    """Detach exact raw identities under the caller's tenant/store fence.

    A None path is reserved for permanent whole-store deletion. Maintenance
    must work even when shadow publication is disabled. Compare path strings
    exactly in Python because MySQL text collations can be case insensitive.
    Return immutable point IDs for cleanup only after confirmed commit.
    """
    present = inventory_available(db)
    raw_present = inspect(db.connection()).has_table("pd_raw_bytes")
    require(present == raw_present, "partial raw inventory schema")
    if not raw_present:
        return []
    raw = table(
        "pd_raw_bytes",
        *[
            column(name)
            for name in (
                "point_id",
                "payer",
                "store_id",
                "collection_name",
                "batch_id",
                "file_path",
                "nbytes",
                "digest",
            )
        ],
    )
    stmt = select(raw).where(raw.c.store_id == store.id)
    if file_path is not None:
        stmt = stmt.where(raw.c.file_path == file_path)
    rows = db.execute(stmt.order_by(raw.c.point_id).with_for_update()).mappings().all()
    detached = []
    for row in rows:
        require(
            (row.payer, row.store_id, row.collection_name)
            == (store.user_id, store.id, store.collection_name),
            "raw store identity mismatch",
        )
        if file_path is not None and row.file_path != file_path:
            continue
        require(
            record_raw(db, kind="detach", **row), "raw detach receipt already exists"
        )
        detached.append(row.point_id)
    return detached
