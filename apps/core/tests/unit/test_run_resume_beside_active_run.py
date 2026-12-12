"""A finished run resumes only when no other run of its thread is active (INV-RUN-01).

Admission refuses a second active run on a thread. A status write that moves a finished run
back to an active status is the other way into the same state, so it refuses the same way.
"""

import pytest
from fastapi import HTTPException
from projectdavid_common.validation import StatusEnum
from sqlalchemy import event
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.entities_api.models.models import Run, Thread, User
from src.api.entities_api.services import runs_service
from src.api.entities_api.services.erasure_state import erasures

SIBLING_DETAIL = "Thread already has a non-terminal run."


@pytest.fixture
def resume_db(monkeypatch, tmp_path):
    # A file database: the check reads the thread's runs in a session of its own, so the two
    # sessions must not share one connection.
    engine = create_engine(f"sqlite:///{tmp_path / 'runs.sqlite'}")
    try:
        for model in (User, Thread, Run):
            model.__table__.create(engine)
        erasures.create(engine)
        factory = sessionmaker(engine)
        monkeypatch.setattr(runs_service, "SessionLocal", factory)
        monkeypatch.setattr(
            runs_service.RunService, "_to_read_model", lambda self, run: run.status
        )
        with factory() as db:
            db.add(User(id="owner"))
            db.add_all(
                Thread(id=thread_id, owner_id="owner", created_at=1, object="thread")
                for thread_id in ("thread_a", "thread_b")
            )
            db.commit()
        yield factory
    finally:
        engine.dispose()


def _add_run(factory, run_id, thread_id, status):
    with factory() as db:
        db.add(
            Run(
                id=run_id,
                user_id="owner",
                assistant_id="assistant_test",
                thread_id=thread_id,
                object="thread.run",
                status=status,
            )
        )
        db.commit()


def _status(factory, run_id):
    with factory() as db:
        return db.get(Run, run_id).status


@pytest.mark.parametrize(
    "finished", [StatusEnum.completed, StatusEnum.failed, StatusEnum.expired]
)
@pytest.mark.parametrize(
    "target",
    [
        StatusEnum.queued.value,
        StatusEnum.in_progress.value,
        StatusEnum.pending_action.value,
    ],
)
def test_a_finished_run_cannot_resume_beside_an_active_run(resume_db, finished, target):
    _add_run(resume_db, "run_done", "thread_a", finished)
    _add_run(resume_db, "run_live", "thread_a", StatusEnum.in_progress)

    with pytest.raises(HTTPException) as error:
        runs_service.RunService().update_run_status("run_done", target)

    assert (error.value.status_code, error.value.detail) == (409, SIBLING_DETAIL)
    assert _status(resume_db, "run_done") == finished
    assert _status(resume_db, "run_live") == StatusEnum.in_progress


def test_a_finished_run_resumes_when_its_thread_has_no_other_active_run(resume_db):
    _add_run(resume_db, "run_done", "thread_a", StatusEnum.completed)
    # A cancelled run of the thread is finished, and an active run of another thread is not
    # this thread's.
    _add_run(resume_db, "run_cancelled", "thread_a", StatusEnum.cancelled)
    _add_run(resume_db, "run_elsewhere", "thread_b", StatusEnum.in_progress)

    runs_service.RunService().update_run_status(
        "run_done", StatusEnum.in_progress.value
    )

    assert _status(resume_db, "run_done") == StatusEnum.in_progress


def test_a_run_that_is_already_active_changes_status_without_the_resume_check(
    resume_db,
):
    # Only a finished run that resumes is checked. An active run moving between active statuses
    # is not a second active run, whatever else the thread holds.
    _add_run(resume_db, "run_live", "thread_a", StatusEnum.in_progress)

    runs_service.RunService().update_run_status(
        "run_live", StatusEnum.pending_action.value
    )

    assert _status(resume_db, "run_live") == StatusEnum.pending_action


def test_a_resume_locks_the_user_then_the_thread_then_the_run_and_reads_after(
    resume_db,
):
    """The lock order is the order of admission, then the Run (reviewed on SQLite, which ignores
    row locks: the statements, their order and the session each runs in are what this test sees).
    """
    _add_run(resume_db, "run_done", "thread_a", StatusEnum.completed)
    log = []

    def record(state):
        if not state.is_select:
            return
        statement = state.statement
        tables = [source.name for source in statement.get_final_froms()]
        locking = getattr(statement, "_for_update_arg", None) is not None
        log.append((tables[0], locking, id(state.session)))

    event.listen(resume_db, "do_orm_execute", record)
    runs_service.RunService().update_run_status(
        "run_done", StatusEnum.in_progress.value
    )

    assert [table for table, locking, _ in log if locking] == [
        "users",
        erasures.name,
        "threads",
        "runs",
    ]
    # The thread's runs are read after the Thread lock, in a session of its own: the snapshot of
    # the session that holds the locks began with its first read of the run, before any lock.
    holder = next(session for table, locking, session in log if table == "users")
    thread_lock = next(
        i for i, (table, locking, _) in enumerate(log) if table == "threads"
    )
    assert [
        (table, locking)
        for table, locking, session in log[thread_lock + 1 :]
        if session != holder
    ] == [("runs", False)]
