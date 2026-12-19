"""Quarantine-time billing evidence; physical cleanup remains independently gated."""

import logging
import time

from sqlalchemy import select

from src.api.entities_api.services.erasure_state import subject_hash

from .inventory import clock_us, require
from .inventory_reconciliation import (
    CUTOFF_TABLE,
    _table,
    cutoff_available,
    detach_for_erasure,
    schema_available,
    verify_owner,
)

log = logging.getLogger(__name__)


def _receipt(db, payer):
    table = _table(CUTOFF_TABLE)
    return (
        db.execute(
            select(table)
            .where(table.c.subject_hash == subject_hash(payer))
            .with_for_update()
        )
        .mappings()
        .one_or_none()
    )


def capture_cutoff(db, payer):
    """New quarantine only; caller holds the user lock.

    A savepoint around this call protects quarantine on accounting errors.
    No late cutoff is fabricated for a pre-existing pending erasure.
    """
    if not schema_available(db):
        require(not cutoff_available(db), "incomplete vector erasure schema")
        return
    require(cutoff_available(db), "vector erasure cutoff schema unavailable")
    require(_receipt(db, payer) is None, "vector erasure cutoff already exists")
    # MySQL is the metering database. SQLite is used for non-metering tests.
    stamp = (
        clock_us(db)
        if db.get_bind().dialect.name != "sqlite"
        else time.time_ns() // 1000
    )
    table = _table(CUTOFF_TABLE)
    db.execute(
        table.insert().values(
            subject_hash=subject_hash(payer), at_us=stamp, accounted=False
        )
    )


def reconcile_cutoff(db, payer):
    """Apply the original cutoff once, never the retry time."""
    if not schema_available(db):
        require(not cutoff_available(db), "incomplete vector erasure schema")
        return
    receipt = _receipt(db, payer) if cutoff_available(db) else None
    if receipt is None:
        # Pre-upgrade pending account: no historical cutoff is known.
        # A fully closed vector ledger needs no further detach.
        snapshot = verify_owner(db, payer)
        require(
            not snapshot.live and not any(snapshot.totals.values()),
            "historical erasure cutoff missing",
        )
        return
    if receipt.accounted:
        assert_erasure_accounted(db, payer)
        return
    detach_for_erasure(db, payer, int(receipt.at_us))
    table = _table(CUTOFF_TABLE)
    require(
        db.execute(
            table.update()
            .where(
                table.c.subject_hash == receipt.subject_hash,
                table.c.accounted.is_(False),
            )
            .values(accounted=True)
        ).rowcount
        == 1,
        "vector erasure cutoff update conflict",
    )


def prepare_erasure_accounting(db, payer, *, newly_quarantined):
    """Called in the quarantine transaction, after the credential revocation.

    Commit the cutoff separately from the detach savepoint. A conflicting
    ledger must not undo the security quarantine, and a retry must use the
    same effective time. A database-wide failure still fails the caller's
    transaction; no completion is inferred.
    """
    if newly_quarantined:
        try:
            with db.begin_nested():
                capture_cutoff(db, payer)
        except Exception as exc:
            log.warning(
                "Vector erasure cutoff capture unresolved (%s).", type(exc).__name__
            )
            return
    try:
        with db.begin_nested():
            reconcile_cutoff(db, payer)
    except Exception as exc:
        log.warning("Vector erasure accounting unresolved (%s).", type(exc).__name__)


def assert_erasure_accounted(db, payer):
    """Never remove storage locators while logical accounting is unresolved."""
    from .storage_entitlement import owner

    meter = owner(db, payer)
    if meter is not None:
        require(
            meter.phase == "terminated"
            and meter.binding_digest
            and meter.indexed_bytes == 0,
            "enrolled storage wallet close evidence unresolved",
        )
    if not schema_available(db):
        require(not cutoff_available(db), "incomplete vector erasure schema")
        return
    receipt = _receipt(db, payer) if cutoff_available(db) else None
    snapshot = verify_owner(db, payer)
    require(
        not snapshot.live and not any(snapshot.totals.values()),
        "vector erasure inventory remains",
    )
    if meter is not None:
        require(
            receipt is not None
            and meter.cursor_us == receipt.at_us
            and meter.ack_seq == snapshot.event_count,
            "storage closure mismatch",
        )
    if receipt is not None:
        require(
            receipt.accounted and snapshot.last_us <= receipt.at_us,
            "vector erasure cutoff unresolved",
        )
