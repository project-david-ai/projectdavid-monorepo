"""Remove what ended deep research left behind (spec 005 FR-023).

Each delegation makes a thread for its research worker, and the engine removes a temporary
Assistant only when the Run ends in the engine's own hands, so a cancel while nothing ran the
Run, or a killed process, leaves it. Once the Runs of such a thread or Assistant have ended,
and no evidence retention hold names their research tree, both go. The Runs, their Actions and
the execution ledger stay: the ledger keeps each actor's Assistant as a snapshot of its own.
"""

from __future__ import annotations

import logging

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    EvidenceRetentionHold,
    ExecutionActor,
    RunExecutionEpoch,
)

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.models.models import Assistant, Run, Thread
from src.api.entities_api.services.assistants_service import AssistantService
from src.api.entities_api.services.execution_lifecycle_reconciler import (
    ExecutionLifecycleReconciler,
)
from src.api.entities_api.services.run_claim import ENDED_STATUSES
from src.api.entities_api.services.threads_service import ThreadService

logger = logging.getLogger(__name__)

WORKER_ROLE = "research_worker"
# The actors whose Assistants research makes for one Run and then removes.
RESEARCH_ROLES = ("research_supervisor", WORKER_ROLE)


def _lineage(db, *criteria):
    """The actors that meet ``criteria``, each with its epoch and that epoch's Run."""
    return (
        db.query(ExecutionActor, RunExecutionEpoch, Run)
        .join(RunExecutionEpoch, RunExecutionEpoch.id == ExecutionActor.epoch_id)
        .join(Run, Run.id == RunExecutionEpoch.run_id)
        .filter(ExecutionActor.ephemeral.is_(True), *criteria)
        .all()
    )


def _is_temporary(assistant) -> bool:
    return (assistant.meta_data or {}).get("is_research_ephemeral") == "true"


def _needed(db, runs, epochs, before: int) -> bool:
    """Whether a Run of ``runs``, or of the research trees of ``epochs``, has not ended before
    ``before``, or a retention hold names one of those trees."""
    roots = {epoch.root_run_id for epoch in epochs}
    trees = runs + db.query(Run).filter(Run.id.in_(roots)).all()
    for run in trees:
        ended = (run.completed_at, run.failed_at, run.cancelled_at, run.created_at)
        if getattr(run.status, "value", run.status) not in ENDED_STATUSES:
            return True
        if max(at or 0 for at in ended) >= before:
            return True
    held = db.query(EvidenceRetentionHold.id).filter(
        EvidenceRetentionHold.root_run_id.in_(roots | {run.id for run in runs}),
        EvidenceRetentionHold.released_at.is_(None),
    )
    return held.first() is not None


def _worker_thread_owner(db, thread_id: str, before: int):
    """The owner of ``thread_id`` where every Run of it is a research worker's and none of them
    is needed; else None."""
    runs = db.query(Run).filter(Run.thread_id == thread_id).all()
    rows = _lineage(
        db,
        ExecutionActor.execution_role == WORKER_ROLE,
        Run.thread_id == thread_id,
    )
    if {run.id for run in runs} != {run.id for _, _, run in rows}:
        return None  # somebody else used the thread
    if _needed(db, runs, [epoch for _, epoch, _ in rows], before):
        return None
    thread = db.get(Thread, thread_id)
    return thread.owner_id if thread is not None else None


def _assistant_owner(db, assistant_id: str, before: int, dry_run: bool):
    """The owner of the research Assistant ``assistant_id`` where none of its Runs is needed
    and the ledger could close its actors; else None."""
    assistant = db.get(Assistant, assistant_id)
    if assistant is None or not _is_temporary(assistant):
        return None
    rows = _lineage(db, ExecutionActor.assistant_id_snapshot == assistant_id)
    runs = [run for _, _, run in rows]
    runs += db.query(Run).filter(Run.assistant_id == assistant_id).all()
    if _needed(db, runs, [epoch for _, epoch, _ in rows], before):
        return None
    # A Run that ended away from its engine left its actor open: it is retired first, so that
    # the ledger records it.
    reconciler = ExecutionLifecycleReconciler()
    closed = {"CLEAN", "ASSISTANT_DELETION_PENDING"}
    if dry_run:
        closed.add("TERMINAL_LEDGER_REPAIR")
    for actor, _, _ in rows:
        finding = reconciler.reconcile_terminal(actor.id, dry_run=dry_run)
        if finding.kind not in closed:
            logger.warning(
                "Research actor %s needs a look: %s", actor.id, finding.reason
            )
            return None
    return assistant.owner_id


def temporary_assistants(db, epoch_ids: list[str]) -> dict[str, str]:
    """The Assistants that research made for these attempts and that are still there, each with
    its owner."""
    made = (
        db.query(Assistant)
        .join(ExecutionActor, ExecutionActor.assistant_id_snapshot == Assistant.id)
        .filter(
            ExecutionActor.epoch_id.in_(epoch_ids),
            ExecutionActor.ephemeral.is_(True),
            ExecutionActor.execution_role.in_(RESEARCH_ROLES),
        )
    )
    return {each.id: each.owner_id for each in made if _is_temporary(each)}


def _sweep(ids, owner_of, delete, dry_run: bool) -> int:
    removed = 0
    for found in ids:
        try:
            with SessionLocal() as db:
                owner = owner_of(db, found)
            if owner is None:
                continue
            if not dry_run:
                delete(found, owner)
            removed += 1
        except Exception as exc:  # one of them never stops the others
            logger.warning("Research leftover %s is kept: %s", found, exc)
    return removed


def remove_research_leftovers(*, before: int, dry_run: bool = False) -> tuple[int, int]:
    """Remove the research workers' threads and the temporary research Assistants whose Runs
    all ended before ``before`` (Unix seconds). Returns how many of each went."""
    with SessionLocal() as db:
        worker_runs = _lineage(db, ExecutionActor.execution_role == WORKER_ROLE)
        kept = Thread.id.in_({run.thread_id for _, _, run in worker_runs})
        thread_ids = sorted(row.id for row in db.query(Thread.id).filter(kept))
        of_research = db.query(Assistant.id).join(
            ExecutionActor, ExecutionActor.assistant_id_snapshot == Assistant.id
        )
        assistant_ids = sorted(
            row.id
            for row in of_research.filter(
                ExecutionActor.ephemeral.is_(True),
                ExecutionActor.execution_role.in_(RESEARCH_ROLES),
            ).distinct()
        )

    threads = _sweep(
        thread_ids,
        lambda db, found: _worker_thread_owner(db, found, before),
        ThreadService().delete_thread,
        dry_run,
    )
    assistants = _sweep(
        assistant_ids,
        lambda db, found: _assistant_owner(db, found, before, dry_run),
        lambda found, owner: AssistantService().delete_assistant(
            found, owner, permanent=True
        ),
        dry_run,
    )
    return threads, assistants
