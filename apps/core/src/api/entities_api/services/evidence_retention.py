"""Evidence goes a year after it was made (spec 006 FR-014, INV-LED-09).

The platform keeps the record of what its agents did, and of what was done to its accounts, for a
year, and then deletes it, unless an investigation needs it for longer:

* the execution ledger of a Run and of everything that it delegated goes as a whole. Its events
  are a chain (INV-LED-05), so taking one out would break the proof of the others. It goes once
  nothing in it is younger than the period, and only where no open hold names one of its Runs;
* a Run whose conversation is gone goes with its Actions once the ledger has let go of it, a
  worker's before the one that it worked for. A Run of a conversation that is still there
  belongs to that conversation and stays with it;
* an audit record goes by its own date;
* the anchors, which prove outside the database that nobody changed a ledger, go after the
  ledgers that they could still prove.

Time decides, never a status: a record of a Run that was never told that it had ended is as old as
the others. Billing evidence (usage attempts and settlements) is a record of its own with another
period, names its Run only by id and is not touched here.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    EvidenceRetentionHold,
    ExecutionActor,
    ExecutionEvent,
    RunDelegation,
    RunExecutionEpoch,
)
from sqlalchemy import and_, delete, exists, func, or_, select

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.models.models import Action, AuditLog, Run, Thread
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.conversation_cleanup import (
    conversation_exists,
    is_held,
    left_by_worker,
    workers_of,
)
from src.api.entities_api.services.erasure_state import lock_user
from src.api.entities_api.services.execution_ledger_integrity import (
    AnchorSink,
    DirectoryAnchorSink,
)
from src.api.entities_api.services.execution_ledger_service import (
    EVIDENCE_PERIOD_SECONDS,
)
from src.api.entities_api.services.research_cleanup import temporary_assistants
from src.api.entities_api.services.threads_service import ThreadService

logger = logging.getLogger(__name__)

DEFAULT_BATCH = 200

#: The moments of an epoch and of a Run that say how old they are.
_EPOCH_TIMES = (
    RunExecutionEpoch.created_at,
    RunExecutionEpoch.started_at,
    RunExecutionEpoch.last_seen_at,
    RunExecutionEpoch.ended_at,
)
_RUN_TIMES = (
    Run.created_at,
    Run.started_at,
    Run.completed_at,
    Run.failed_at,
    Run.cancelled_at,
)


@dataclass(frozen=True)
class Expired:
    """How much of each kind of evidence went."""

    ledgers: int = 0
    events: int = 0
    runs: int = 0
    audit_records: int = 0
    anchor_files: int = 0


# --- the execution ledger ------------------------------------------------------------------------


def _due_roots(db, before: int, after: str, batch: int) -> list[str]:
    """The next root Runs whose ledgers hold no epoch that was alive since ``before``."""
    return list(
        db.scalars(
            select(RunExecutionEpoch.root_run_id)
            .where(RunExecutionEpoch.root_run_id > after)
            .group_by(RunExecutionEpoch.root_run_id)
            .having(
                and_(*(func.max(func.coalesce(at, 0)) < before for at in _EPOCH_TIMES))
            )
            .order_by(RunExecutionEpoch.root_run_id)
            .limit(batch)
        )
    )


@dataclass(frozen=True)
class _Tree:
    """The ledger of one root Run: its epochs and the Runs that they are of, the root's last."""

    epoch_ids: list[str]
    run_ids: list[str]


def _due_tree(db, root_run_id: str, before: int, now: int) -> Optional[_Tree]:
    """The ledger of a root Run where it may go, with its rows this transaction's own."""
    epochs = db.execute(
        select(RunExecutionEpoch.run_id, RunExecutionEpoch.owner_user_id).where(
            RunExecutionEpoch.root_run_id == root_run_id
        )
    ).all()
    # The order of every writer of a Run's record (PI-22): the owner's row, the Runs (those that
    # were delegated before their root), the attempts.
    for owner in sorted({epoch.owner_user_id for epoch in epochs}):
        lock_user(db, owner)
    run_ids = [*sorted({epoch.run_id for epoch in epochs} - {root_run_id}), root_run_id]
    for run_id in run_ids:
        db.execute(select(Run.id).where(Run.id == run_id).with_for_update())
    tree = db.scalars(
        select(RunExecutionEpoch)
        .where(RunExecutionEpoch.root_run_id == root_run_id)
        .order_by(RunExecutionEpoch.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if not tree:  # its account was erased meanwhile
        return None
    times = [getattr(epoch, at.key) or 0 for epoch in tree for at in _EPOCH_TIMES]
    if any(at >= before for at in times):
        return None
    epoch_ids = [epoch.id for epoch in tree]
    still_kept = select(ExecutionEvent.id).where(
        ExecutionEvent.epoch_id.in_(epoch_ids),
        or_(
            ExecutionEvent.evidence_expires_at > now,
            ExecutionEvent.recorded_at_us >= before * 1_000_000,
        ),
    )
    if db.execute(still_kept.limit(1)).first():
        return None
    if is_held(db, db.get(Run, root_run_id), *run_ids):
        return None
    return _Tree(epoch_ids, run_ids)


def _delete_ledger(db, tree: _Tree) -> None:
    epoch_ids = tree.epoch_ids
    db.execute(delete(ExecutionEvent).where(ExecutionEvent.epoch_id.in_(epoch_ids)))
    db.execute(
        delete(RunDelegation).where(
            or_(
                RunDelegation.parent_epoch_id.in_(epoch_ids),
                RunDelegation.child_epoch_id.in_(epoch_ids),
            )
        )
    )
    db.execute(delete(ExecutionActor).where(ExecutionActor.epoch_id.in_(epoch_ids)))
    db.execute(delete(RunExecutionEpoch).where(RunExecutionEpoch.id.in_(epoch_ids)))
    # The holds that were released: they pinned what is gone now.
    of_tree = EvidenceRetentionHold.root_run_id.in_(tree.run_ids)
    db.execute(delete(EvidenceRetentionHold).where(of_tree))


def _expire_ledger(root_run_id: str, before: int, now: int, dry_run: bool) -> int:
    """Delete the ledger of one root Run where it is due, after what only the ledger says that
    the engine made: the threads of workers and the temporary Assistants that are still there.
    Returns its events, or -1 where it stays."""
    with SessionLocal() as db:
        read_committed(db)
        tree = _due_tree(db, root_run_id, before, now)
        if tree is None:
            return -1
        of_tree = ExecutionEvent.epoch_id.in_(tree.epoch_ids)
        events = db.scalar(select(func.count(ExecutionEvent.id)).where(of_tree))
        if dry_run:
            return events
        workers = [db.get(Run, run_id) for run_id in tree.run_ids[:-1]]
        threads = {left_by_worker(db, run): run.user_id for run in workers}
        threads.pop(None, None)
        assistants = temporary_assistants(db, tree.epoch_ids)
        if not threads and not assistants:
            _delete_ledger(db, tree)
            db.commit()
            return events
    for thread_id, owner in threads.items():
        ThreadService().delete_thread(thread_id, owner)
    for assistant_id, owner in assistants.items():
        AssistantService().delete_assistant(assistant_id, owner, permanent=True)
    return _expire_ledger(root_run_id, before, now, dry_run)


def _expire_ledgers(before: int, now: int, batch: int, dry_run: bool):
    ledgers = events = 0
    after = ""
    while True:
        with SessionLocal() as db:
            roots = _due_roots(db, before, after, batch)
        if not roots:
            return ledgers, events
        after = roots[-1]
        for root in roots:
            try:
                gone = _expire_ledger(root, before, now, dry_run)
            except Exception as exc:  # one that cannot go never stops the others
                logger.error("The ledger of Run %s is kept: %s", root, exc)
                continue
            if gone >= 0:
                ledgers, events = ledgers + 1, events + gone


# --- Runs whose conversation is gone -------------------------------------------------------------


def _unreferenced(run_id):
    """Nothing of the ledger, and no open hold, names the Run (PI-12)."""
    delegated = (
        select(RunDelegation.id)
        .join(Action, Action.id == RunDelegation.parent_action_id)
        .where(Action.run_id == run_id)
    )
    return and_(
        ~exists().where(
            or_(
                RunExecutionEpoch.run_id == run_id,
                RunExecutionEpoch.root_run_id == run_id,
            )
        ),
        ~exists().where(ExecutionEvent.origin_run_id == run_id),
        ~exists().where(
            EvidenceRetentionHold.root_run_id == run_id,
            EvidenceRetentionHold.released_at.is_(None),
        ),
        ~delegated.exists(),
    )


def _expire_run(run_id: str, before: int, dry_run: bool) -> bool:
    with SessionLocal() as db:
        read_committed(db)
        # The owner's row before the Run's, as an erasure of the account takes them.
        owner = db.scalar(select(Run.user_id).where(Run.id == run_id))
        if owner is not None:
            lock_user(db, owner)
        run = db.scalars(
            select(Run)
            .where(Run.id == run_id, _unreferenced(Run.id))
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        if run is None or any(
            (getattr(run, at.key) or 0) >= before for at in _RUN_TIMES
        ):
            return False
        if conversation_exists(db, run) or is_held(db, run):
            return False
        # Whose conversation a worker's Run belonged to, only this one says.
        if db.execute(workers_of(run.user_id, [run_id]).limit(1)).first():
            return False
        if not dry_run:
            db.execute(
                delete(EvidenceRetentionHold).where(
                    EvidenceRetentionHold.root_run_id == run_id
                )
            )
            # Its Actions go with it by their foreign key.
            db.execute(delete(Run).where(Run.id == run_id))
            db.commit()
        return True


def _expire_runs(before: int, batch: int, dry_run: bool) -> int:
    """Those of workers go first and let the ones that they worked for go after them."""
    gone = found = _expire_free_runs(before, batch, dry_run)
    while found and not dry_run:
        found = _expire_free_runs(before, batch, dry_run)
        gone += found
    return gone


def _expire_free_runs(before: int, batch: int, dry_run: bool) -> int:
    gone, after = 0, ""
    while True:
        with SessionLocal() as db:
            run_ids = list(
                db.scalars(
                    select(Run.id)
                    .where(
                        Run.id > after,
                        *(func.coalesce(at, 0) < before for at in _RUN_TIMES),
                        ~exists().where(Thread.id == Run.thread_id),
                        _unreferenced(Run.id),
                    )
                    .order_by(Run.id)
                    .limit(batch)
                )
            )
        if not run_ids:
            return gone
        after = run_ids[-1]
        for run_id in run_ids:
            try:
                gone += _expire_run(run_id, before, dry_run)
            except Exception as exc:
                logger.error("Run %s is kept: %s", run_id, exc)


# --- audit records -------------------------------------------------------------------------------


def _expire_audit_records(before: int, batch: int, dry_run: bool) -> int:
    moment = datetime.fromtimestamp(before, timezone.utc).replace(tzinfo=None)
    old = select(AuditLog.id).where(AuditLog.timestamp < moment)
    with SessionLocal() as db:
        if dry_run:
            return db.scalar(select(func.count()).select_from(old.subquery()))
        gone = 0
        while True:
            ids = list(db.scalars(old.order_by(AuditLog.id).limit(batch)))
            if not ids:
                return gone
            db.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
            db.commit()
            gone += len(ids)


# --- anchors -------------------------------------------------------------------------------------


def _expire_anchors(sink: Optional[AnchorSink], before: int, dry_run: bool) -> int:
    """Only a sink that keeps a file a month can let one go. An old ledger that is held, or that
    could not go, keeps the months since it began."""
    if not isinstance(sink, DirectoryAnchorSink):
        return 0
    with SessionLocal() as db:
        oldest = db.scalar(select(func.min(RunExecutionEpoch.created_at)))
    moment = before if oldest is None else min(before, oldest)
    return sink.drop_before(moment, dry_run=dry_run)


# --- the pass ------------------------------------------------------------------------------------


def expire_evidence(
    *,
    now: Optional[int] = None,
    batch: int = DEFAULT_BATCH,
    dry_run: bool = False,
    sink: Optional[AnchorSink] = None,
) -> Expired:
    """Delete the evidence whose period is over. ``dry_run`` counts what would go now: the Runs
    and anchors that only become free once something else is gone are not among it."""
    now = int(time.time()) if now is None else now
    before = now - EVIDENCE_PERIOD_SECONDS
    ledgers, events = _expire_ledgers(before, now, batch, dry_run)
    return Expired(
        ledgers=ledgers,
        events=events,
        runs=_expire_runs(before, batch, dry_run),
        audit_records=_expire_audit_records(before, batch, dry_run),
        anchor_files=_expire_anchors(sink, before, dry_run),
    )
