"""Operator-enrolled vector funding under the canonical owner lock.

Every operation uses the existing canonical owner lock. The authorization
journal is the only separate transaction: it must survive an ambiguous Portal
response and the publication transaction's rollback. It never locks users or
inventory, and has no FK to either. No receipt is delivered from uncommitted
inventory. Existing owners are not silently enrolled.
"""

import json
import os
from uuid import uuid4

from sqlalchemy import column, inspect, select, table

from src.api.entities_api.clients.vector_storage_bridge import (
    HOUR_US,
    StorageCreditUnavailable,
    VectorStorageBridge,
    fingerprint,
    require,
)
from src.api.entities_api.services.erasure_state import erasure_state, lock_user

DAY_US = 24 * HOUR_US
OWNER = table(
    "pd_storage_billing_owners",
    *[
        column(name)
        for name in (
            "payer",
            "enrolled_at_us",
            "enrollment_digest",
            "phase",
            "funded_until_us",
            "ack_seq",
            "indexed_bytes",
            "cursor_us",
            "settled_through_us",
            "last_cutoff_us",
            "renewal_id",
            "quoted_at_us",
            "binding_digest",
            "activation_us",
        )
    ],
)
INTENT = table(
    "pd_storage_billing_intents",
    *[
        column(name)
        for name in (
            "authorization_id",
            "payer",
            "op_key",
            "proposal",
            "quoted_at_us",
            "valid_until_us",
            "binding_digest",
            "state",
        )
    ],
)
FIELDS = (
    "op_key",
    "payer",
    "store_id",
    "assoc",
    "source_id",
    "generation",
    "digest",
    "action_name",
    "owner_seq",
    "store_seq",
    "from_bytes",
    "to_bytes",
)
EVENT = table("pd_native_events", *[column(name) for name in (*FIELDS, "at_us")])
PENDING = ("prepared", "granted", "fenced")


def _clock(db):
    from .inventory import clock_us

    return clock_us(db)


def _verify(db, payer):
    from .inventory_reconciliation import verify_owner

    return verify_owner(db, payer)


def _flush(db, payer, stamp):
    from .inventory import flush_due_expiries

    return flush_due_expiries(db, payer, stamp)


def owner(db, payer):
    """Must be called under the canonical owner lock, even with transport off."""
    inspector = inspect(db.connection())
    present = inspector.has_table(OWNER.name)
    require(present == inspector.has_table(INTENT.name))
    if not present:
        require(os.getenv("VECTOR_STORAGE_BILLING_TRANSPORT") != "1")
        return None
    return (
        db.execute(select(OWNER).where(OWNER.c.payer == payer).with_for_update())
        .mappings()
        .one_or_none()
    )


def _refuse_the_unfunded(row):
    """A renewal that was refused is answered as missing credit (402), not as an outage.

    Every other state that does not serve (between a cut-off and its renewal, a renewal in
    flight, a billing service that cannot be reached) is answered as unavailable.
    """
    if row.phase == "closed" and row.quoted_at_us is not None:
        raise StorageCreditUnavailable("Insufficient vector storage credit.")


def require_read(db, payer):
    """Fail closed at the database-clock boundary, even during Portal outages."""
    row = owner(db, payer)
    if row is not None:
        _refuse_the_unfunded(row)
        require(
            row.phase in ("open", "activating") and _clock(db) < row.funded_until_us
        )
    return row


def require_metered(db, payer, *, shadow, count=1):
    """Require active metering for every enrolled write."""
    row = owner(db, payer)
    if row is not None:
        require(shadow and count > 0)
        _refuse_the_unfunded(row)
        require(row.phase == "open" and _clock(db) < row.funded_until_us)
        require(_pending(db, payer) is None)
    return row


def _pending(db, payer):
    # The caller holds the user lock; use a separate committed read, not a
    # repeatable-read snapshot/gap lock on the publication connection.
    with db.get_bind().connect() as conn:
        rows = (
            conn.execute(
                select(INTENT).where(
                    INTENT.c.payer == payer, INTENT.c.state.in_(PENDING)
                )
            )
            .mappings()
            .all()
        )
    require(len(rows) <= 1)
    return rows[0] if rows else None


def _journal(db, authorization_id, **values):
    with db.get_bind().begin() as conn:
        require(
            conn.execute(
                INTENT.update()
                .where(INTENT.c.authorization_id == authorization_id)
                .values(**values)
            ).rowcount
            == 1
        )


def _insert_journal(db, values):
    with db.get_bind().begin() as conn:
        conn.execute(INTENT.insert().values(**values))


def _update(db, payer, **values):
    require(
        db.execute(
            OWNER.update().where(OWNER.c.payer == payer).values(**values)
        ).rowcount
        == 1
    )


def _finish(db, intent, state):
    require(
        db.execute(
            INTENT.update()
            .where(INTENT.c.authorization_id == intent.authorization_id)
            .values(state=state)
        ).rowcount
        == 1
    )


def _opening(db, payer, seq, total, stamp):
    # Rebuild only the immutable prefix. Later reductions must be forwarded
    # separately, even when the original enrollment reply was lost.
    events = (
        db.execute(
            select(EVENT)
            .where(EVENT.c.payer == payer, EVENT.c.owner_seq <= seq)
            .order_by(EVENT.c.owner_seq)
            .with_for_update()
        )
        .mappings()
        .all()
    )
    require(len(events) == seq and 0 <= total < 2**63)
    tails = {}
    for event in events:
        require(event.at_us <= stamp)
        tails[event.store_id] = dict(
            store_id=event.store_id,
            store_seq=event.store_seq,
            indexed_bytes=event.to_bytes,
        )
    require(sum(item["indexed_bytes"] for item in tails.values()) == total)
    body = dict(
        payer=payer,
        at_us=stamp,
        owner_seq=seq,
        indexed_bytes=total,
        stores=[tails[key] for key in sorted(tails)],
        ledger_digest=fingerprint([dict(event) for event in events]),
    )
    body["fence_digest"] = fingerprint(dict(kind="opening-v1", **body))
    return body


def enroll_existing(sessions, payer, client):
    """Fence a verified opening inventory. Only a later funded renewal starts service."""
    from .physical_reconciliation import verify_opening_inventory

    VectorStorageBridge.load()
    require(os.getenv("VECTOR_INVENTORY_SHADOW") == "1")
    with sessions.begin() as db:
        require(lock_user(db, payer) is not None and erasure_state(db, payer) is None)
        prior = owner(db, payer)
        if prior is not None:
            return prior.phase
        snapshot = _verify(db, payer)
        verify_opening_inventory(client, db, snapshot)
        stamp = _clock(db)
        _flush(db, payer, stamp)
        snapshot = _verify(db, payer)
        require(snapshot.last_us <= stamp)
        total = sum(snapshot.totals.values())
        body = _opening(db, payer, snapshot.event_count, total, stamp)
        day = stamp // DAY_US * DAY_US
        db.execute(
            OWNER.insert().values(
                payer=payer,
                enrolled_at_us=stamp,
                enrollment_digest=body["fence_digest"],
                phase="enrolling",
                funded_until_us=stamp,
                ack_seq=snapshot.event_count,
                indexed_bytes=total,
                cursor_us=stamp,
                settled_through_us=day,
                last_cutoff_us=day,
            )
        )
    return "enrolling"


def enroll(sessions, payer):
    """Explicit empty-new-owner enrollment. No historical import or auto enrollment."""
    VectorStorageBridge.load()
    require(os.getenv("VECTOR_INVENTORY_SHADOW") == "1")
    with sessions.begin() as db:
        require(lock_user(db, payer) is not None and erasure_state(db, payer) is None)
        require(owner(db, payer) is None)
        snapshot = _verify(db, payer)
        require(not snapshot.stores and not snapshot.live and snapshot.event_count == 0)
        stamp = _clock(db)
        fence = fingerprint(dict(kind="empty-enrollment-v1", payer=payer, at_us=stamp))
        day = stamp // DAY_US * DAY_US
        db.execute(
            OWNER.insert().values(
                payer=payer,
                enrolled_at_us=stamp,
                enrollment_digest=fence,
                phase="enrolling",
                funded_until_us=(stamp // HOUR_US + 1) * HOUR_US,
                ack_seq=0,
                indexed_bytes=0,
                cursor_us=stamp,
                settled_through_us=day,
                last_cutoff_us=day,
            )
        )
    # The enrollment fence commits BEFORE sending evidence. A lost response
    # leaves a retryable enrollment, not an unmetered owner.
    return "enrolling"


def authorize_event(db, params):
    """Called for each positive immutable event before its SQL insert.

    Caller supplies actual server-generated event identity and owns rollback.
    Exactly one growth authorized ahead of the committed event cursor.
    """
    change = {key: params[key] for key in FIELDS}
    if change["to_bytes"] <= change["from_bytes"]:
        return
    _authorize(db, change, params["at_us"])


def authorize_batch(db, events):
    """Each raw point has its own identity, with a single effective time."""
    require(len(events) >= 2)
    first = events[0]
    for offset, event in enumerate(events):
        require(
            all(
                event[k] == first[k]
                for k in ("payer", "store_id", "generation", "source_id", "at_us")
            )
        )
        require(
            event["action_name"] == "publish"
            and event["to_bytes"] > event["from_bytes"]
        )
        require(
            event["owner_seq"] == first["owner_seq"] + offset
            and event["store_seq"] == first["store_seq"] + offset
        )
        if offset:
            require(event["from_bytes"] == events[offset - 1]["to_bytes"])
    require(len({e["op_key"] for e in events}) == len(events))
    _authorize(db, [{k: e[k] for k in FIELDS} for e in events], first["at_us"])


def _authorize(db, change, stamp):
    first = change[0] if isinstance(change, list) else change
    payer = first["payer"]
    row = owner(db, payer)
    if row is None:
        require(not isinstance(change, list))
        return
    require(
        row.phase == "open"
        and os.getenv("VECTOR_INVENTORY_SHADOW") == "1"
        and row.ack_seq + 1 == first["owner_seq"]
        and row.cursor_us <= stamp < row.funded_until_us
        and _clock(db) < row.funded_until_us
        and _pending(db, payer) is None
    )
    bridge = VectorStorageBridge.load()
    authorization_id = uuid4().hex
    body = dict(change=change, authorization_id=authorization_id, quoted_at_us=stamp)
    _insert_journal(
        db,
        dict(
            authorization_id=authorization_id,
            payer=payer,
            op_key=first["op_key"],
            proposal=json.dumps(change, sort_keys=True),
            quoted_at_us=stamp,
            valid_until_us=row.funded_until_us,
            state="prepared",
        ),
    )
    try:
        grant = bridge.grant("authorize", body, row.funded_until_us)
    except StorageCreditUnavailable:
        _journal(db, authorization_id, state="denied")
        raise
    _journal(
        db, authorization_id, state="granted", binding_digest=grant["binding_digest"]
    )
    # A delayed authorization cannot permit publication in a later hour.
    require(_clock(db) < row.funded_until_us)


def _proposal(intent):
    return dict(
        change=json.loads(intent.proposal),
        authorization_id=intent.authorization_id,
        quoted_at_us=intent.quoted_at_us,
    )


def _next_event(db, row):
    return (
        db.execute(
            select(EVENT)
            .where(EVENT.c.payer == row.payer, EVENT.c.owner_seq > row.ack_seq)
            .order_by(EVENT.c.owner_seq)
            .limit(1)
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )


def _fence_growth(db, bridge, row, intent):
    # Tenant lock and an intact committed ledger prove the original
    # publication transaction has finished without this event.
    proposal = json.loads(intent.proposal)
    changes = proposal if isinstance(proposal, list) else [proposal]
    require(changes and changes[0]["op_key"] == intent.op_key)
    require(
        db.execute(
            select(EVENT.c.op_key)
            .where(EVENT.c.op_key.in_([item["op_key"] for item in changes]))
            .with_for_update()
        ).first()
        is None
    )
    binding = intent.binding_digest
    if binding is None:
        try:
            grant = bridge.grant("authorize", _proposal(intent), intent.valid_until_us)
        except StorageCreditUnavailable:
            _finish(db, intent, "denied")
            return "denied"
        binding = grant["binding_digest"]
    _journal(db, intent.authorization_id, state="fenced", binding_digest=binding)
    body = dict(
        payer=row.payer,
        authorization_id=intent.authorization_id,
        binding_digest=binding,
        fence_digest=fingerprint(
            dict(
                kind="nonpublication-v1",
                payer=row.payer,
                authorization_id=intent.authorization_id,
                op_key=intent.op_key,
            )
        ),
    )
    bridge.outcome("reject", body)
    _finish(db, intent, "rejected")
    return "rejected"


def _publish(db, bridge, row, event, intent):
    change = {key: event[key] for key in FIELDS}
    require(event.owner_seq == row.ack_seq + 1 and event.at_us >= row.cursor_us)
    authorization = binding = None
    last = event
    if intent is not None:
        proposal = json.loads(intent.proposal)
        require(event.to_bytes > event.from_bytes)
        if isinstance(proposal, list):
            require(len(proposal) >= 2)
            events = (
                db.execute(
                    select(EVENT)
                    .where(EVENT.c.payer == row.payer, EVENT.c.owner_seq > row.ack_seq)
                    .order_by(EVENT.c.owner_seq)
                    .limit(len(proposal))
                    .with_for_update()
                )
                .mappings()
                .all()
            )
            require(len(events) == len(proposal))
            require(
                all(
                    e.at_us == event.at_us and e.owner_seq == event.owner_seq + offset
                    for offset, e in enumerate(events)
                )
            )
            change = [{key: e[key] for key in FIELDS} for e in events]
            last = events[-1]
    if event.to_bytes > event.from_bytes:
        require(
            intent is not None
            and intent.state == "granted"
            and json.loads(intent.proposal) == change
            and intent.quoted_at_us == event.at_us
            and event.at_us < intent.valid_until_us
            and intent.valid_until_us == row.funded_until_us
            and row.phase == "open"
            and intent.binding_digest
        )
        authorization, binding = intent.authorization_id, intent.binding_digest
    total = row.indexed_bytes + last.to_bytes - event.from_bytes
    require(0 <= total < 2**63)
    bridge.publication(
        dict(
            change=change,
            at_us=event.at_us,
            authorization_id=authorization,
            binding_digest=binding,
        )
    )
    _update(
        db,
        row.payer,
        ack_seq=last.owner_seq,
        indexed_bytes=total,
        cursor_us=event.at_us,
    )
    if authorization:
        _finish(db, intent, "accepted")
    return "publication"


def _cutoff(db, bridge, row, boundary, kind):
    body = dict(
        payer=row.payer,
        cutoff_us=boundary,
        owner_seq=row.ack_seq,
        indexed_bytes=row.indexed_bytes,
    )
    body["evidence_digest"] = fingerprint(
        dict(kind="coverage-boundary-v1", phase=kind, **body)
    )
    bridge.cutoff(body, kind=kind)
    _update(db, row.payer, phase="closed", cursor_us=boundary, last_cutoff_us=boundary)
    return "cutoff"


def _clear_renewal(db, row, phase):
    _update(
        db,
        row.payer,
        phase=phase,
        renewal_id=None,
        binding_digest=None,
        quoted_at_us=None,
        activation_us=None,
    )


def _renew(db, bridge, row, snapshot, *, quarantined):
    if row.phase == "renewing":
        quote = row.quoted_at_us
        until = (quote // HOUR_US + 1) * HOUR_US
        try:
            grant = bridge.grant(
                "renew",
                dict(
                    payer=row.payer,
                    authorization_id=row.renewal_id,
                    quoted_at_us=quote,
                ),
                until,
                cursor_us=row.cursor_us,
                owner_seq=row.ack_seq,
                indexed_bytes=row.indexed_bytes,
            )
        except StorageCreditUnavailable:
            # The quote's time stays: a closed wallet that has one was refused, not only cut off.
            _update(
                db,
                row.payer,
                phase="closed",
                renewal_id=None,
                binding_digest=None,
                activation_us=None,
            )
            return "denied"
        actual = _clock(db)
        if (
            quarantined
            or _flush(db, row.payer, actual)
            or actual >= until
            or snapshot.event_count != row.ack_seq
        ):
            _update(
                db, row.payer, phase="rejecting", binding_digest=grant["binding_digest"]
            )
        else:
            # Actual service entitlement starts at this committed Core boundary.
            # The confirmation is sent in a later transaction, never before it.
            _update(
                db,
                row.payer,
                phase="activating",
                binding_digest=grant["binding_digest"],
                activation_us=actual,
                funded_until_us=until,
            )
        return "renewal-grant"
    body = dict(
        payer=row.payer,
        authorization_id=row.renewal_id,
        binding_digest=row.binding_digest,
    )
    if row.phase == "rejecting":
        body["fence_digest"] = fingerprint(dict(kind="nonactivation-v1", **body))
        bridge.outcome("reject-renewal", body)
        _clear_renewal(db, row, "closed")
        return "renewal-rejected"
    require(row.phase == "activating")
    body["at_us"] = row.activation_us
    body["evidence_digest"] = fingerprint(dict(kind="activation-v1", **body))
    bridge.outcome("confirm-renewal", body)
    _update(db, row.payer, cursor_us=row.activation_us)
    _clear_renewal(db, row, "open")
    return "renewal-confirmed"


def reconcile_once(sessions, payer, *, renew=True):
    """Exactly one durable step; lost acknowledgements replay the same evidence.

    A caller/operator may repeat this command. No scheduling or deployment is
    enabled here. Reductions and expiry evidence precede later hour boundaries.
    """
    bridge = VectorStorageBridge.load()
    with sessions.begin() as db:
        require(lock_user(db, payer) is not None)
        quarantined = erasure_state(db, payer) is not None
        row = owner(db, payer)
        require(row is not None)
        if row.phase == "terminated":
            return "wallet-closed"
        now = _clock(db)
        if quarantined:
            from .erasure_inventory import _receipt

            cutoff = _receipt(db, payer)
            require(cutoff is not None and cutoff.accounted and cutoff.at_us <= now)
            now = cutoff.at_us
        if row.phase == "enrolling":
            snapshot = _verify(db, payer)
            if row.funded_until_us == row.enrolled_at_us:
                require(snapshot.event_count >= row.ack_seq)
                body = _opening(
                    db, payer, row.ack_seq, row.indexed_bytes, row.enrolled_at_us
                )
                require(body["fence_digest"] == row.enrollment_digest)
                bridge.open_existing(body)
                _update(db, payer, phase="closed")
                return "opening-recorded"
            require(snapshot.event_count == 0 and not snapshot.live)
            bridge.enroll(
                dict(
                    payer=payer,
                    owner_seq=0,
                    indexed_bytes=0,
                    at_us=row.enrolled_at_us,
                    fence_digest=row.enrollment_digest,
                )
            )
            _update(db, payer, phase="open")
            return "enrolled"
        # An expiry sweep is a distinct committed step. Never attest an event
        # that was appended in this transaction and may still roll back.
        if not quarantined and _flush(db, payer, now):
            return "expiry"
        snapshot = _verify(db, payer)
        require(snapshot.event_count >= row.ack_seq)
        if row.phase in ("renewing", "activating", "rejecting"):
            return _renew(db, bridge, row, snapshot, quarantined=quarantined)
        intent = _pending(db, payer)
        event = _next_event(db, row)
        if intent is not None:
            if (
                db.execute(
                    select(EVENT.c.op_key)
                    .where(EVENT.c.op_key == intent.op_key)
                    .with_for_update()
                ).first()
                is None
            ):
                return _fence_growth(db, bridge, row, intent)
            require(event is not None and event.op_key == intent.op_key)
        due_day = row.last_cutoff_us // DAY_US * DAY_US
        if due_day > row.settled_through_us:
            day = row.settled_through_us + DAY_US
            require(day == due_day)
            bridge.settle(dict(payer=payer, day_end_us=day))
            _update(db, payer, settled_through_us=day)
            return "settlement"
        if row.phase == "open":
            if event is not None and event.at_us <= row.funded_until_us:
                return _publish(db, bridge, row, event, intent)
            if now >= row.funded_until_us:
                require(intent is None)
                return _cutoff(db, bridge, row, row.funded_until_us, "funded")
        else:
            require(row.phase == "closed" and intent is None)
            midnight = (row.cursor_us // DAY_US + 1) * DAY_US
            if event is not None and event.at_us < midnight:
                return _publish(db, bridge, row, event, None)
            if now >= midnight:
                return _cutoff(db, bridge, row, midnight, "idle")
            if renew and not quarantined and event is None:
                # Reserve only after a durable, unique renewal proposal.
                _update(
                    db,
                    payer,
                    phase="renewing",
                    renewal_id=uuid4().hex,
                    quoted_at_us=now,
                )
                return "renewal-prepared"
        if quarantined:
            require(
                event is None
                and intent is None
                and not snapshot.live
                and row.indexed_bytes == 0
                and row.ack_seq == snapshot.event_count
                and snapshot.last_us <= now
                and row.cursor_us <= now
            )
            body = dict(payer=payer, owner_seq=row.ack_seq, at_us=now)
            body["evidence_digest"] = fingerprint(dict(kind="erasure-v1", **body))
            receipt = bridge.close(body)
            _update(
                db,
                payer,
                phase="terminated",
                cursor_us=now,
                funded_until_us=now,
                binding_digest=receipt,
            )
            return "wallet-closed"
        return "idle"
