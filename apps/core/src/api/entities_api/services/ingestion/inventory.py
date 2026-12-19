"""Shadow inventory writer. Caller must hold the native tenant fence.
Never commits or opens a separate transaction. Not activated by this module.
"""

import hashlib
import json

from sqlalchemy import column, inspect, select, table, text

from .storage_entitlement import authorize_batch, authorize_event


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


def lifecycle_available(db):
    """The new lifecycle revision is independent of the publication switch."""
    return inspect(db.connection()).has_table("pd_inventory_pauses")


def clock_us(db):
    return int(
        db.scalar(
            text(
                "SELECT TIMESTAMPDIFF(MICROSECOND, '1970-01-01 00:00:00', UTC_TIMESTAMP(6))"
            )
        )
    )


def _pauses(db, payer, store_id=None):
    if not lifecycle_available(db):
        return set()
    pauses = table(
        "pd_inventory_pauses",
        column("payer"),
        column("store_id"),
        column("unit_kind"),
        column("unit_id"),
    )
    stmt = select(pauses.c.unit_kind, pauses.c.unit_id).where(pauses.c.payer == payer)
    if store_id is not None:
        stmt = stmt.where(pauses.c.store_id == store_id)
    return set(db.execute(stmt.with_for_update()).tuples())


def store_bytes(db, payer, store_id):
    """Current logical byte total; suspended units retain publication identity."""
    params = {"p": payer, "s": store_id}
    paused = _pauses(db, payer, store_id)
    total = sum(
        int(row[1])
        for row in db.execute(
            text(
                "SELECT assoc,nbytes FROM pd_native_bytes "
                "WHERE payer=:p AND store_id=:s FOR UPDATE"
            ),
            params,
        )
        if ("native", row[0]) not in paused
    )
    if inspect(db.connection()).has_table("pd_raw_bytes"):
        total += sum(
            int(row[1])
            for row in db.execute(
                text(
                    "SELECT point_id,nbytes FROM pd_raw_bytes "
                    "WHERE payer=:p AND store_id=:s FOR UPDATE"
                ),
                params,
            )
            if ("raw", row[0]) not in paused
        )
    return total


def _forget_pause(db, kind, key):
    """A permanent detach retires the pause, never the immutable events."""
    if (kind, key["a"]) not in _pauses(db, key["p"], key["s"]):
        return False
    require(
        db.execute(
            text(
                "DELETE FROM pd_inventory_pauses WHERE unit_kind=:kind AND unit_id=:a "
                "AND payer=:p AND store_id=:s AND generation=:g"
            ),
            dict(key, kind=kind),
        ).rowcount
        == 1,
        "lost inventory pause",
    )
    return True


def record(db, claim, kind, evidence=None, *, stamp=None):
    """Same caller transaction and owner lock as native publication or detach."""

    def sql(query, params):
        return db.execute(text(query), params)

    stamp = clock_us(db) if stamp is None else stamp
    flush_due_expiries(db, claim.user_id, stamp)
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
        if lifecycle_available(db):
            from datetime import datetime, timedelta

            from src.api.entities_api.models.models import File

            cutoff = datetime(1970, 1, 1) + timedelta(microseconds=stamp)
            eligible = db.execute(
                select(File.id)
                .where(
                    File.id == claim.source_file_id,
                    File.user_id == claim.user_id,
                    File.deleted_at.is_(None),
                    (File.expires_at.is_(None) | (File.expires_at > cutoff)),
                )
                .with_for_update()
            ).first()
            require(eligible, "source no longer eligible at publication")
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
        pub = dict(
            p=key["p"], s=key["s"], a=key["a"], f=key["f"], g=key["g"], k="publish"
        )
        published = sql(
            "SELECT digest,from_bytes,to_bytes FROM pd_native_events WHERE op_key=:op FOR UPDATE",
            {
                "op": hashlib.sha256(
                    json.dumps(pub, sort_keys=True).encode()
                ).hexdigest()
            },
        ).fetchone()
        require(
            published
            and published[0] == row[5]
            and published[2] - published[1] == row[4],
            "native publication evidence missing",
        )
        paused = _forget_pause(db, "native", key)
        after, fingerprint = before - (0 if paused else row[4]), row[5]
        require(
            sql(
                "DELETE FROM pd_native_bytes WHERE assoc=:a AND generation=:g", key
            ).rowcount
            == 1,
            "lost detach",
        )
    if kind == "publish":
        authorize_event(
            db,
            dict(
                op_key=key["op"],
                payer=key["p"],
                store_id=key["s"],
                assoc=key["a"],
                source_id=key["f"],
                generation=key["g"],
                digest=fingerprint,
                action_name=kind,
                owner_seq=seq + 1,
                store_seq=version + 1,
                from_bytes=before,
                to_bytes=after,
                at_us=stamp,
            ),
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


def record_raw(db, **point):
    return _record_raw(db, authorize_event, **point)


def record_raw_batch(db, points):
    """Stage one ordered SQL batch under the owner lock, before any upsert."""
    stamp = clock_us(db)
    events = []

    def collect(session, event):
        events.append(event)

    for point in points:
        require(_record_raw(db, collect, stamp=stamp, **point), "duplicate raw point")
    require(len(events) == len(points), "missing raw growth")
    authorize_batch(db, events)


def _record_raw(
    db,
    authorize,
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
    stamp=None,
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

    stamp = clock_us(db) if stamp is None else stamp
    flush_due_expiries(db, payer, stamp)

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
        deltas = (nbytes,) if kind == "publish" else (-nbytes, 0)
        require(
            found[0] == receipt and int(found[2] - found[1]) in deltas,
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

    require(stamp >= latest, "nonmonotonic effective time")
    if kind == "publish":
        after = before + nbytes
        sql(
            """INSERT INTO pd_raw_bytes(point_id,payer,store_id,collection_name,batch_id,file_path,nbytes,digest)
               VALUES(:a,:p,:s,:collection,:g,:path,:amount,:digest)""",
            key,
        )
    else:
        paused = _forget_pause(db, "raw", key)
        after = before - (0 if paused else nbytes)
        require(
            sql("DELETE FROM pd_raw_bytes WHERE point_id=:a", key).rowcount == 1,
            "lost raw detach",
        )
    require(0 <= after < 2**63, "invalid store byte total")
    if kind == "publish":
        authorize(
            db,
            dict(
                op_key=key["op"],
                payer=key["p"],
                store_id=key["s"],
                assoc=key["a"],
                source_id=key["f"],
                generation=key["g"],
                digest=receipt,
                action_name=kind,
                owner_seq=seq + 1,
                store_seq=version + 1,
                from_bytes=before,
                to_bytes=after,
                at_us=stamp,
            ),
        )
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


def _unit_rows(db, payer, *, store_id=None, source_id=None, raw=False):
    """Read immutable inventory rows, not stale ORM objects."""
    names = (
        (
            "point_id",
            "payer",
            "store_id",
            "collection_name",
            "batch_id",
            "file_path",
            "nbytes",
            "digest",
        )
        if raw
        else (
            "assoc",
            "payer",
            "store_id",
            "source_id",
            "generation",
            "nbytes",
            "digest",
        )
    )
    inventory = table(
        "pd_raw_bytes" if raw else "pd_native_bytes", *(column(name) for name in names)
    )
    stmt = select(inventory).where(inventory.c.payer == payer)
    if store_id is not None:
        stmt = stmt.where(inventory.c.store_id == store_id)
    if source_id is not None:
        require(not raw, "raw paths are not canonical source IDs")
        stmt = stmt.where(inventory.c.source_id == source_id)
    return (
        db.execute(stmt.order_by(inventory.c[names[0]]).with_for_update())
        .mappings()
        .all()
    )


def _transition(db, row, *, raw, paused, stamp):
    """Append a logical transition without changing the publication receipt.

    Caller holds the canonical tenant fence. No physical operation or commit.
    """

    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    p, s = row.payer, row.store_id
    kind = "raw" if raw else "native"
    a = row.point_id if raw else row.assoc
    g = row.batch_id if raw else row.generation
    f = fingerprint(["raw", row.collection_name]) if raw else row.source_id
    receipt = (
        fingerprint(
            [p, s, row.collection_name, a, g, row.file_path, row.nbytes, row.digest]
        )
        if raw
        else row.digest
    )
    publish = (
        fingerprint(["raw-point-v1", a, "publish"])
        if raw
        else fingerprint(dict(p=p, s=s, a=a, f=f, g=g, k="publish"))
    )
    key = dict(p=p, s=s, a=a, f=f, g=g, kind=kind)
    state = db.execute(
        text(
            "SELECT payer,store_id,generation FROM pd_inventory_pauses "
            "WHERE unit_kind=:kind AND unit_id=:a FOR UPDATE"
        ),
        key,
    ).one_or_none()
    if state is not None:
        require(tuple(state) == (p, s, g), "inventory pause identity mismatch")
    if bool(state) == paused:
        return False
    found = db.execute(
        text(
            "SELECT digest,from_bytes,to_bytes FROM pd_native_events "
            "WHERE op_key=:op FOR UPDATE"
        ),
        {"op": publish},
    ).one_or_none()
    require(
        found and found[0] == receipt and found[2] - found[1] == row.nbytes,
        "lifecycle publication evidence missing",
    )
    tail = db.execute(
        text(
            "SELECT owner_seq,at_us FROM pd_native_events WHERE payer=:p "
            "ORDER BY owner_seq DESC LIMIT 1 FOR UPDATE"
        ),
        key,
    ).one_or_none()
    version = db.execute(
        text(
            "SELECT store_seq FROM pd_native_events WHERE store_id=:s "
            "ORDER BY store_seq DESC LIMIT 1 FOR UPDATE"
        ),
        key,
    ).scalar_one_or_none()
    require(
        tail and version and stamp >= tail.at_us,
        "late or nonmonotonic lifecycle evidence",
    )
    before = store_bytes(db, p, s)
    after = before + (-row.nbytes if paused else row.nbytes)
    require(0 <= after < 2**63, "invalid lifecycle byte total")
    if paused:
        db.execute(
            text(
                "INSERT INTO pd_inventory_pauses(unit_kind,unit_id,payer,store_id,generation,at_us) "
                "VALUES(:kind,:a,:p,:s,:g,:stamp)"
            ),
            dict(key, stamp=stamp),
        )
    else:
        require(_forget_pause(db, kind, key), "inventory pause missing")
    op_key = fingerprint(["lifecycle-v1", publish, tail.owner_seq + 1])
    if not paused:
        authorize_event(
            db,
            dict(
                op_key=op_key,
                payer=p,
                store_id=s,
                assoc=a,
                source_id=f,
                generation=g,
                digest=receipt,
                action_name="resume",
                owner_seq=tail.owner_seq + 1,
                store_seq=version + 1,
                from_bytes=before,
                to_bytes=after,
                at_us=stamp,
            ),
        )
    db.execute(
        text(
            "INSERT INTO pd_native_events(op_key,payer,store_id,assoc,source_id,generation,"
            "action_name,digest,owner_seq,store_seq,from_bytes,to_bytes,at_us) "
            "VALUES(:op,:p,:s,:a,:f,:g,:action,:digest,:seq,:version,:before,:after,:stamp)"
        ),
        dict(
            key,
            op=op_key,
            action="suspend" if paused else "resume",
            digest=receipt,
            seq=tail.owner_seq + 1,
            version=version + 1,
            before=before,
            after=after,
            stamp=stamp,
        ),
    )
    return True


def flush_due_expiries(db, payer, stamp):
    """Drain known managed expiry boundaries before advancing the owner stream.

    The caller holds the tenant lock. Expiry is effective at the stored UTC
    deadline, not the polling time. Never fabricate a backdated event after
    later owner evidence. An idle owner needs the expiry sweep or a future
    cutoff certifier to call this function explicitly.
    """
    if not lifecycle_available(db):
        return 0
    from datetime import datetime, timedelta

    from src.api.entities_api.models.models import File

    epoch = datetime(1970, 1, 1)
    cutoff = epoch + timedelta(microseconds=stamp)
    native = table(
        "pd_native_bytes", column("payer"), column("source_id"), column("assoc")
    )
    due = (
        db.execute(
            select(File.id, File.expires_at)
            .join(native, native.c.source_id == File.id)
            .where(
                native.c.payer == payer,
                File.user_id == payer,
                File.expires_at.is_not(None),
                File.expires_at <= cutoff,
            )
            .order_by(File.expires_at, File.id, native.c.assoc)
            .with_for_update()
        )
        .tuples()
        .all()
    )
    count = 0
    for source_id, expiry in dict.fromkeys(due):
        delta = expiry - epoch
        effective = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
        for row in _unit_rows(db, payer, source_id=source_id):
            count += _transition(db, row, raw=False, paused=True, stamp=effective)
    return count


def suspend_inventory(db, payer, *, store=None, source_id=None):
    """Pause a soft-deleted store or canonical source in the same SQL transaction."""
    require((store is None) != (source_id is None), "one lifecycle scope required")
    if not lifecycle_available(db):
        return 0
    native = _unit_rows(
        db, payer, store_id=store.id if store else None, source_id=source_id
    )
    raw = _unit_rows(db, payer, store_id=store.id, raw=True) if store else []
    if not native and not raw:
        return 0
    stamp = clock_us(db)
    count = flush_due_expiries(db, payer, stamp)
    for row in native:
        count += _transition(db, row, raw=False, paused=True, stamp=stamp)
    for row in raw:
        require(
            row.collection_name == store.collection_name, "raw store identity mismatch"
        )
        count += _transition(db, row, raw=True, paused=True, stamp=stamp)
    return count


def resume_available_inventory(db, payer, store_id):
    """Future restoration integration hook, not a restore endpoint.

    Caller holds the tenant fence and has flushed an authorized restoration.
    Only current, retained, visible identities can resume. An expired or
    still-deleted source does not resume when its store is restored.
    """
    if not lifecycle_available(db):
        return 0
    from datetime import datetime, timedelta

    from src.api.entities_api.models.models import File, VectorStore, VectorStoreFile

    from .lifecycle import Status, StoreStatus

    stamp = clock_us(db)
    flush_due_expiries(db, payer, stamp)
    store = db.execute(
        select(VectorStore)
        .where(VectorStore.id == store_id, VectorStore.user_id == payer)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    require(
        store is not None
        and store.deleted_at is None
        and store.status == StoreStatus.active
        and not (store.config or {}).get("_pd_permanent_delete"),
        "store is not restorable",
    )
    cutoff = datetime(1970, 1, 1) + timedelta(microseconds=stamp)
    count = 0
    for row in _unit_rows(db, payer, store_id=store_id):
        eligible = db.execute(
            select(VectorStoreFile.id)
            .join(File, File.id == VectorStoreFile.source_file_id)
            .where(
                VectorStoreFile.id == row.assoc,
                VectorStoreFile.vector_store_id == store_id,
                VectorStoreFile.ingestion_generation == row.generation,
                VectorStoreFile.source_file_id == row.source_id,
                VectorStoreFile.status == Status.completed,
                VectorStoreFile.indexed_chunk_count > 0,
                File.user_id == payer,
                File.deleted_at.is_(None),
                (File.expires_at.is_(None) | (File.expires_at > cutoff)),
            )
            .with_for_update()
        ).first()
        if eligible:
            count += _transition(db, row, raw=False, paused=False, stamp=stamp)
    for row in _unit_rows(db, payer, store_id=store_id, raw=True):
        require(
            row.collection_name == store.collection_name, "raw store identity mismatch"
        )
        count += _transition(db, row, raw=True, paused=False, stamp=stamp)
    return count
