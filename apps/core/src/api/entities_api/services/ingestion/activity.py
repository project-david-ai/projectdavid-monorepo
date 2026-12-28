"""Detached activity admission and positive drain acknowledgement.

The worker must register before touching source bytes or starting embedding.
It may acknowledge only after its execution and temporary-file cleanup have
actually finished. A lease, timeout, exception, or process heartbeat is not
an acknowledgement. No record expires with age. A record that its process
cannot acknowledge any more is removed only on proof that the process is gone:
each process holds a database lock of its own for as long as it runs
(ProcessLock), and a free lock is that proof (recover_activities).
"""

import logging
import time
from dataclasses import dataclass
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi import HTTPException
from projectdavid_orm import IngestionActivity
from sqlalchemy import delete, select, text

from src.api.entities_api.services.erasure_state import lock_user, require_mutable_user

logger = logging.getLogger(__name__)

# A live process takes a dropped lock back within KEEP_SECONDS, so a lock that is free twice,
# CONFIRM_SECONDS apart, belongs to a process that is gone.
KEEP_SECONDS = 2.0
CONFIRM_SECONDS = 15.0


@dataclass(frozen=True)
class Activity:
    id: str
    user_id: str
    worker_id: str


def register_activity(sessions, *, user_id, worker_id, kind, clock=time.time):
    """Commit admission before returning authority to start detached work."""
    if kind not in {"document", "query"}:
        raise ValueError("Invalid ingestion activity kind.")
    for value in (user_id, worker_id):
        if not isinstance(value, str) or not value.strip() or len(value) > 64:
            raise ValueError("Invalid activity identity.")
    token = Activity(uuid4().hex, user_id, worker_id)
    with sessions.begin() as db:
        require_mutable_user(db, user_id)
        db.add(
            IngestionActivity(
                id=token.id,
                user_id=user_id,
                worker_id=worker_id,
                kind=kind,
                started_at=int(clock()),
            )
        )
    return token


def acknowledge_activity(sessions, activity):
    """Internal worker-only acknowledgement after verified local drain.

    Pending erasure must not prevent the worker from acknowledging. Never
    call this merely because a lease expired or a task raised an exception.
    An absent matching record is a harmless no-op (including retry after an
    uncertain acknowledgement commit).
    """
    with sessions.begin() as db:
        if lock_user(db, activity.user_id) is None:
            return False
        row = db.execute(
            select(IngestionActivity)
            .where(
                IngestionActivity.id == activity.id,
                IngestionActivity.user_id == activity.user_id,
                IngestionActivity.worker_id == activity.worker_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            return False
        db.delete(row)
        return True


def require_ingestion_drain(db, user_id):
    """Called while holding the quarantined user's canonical row lock."""
    active = db.execute(
        select(IngestionActivity.id)
        .where(IngestionActivity.user_id == user_id)
        .limit(1)
        .with_for_update()
    ).scalar_one_or_none()
    if active is not None:
        raise HTTPException(
            status_code=409,
            detail="Account deletion is pending ingestion worker reconciliation.",
        )


def _lock_name(worker_id):
    return (
        "pd-ingestion." + worker_id
    )  # MySQL: at most 64 characters, one server-wide space


class ProcessLock:
    """A MySQL lock that this process holds for as long as it runs.

    Its release, by the end of the process or of its connection, is what proves to another
    process that the records of this worker id can no longer be acknowledged and that the work
    behind them cannot continue. A keeper thread takes a lock back that a lost connection
    dropped while the process lives.
    """

    def __init__(self, engine, worker_id):
        self.engine = engine
        self.name = _lock_name(worker_id)
        self._connection = None
        self._mutex = Lock()
        self._stopped = Event()

    def hold(self, *, every=KEEP_SECONDS):
        """Take the lock and keep it. Raises when it cannot be taken."""
        with self._mutex:
            self._take()
        Thread(target=self._keep, args=(every,), daemon=True).start()

    def held(self):
        with self._mutex:
            return self._held()

    def release(self):
        self._stopped.set()
        with self._mutex:
            self._drop()

    def is_free(self, worker_id):
        """Whether no process holds the lock of that worker id."""
        with self.engine.connect() as connection:
            free = connection.execute(
                text("SELECT IS_FREE_LOCK(:name)"), {"name": _lock_name(worker_id)}
            ).scalar()
        return free == 1

    def _take(self):
        connection = self.engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        )
        try:
            taken = connection.execute(
                text("SELECT GET_LOCK(:name, 5)"), {"name": self.name}
            ).scalar()
        except BaseException:
            connection.invalidate()
            raise
        if taken != 1:
            connection.close()
            raise RuntimeError("The process lock could not be taken.")
        self._connection = connection

    def _held(self):
        if self._connection is None:
            return False
        try:
            return (
                self._connection.execute(
                    text("SELECT IS_USED_LOCK(:name) = CONNECTION_ID()"),
                    {"name": self.name},
                ).scalar()
                == 1
            )
        except Exception:
            return False

    def _drop(self):
        connection, self._connection = self._connection, None
        if connection is not None:
            # Closing the session releases its locks; a pooled return would keep them.
            connection.invalidate()
            connection.close()

    def _keep(self, every):
        while not self._stopped.wait(every):
            with self._mutex:
                if self._stopped.is_set() or self._held():
                    continue
                self._drop()
                try:
                    self._take()
                except Exception as error:
                    logger.warning(
                        "Ingestion process lock not held (%s).", type(error).__name__
                    )


def recover_activities(
    sessions,
    *,
    worker_id,
    is_free,
    confirm_after=CONFIRM_SECONDS,
    wait=time.sleep,
):
    """Remove the records of processes that are gone; never because of their age."""
    with sessions() as db:
        others = db.scalars(
            select(IngestionActivity.worker_id)
            .where(IngestionActivity.worker_id != worker_id)
            .distinct()
        ).all()
    gone = [other for other in others if is_free(other)]
    if not gone:
        return 0
    wait(confirm_after)
    removed = 0
    for other in gone:
        if not is_free(other):
            continue
        with sessions() as db:
            records = db.execute(
                select(IngestionActivity.id, IngestionActivity.user_id).where(
                    IngestionActivity.worker_id == other
                )
            ).all()
        for activity_id, user_id in records:
            with sessions.begin() as db:
                lock_user(db, user_id)
                removed += db.execute(
                    delete(IngestionActivity).where(
                        IngestionActivity.id == activity_id,
                        IngestionActivity.worker_id == other,
                    )
                ).rowcount
    if removed:
        logger.warning("Removed %d ingestion records of processes gone.", removed)
    return removed
