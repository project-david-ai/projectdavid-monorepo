"""Take a deleted conversation out of the records of its Runs (spec 005 FR-030, INV-RUN-24).

A conversation is more than its messages. A Run holds the instructions and the metadata that its
owner gave it and the definitions of its tools; its Actions hold what each tool was asked and what
it answered. When the owner deletes the thread, that goes too, from the thread's Runs and from
those that worked for them. What stays is the record that a Run took place: ids, model, status,
times, counts and the names of the tools that were called. Billing and the execution ledger point
at it, and ``evidence_retention.py`` deletes it a year after it was made.

``ThreadService.delete_thread`` asks for it as soon as the thread is gone. A Run that was still at
work then is found later by the hourly pass of ``daemons/purge_orphaned_threads.py``, which looks
for the Runs of any conversation that is gone, however it went, and for what was still written
after it: into a Run that was empty already, or as a message of the thread. The thread of a worker
that a killed engine left behind goes as well. While an open evidence hold names a Run, all of it
stays.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from projectdavid_orm.projectdavid_orm.execution_ledger import (
    EvidenceRetentionHold,
    RunExecutionEpoch,
)
from sqlalchemy import delete, exists, func, null, or_, select, update

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.db.isolation import read_committed
from src.api.entities_api.models.models import Action, Message, Run, Thread
from src.api.entities_api.services import coding_explore
from src.api.entities_api.services.run_claim import ENDED_STATUSES
from src.api.entities_api.services.run_metadata_policy import (
    CONVERSATION_DELETED_KEY,
    ENGINE_OWNED_RUN_METADATA,
    EXECUTION_CLAIM_KEY,
)

logger = logging.getLogger(__name__)

DEFAULT_BATCH = 200
#: Without its thread nobody can continue a Run. One that never recorded its end is over once
#: nothing was heard of it for this long.
SILENT_SECONDS = 86_400
#: How far a Run is followed to the one that it worked for. The engine delegates one level deep.
_MOST_LEVELS = 8


# --- which conversation a Run belongs to ---------------------------------------------------------


def _worked_for(run: Any) -> Optional[str]:
    """The Run for which the engine started this one: a research worker's or an explorer's."""
    explorer = coding_explore.binding(run)
    if explorer is not None:
        return explorer["parent_run_id"] or None
    meta = run.meta_data if isinstance(run.meta_data, dict) else {}
    named = meta.get("root_run_id")
    return named if isinstance(named, str) and named != run.id else None


def first_run(db, run: Any) -> Any:
    """The Run of the owner's own conversation that ``run`` worked for, or ``run`` itself."""
    for _ in range(_MOST_LEVELS):
        parent = _worked_for(run)
        found = db.get(Run, parent) if parent else None
        if found is None or found.user_id != run.user_id:
            break
        run = found
    return run


def _thread_exists(db, thread_id: str) -> bool:
    return db.scalar(select(exists().where(Thread.id == thread_id)))


def conversation_exists(db, run: Any) -> bool:
    """Whether the thread that ``run`` belongs to is still there. A worker's own thread goes
    with its work, so the thread that counts is that of the Run it worked for."""
    return _thread_exists(db, first_run(db, run).thread_id)


def is_held(db, run: Any, *others: str) -> bool:
    """Whether an open evidence hold names the Run, the one that it worked for, or one of
    ``others``. A hold past its own ``expires_at`` still counts: a person releases it.

    A hold is written under the row of the Run that it names. The caller has the row of ``run``;
    that of the first Run is taken here, so that no hold comes between the answer and what is
    deleted for it (PI-22: a worker's row before that of the Run that it worked for).
    """
    first = first_run(db, run).id
    db.execute(select(Run.id).where(Run.id == first).with_for_update())
    held = select(EvidenceRetentionHold.id).where(
        EvidenceRetentionHold.root_run_id.in_({run.id, first, *others}),
        EvidenceRetentionHold.released_at.is_(None),
    )
    return db.execute(held.limit(1)).first() is not None


#: Where a worker's Run names the one that it worked for (``_worked_for``).
_NAMED = (
    Run.meta_data["root_run_id"].as_string(),
    Run.meta_data[(coding_explore.METADATA_KEY, "parent_run_id")].as_string(),
)


def workers_of(owner_id: Optional[str], run_ids: list[str]):
    """The Runs that the engine started for one of these."""
    return select(Run.id).where(
        Run.user_id == owner_id, or_(*(named.in_(run_ids) for named in _NAMED))
    )


def _made_by_engine(db, run: Any) -> bool:
    """Whether the engine made the Run for another one. The ledger says so, or the mark of an
    explorer; the other marks are older than the rule that no client writes them."""
    if coding_explore.binding(run) is not None:
        return True
    delegated = exists().where(
        RunExecutionEpoch.run_id == run.id, RunExecutionEpoch.root_run_id != run.id
    )
    return db.scalar(select(delegated))


def left_by_worker(db, run: Any) -> Optional[str]:
    """The thread of a worker that is still there, as after its engine was killed, unless its
    owner started a Run of their own on it."""
    if not _made_by_engine(db, run) or not _thread_exists(db, run.thread_id):
        return None
    runs = db.scalars(select(Run).where(Run.thread_id == run.thread_id)).all()
    return run.thread_id if all(_made_by_engine(db, each) for each in runs) else None


# --- what goes -----------------------------------------------------------------------------------


def _is_over(db, run: Any, now: int) -> bool:
    """Whether nobody works on the Run any more."""
    if getattr(run.status, "value", run.status) in ENDED_STATUSES:
        return True
    meta = run.meta_data if isinstance(run.meta_data, dict) else {}
    claim = meta.get(EXECUTION_CLAIM_KEY)
    attempts = select(func.max(RunExecutionEpoch.last_seen_at)).where(
        RunExecutionEpoch.run_id == run.id
    )
    signs = (
        run.created_at,
        run.started_at,
        claim.get("seen_at") if isinstance(claim, dict) else None,
        db.scalar(attempts),
    )
    return max(at or 0 for at in signs) < now - SILENT_SECONDS


def _empty(db, run: Any, now: int) -> None:
    """Take everything out of the Run and its Actions that the conversation put there."""
    meta = run.meta_data if isinstance(run.meta_data, dict) else {}
    tools = run.tools if isinstance(run.tools, list) else []
    run.instructions = None
    run.last_error = None
    run.incomplete_details = None
    run.required_action = None
    run.tool_resources = null()
    run.tools = [
        {"type": tool["type"]}
        for tool in tools
        if isinstance(tool, dict) and isinstance(tool.get("type"), str)
    ]
    run.meta_data = {
        **{key: meta[key] for key in ENGINE_OWNED_RUN_METADATA if key in meta},
        CONVERSATION_DELETED_KEY: meta.get(CONVERSATION_DELETED_KEY) or now,
    }
    db.execute(
        update(Action)
        .where(Action.run_id == run.id)
        .values(function_args=null(), result=null(), decision_payload=null())
        .execution_options(synchronize_session=False)
    )


def _forget(run_id: str, now: int, dry_run: bool = False) -> bool:
    """Empty one Run whose conversation is gone, in a transaction of its own that decides once
    the Run's row is its own (PI-22). False where it keeps what it holds."""
    with SessionLocal() as db:
        read_committed(db)
        run = db.execute(
            select(Run)
            .where(Run.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if run is None or not _is_over(db, run, now) or conversation_exists(db, run):
            return False
        if is_held(db, run):
            return False
        if dry_run:
            return True
        left, owner_id = left_by_worker(db, run), run.user_id
        if not left:
            _empty(db, run, now)
            db.commit()
            return True
    # First the thread: once the Run is empty, nothing leads to it any more. Not at the top: the
    # threads' service asks this module when one of them goes.
    from src.api.entities_api.services.threads_service import ThreadService

    ThreadService().delete_thread(left, owner_id)
    return _forget(run_id, now)


def forget_conversation(thread_id: str, owner_id: Optional[str]) -> int:
    """Empty the Runs of a thread that its owner has just deleted, and those that worked for
    them. Returns how many; the others wait for the hourly pass."""
    now = int(time.time())
    with SessionLocal() as db:
        own = list(
            db.scalars(
                select(Run.id).where(
                    Run.user_id == owner_id, Run.thread_id == thread_id
                )
            )
        )
        workers = list(db.scalars(workers_of(owner_id, own))) if own else []
    return sum(_forget(run_id, now) for run_id in dict.fromkeys([*own, *workers]))


def _holds_content():
    """What the engine still writes when a conversation goes under it: the error that a Run ended
    with, a tool's answer, the next call. It lands in a Run that is empty already."""
    said = (
        Run.instructions,
        Run.last_error,
        Run.incomplete_details,
        Run.required_action,
    )
    called = (Action.function_args, Action.result, Action.decision_payload)
    return or_(
        *(at.is_not(None) for at in said),
        exists().where(
            Action.run_id == Run.id, or_(*(at.is_not(null()) for at in called))
        ),
    )


def forget_deleted_conversations(
    *, now: Optional[int] = None, batch: int = DEFAULT_BATCH, dry_run: bool = False
) -> int:
    """Empty every Run whose conversation is gone and that nobody has emptied yet, or that got
    something after it. A worker's Run is looked at also while its own thread is there.
    """
    now = int(time.time()) if now is None else now
    emptied, after = 0, ""
    while True:
        with SessionLocal() as db:
            run_ids = list(
                db.scalars(
                    select(Run.id)
                    .where(
                        Run.id > after,
                        or_(
                            ~exists().where(Thread.id == Run.thread_id),
                            *(named.is_not(None) for named in _NAMED),
                        ),
                        or_(
                            Run.meta_data[CONVERSATION_DELETED_KEY]
                            .as_integer()
                            .is_(None),
                            _holds_content(),
                        ),
                    )
                    .order_by(Run.id)
                    .limit(batch)
                )
            )
        if not run_ids:
            return emptied
        after = run_ids[-1]
        for run_id in run_ids:
            try:
                emptied += _forget(run_id, now, dry_run)
            except Exception as exc:  # one of them never stops the others
                logger.error(
                    "Run %s of a deleted conversation is kept: %s", run_id, exc
                )


def remove_stray_messages(*, batch: int = DEFAULT_BATCH, dry_run: bool = False) -> int:
    """Delete the messages whose thread is gone. One that was being saved as its thread went is
    stored after it: no foreign key ties the two."""
    gone = ~exists().where(Thread.id == Message.thread_id)
    with SessionLocal() as db:
        if dry_run:
            return db.scalar(select(func.count(Message.id)).where(gone))
        removed = 0
        while True:
            of = list(
                db.scalars(
                    select(Message.thread_id).where(gone).distinct().limit(batch)
                )
            )
            if not of:
                return removed
            stray = delete(Message).where(Message.thread_id.in_(of))
            removed += db.execute(
                stray.execution_options(synchronize_session=False)
            ).rowcount
            db.commit()
