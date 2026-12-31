"""What was deleted stays deleted when a backup is restored (specs/001-platform-baseline):
INV-ARC-14.

A restored backup is played by writing the deleted rows again, as an older dump would. The command
then repeats the deletions from the file storage, where the journal is.
"""

from __future__ import annotations

import importlib
import io
import json
import logging
import time
from datetime import datetime, timedelta, timezone

import pytest
from projectdavid_orm import Thread, User
from sqlalchemy import inspect
from src.api.entities_api.daemons import purge_expired_evidence, replay_deletions
from src.api.entities_api.services import agent_memory, deletion_journal
from src.api.entities_api.services.deletion_journal import entries, forget_old, note
from src.api.entities_api.services.erasure_state import erasures, subject_hash
from starlette.requests import Request
from starlette.testclient import TestClient

from invariant_support import principal

EVER = datetime(2020, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def journal(tmp_path, monkeypatch):
    """The journal in a file storage of its own."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(root))
    store = deletion_journal._store
    store.cache_clear()
    yield root
    store.cache_clear()


@pytest.fixture
def ask(db, journal):
    """A request to the whole application, as the account it is made for."""
    from src.api.entities_api.dependencies import get_api_key
    from src.api.entities_api.services.request_activity import (
        track_authenticated_request,
    )

    async def caller(request: Request):
        user_id = request.headers["x-as"]
        track_authenticated_request(user_id)
        return principal(user_id)

    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    app.dependency_overrides[get_api_key] = caller

    def send(user_id, method, target, **more):
        client = TestClient(app, raise_server_exceptions=False)
        return client.request(method, target, headers={"x-as": user_id}, **more)

    return send


def _copy(row):
    """The row as a dump holds it: written again, it is there with the same id."""
    return type(row)(
        **{column.key: getattr(row, column.key) for column in inspect(type(row)).column_attrs}
    )


def _restore(db, *copies):
    db.expire_all()
    db.add_all(copies)
    db.commit()


def _replay(*arguments, since=None):
    since = since or datetime.now(timezone.utc) - timedelta(hours=1)
    out = io.StringIO()
    status = replay_deletions.main(["--since", since.isoformat(), *arguments], out=out)
    return status, out.getvalue()


def _threads(db):
    db.expire_all()
    return {thread_id for (thread_id,) in db.query(Thread.id)}


@pytest.mark.invariant("INV-ARC-14")
def test_a_deletion_is_noted_before_it_is_answered_without_its_account_or_content(
    db, make, ask, journal
):
    owner, stranger = make.user(), make.user()
    mine, other = make.thread(owner), make.thread(owner)
    mine_id, other_id = mine.id, other.id

    assert ask(stranger.id, "DELETE", f"/v1/threads/{mine_id}").status_code == 404
    assert ask(owner.id, "DELETE", "/v1/threads/thread_unknown").status_code == 404
    assert ask(owner.id, "GET", f"/v1/threads/{mine_id}").status_code == 200
    assert entries(EVER) == []  # nothing was deleted

    before = datetime.now(timezone.utc)
    assert ask(owner.id, "DELETE", f"/v1/threads/{mine_id}").status_code == 200
    (entry,) = entries(before)
    assert entry.at <= datetime.now(timezone.utc)
    assert (entry.subject, entry.target) == (
        subject_hash(owner.id),
        f"/v1/threads/{mine_id}",
    )
    (file,) = journal.iterdir()
    assert owner.id not in file.read_text() + file.name

    # What a request names beside its path is kept too, or its repetition would be another one.
    answer = ask(owner.id, "DELETE", "/v1/memories?end_user=ann%20b")
    assert answer.status_code == 200, answer.text
    assert entries(before)[1].target == "/v1/memories?end_user=ann%20b"
    assert _threads(db) == {other_id}


@pytest.mark.invariant("INV-ARC-14")
def test_a_storage_that_fails_or_does_not_answer_refuses_no_deletion(
    db, make, ask, monkeypatch, caplog
):
    owner = make.user()
    threads = [make.thread(owner).id for _ in range(2)]
    monkeypatch.setattr(deletion_journal, "WAIT_SECONDS", 0.05)

    class Broken:
        def put_bytes(self, *_, **__):
            raise RuntimeError("no such bucket: secret")

    class Slow:
        def put_bytes(self, *_, **__):
            time.sleep(1)

    for store, reason in ((Broken(), "RuntimeError"), (Slow(), "TimeoutError")):
        monkeypatch.setattr(deletion_journal, "_store", lambda store=store: store)
        caplog.clear()
        began = time.monotonic()
        answer = ask(owner.id, "DELETE", f"/v1/threads/{threads.pop()}")
        assert answer.status_code == 200
        assert time.monotonic() - began < 0.9
        (said,) = [r for r in caplog.records if r.name == deletion_journal.__name__]
        assert said.levelno == logging.ERROR and reason in said.getMessage()
        assert "secret" not in said.getMessage() and "thread_" not in said.getMessage()
    assert _threads(db) == set()


@pytest.mark.invariant("INV-ARC-14")
def test_what_an_agent_forgets_for_its_user_is_noted_like_the_owners_own_deletion(
    db, make, ask
):
    owner = make.user()
    memory = agent_memory.RunMemory(
        user_id=owner.id, run_id="run_1", thread_id="thread_1", assistant_id="asst_1"
    )
    gone = agent_memory.save_note(memory, "likes tea")["id"]
    agent_memory.delete_note(memory, gone)
    with pytest.raises(agent_memory.MemoryRefused):
        agent_memory.delete_note(memory, gone)

    (entry,) = entries(EVER)
    assert (entry.subject, entry.target) == (
        subject_hash(owner.id),
        f"/v1/memories/{gone}",
    )


@pytest.mark.invariant("INV-ARC-14")
def test_after_a_restore_what_was_deleted_since_the_backup_goes_again_and_nothing_else(
    db, make, ask
):
    owner, stranger = make.user(), make.user()
    names = ("before", "after", "kept", "theirs")
    rows = {n: make.thread(stranger if n == "theirs" else owner) for n in names}
    ids = {name: row.id for name, row in rows.items()}
    dump = {name: _copy(row) for name, row in rows.items()}

    assert ask(owner.id, "DELETE", f"/v1/threads/{ids['before']}").status_code == 200
    backup_made = datetime.now(timezone.utc)
    assert ask(owner.id, "DELETE", f"/v1/threads/{ids['after']}").status_code == 200
    assert ask(stranger.id, "DELETE", f"/v1/threads/{ids['theirs']}").status_code == 200
    _restore(db, dump["after"], dump["theirs"])

    status, said = _replay("--dry-run", since=backup_made)
    assert status == 0 and said.endswith("found: 2\n")
    assert _threads(db) == {ids["after"], ids["kept"], ids["theirs"]}

    status, said = _replay(since=backup_made)
    assert status == 0, said
    assert said.endswith("repeated: 2\n") and ids["after"] in said
    assert _threads(db) == {ids["kept"]}

    # What it repeated is noted again: a backup made before that needs it. A second run finds
    # nothing that is still there.
    assert len(entries(backup_made)) == 4
    status, said = _replay(since=backup_made)
    assert (status, said) == (0, "not in the backup: 4\n")


@pytest.mark.invariant("INV-ARC-14")
def test_a_repeated_deletion_has_only_the_rights_of_the_account_that_asked_for_it(
    db, make, ask
):
    owner, stranger = make.user(), make.user()
    thread = make.thread(owner)
    note(stranger.id, f"/v1/threads/{thread.id}")
    note("user_unknown", f"/v1/threads/{thread.id}")

    assert _replay() == (0, "not in the backup: 2\n")
    assert _threads(db) == {thread.id}


@pytest.mark.invariant("INV-ARC-14")
def test_a_request_is_repeated_with_its_query_and_body(db, make, ask, monkeypatch):
    seen = []

    async def handler(request: Request):
        seen.append((str(request.url.query), await request.body()))
        return {"deleted": True}

    app = importlib.import_module("src.api.entities_api.app").app
    app.add_api_route("/v1/later", handler, methods=["DELETE"])
    monkeypatch.setattr(app.router, "routes", app.router.routes[-1:] + app.router.routes[:-1])
    owner = make.user()
    note(owner.id, "/v1/later?file_path=a%2Fb.txt", '{"tools": ["f"]}')
    status, said = _replay()
    assert status == 0, said
    assert seen == [("file_path=a%2Fb.txt", b'{"tools": ["f"]}')]


@pytest.mark.invariant("INV-ARC-14")
def test_an_erased_account_is_erased_again_after_a_restore(
    db, make, ask, erase, monkeypatch
):
    owner = make.user()
    owner_id, dump = owner.id, _copy(owner)
    thread = make.thread(owner)
    dumped = _copy(thread)
    note(owner_id, f"/v1/threads/{thread.id}")
    assert erase(owner_id) == (204, None)
    # When it began and when it was complete: a backup of any moment before either needs one.
    noted = [entry for entry in entries(EVER) if entry.target is None]
    assert [entry.subject for entry in noted] == [subject_hash(owner_id)] * 2

    db.execute(erasures.delete())
    db.commit()
    _restore(db, dump, dumped)
    refusals = [(409, "Account deletion is pending."), None]

    def again(self, user_id):
        from fastapi import HTTPException

        refusal = refusals.pop(0)
        if refusal:
            raise HTTPException(*refusal)
        assert erase(user_id) == (204, None)

    monkeypatch.setattr(replay_deletions.UserService, "erase_user", again)
    status, said = _replay()
    assert status == 1
    assert said == f"waiting: {owner_id} the account 409 Account deletion is pending.\nwaiting: 1\n"
    status, said = _replay()
    assert (status, said) == (0, f"repeated: {owner_id} the account\nrepeated: 1\n")
    db.expire_all()
    assert db.query(User).filter_by(id=owner_id).count() == 0
    assert _threads(db) == set()


@pytest.mark.invariant("INV-ARC-14")
@pytest.mark.parametrize(
    ("days", "kept"), [(None, 35), ("90", 90), ("soon", 35), ("0", 35)]
)
def test_an_entry_goes_when_no_kept_backup_needs_it(
    journal, monkeypatch, caplog, days, kept
):
    if days is not None:
        monkeypatch.setenv("DELETION_JOURNAL_DAYS", days)
    (journal / "a file of a customer").write_text("kept")
    note("user_1", "/v1/threads/thread_1")
    made = time.time()
    day = 86_400

    assert forget_old(now=made + kept * day - 60) == 0
    assert forget_old(now=made + kept * day + 60, dry_run=True) == 1
    assert len(entries(EVER)) == 1
    assert forget_old(now=made + kept * day + 60) == 1
    assert entries(EVER) == []
    assert [each.name for each in journal.iterdir()] == ["a file of a customer"]
    assert ("DELETION_JOURNAL_DAYS" in caplog.text) == (days in ("soon", "0"))

    note("user_1", "/v1/threads/thread_1")
    monkeypatch.setattr(purge_expired_evidence, "expire_evidence", lambda **_: _nothing())
    monkeypatch.setattr(
        deletion_journal.time, "time", lambda: made + kept * day + 60
    )
    purge_expired_evidence.run_cycle()
    assert entries(EVER) == []


def _nothing():
    from src.api.entities_api.services.evidence_retention import Expired

    return Expired()


@pytest.mark.invariant("INV-ARC-14")
def test_the_command_says_what_it_cannot_know_and_refuses_an_unclear_moment(db, journal):
    out = io.StringIO()
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
    for unclear in ("yesterday", "2026-12-30T03:00:00", tomorrow.isoformat()):
        assert replay_deletions.main(["--since", unclear], out=out) == 2
    now = datetime.now(timezone.utc)
    assert _replay(since=now - timedelta(days=34)) == (0, "Nothing was deleted since.\n")
    status, said = _replay(since=now - timedelta(days=36))
    assert status == 1 and "noted for 35 days" in said


@pytest.mark.invariant("INV-ARC-14")
@pytest.mark.parametrize("system", ["s3", "samba"])
def test_the_journal_works_on_every_file_storage(monkeypatch, system):
    """S3 lists the names that begin with a text, the older share the entries of a directory."""

    class Store:
        backend_name = system
        objects: dict = {"pd-up-20261231-file_1_a.txt": b"a customer's"}

        def put_bytes(self, data, key, *, content_type=None):
            self.objects[key] = data

        def get_bytes(self, key):
            return self.objects[key]

        def list_keys(self, prefix=""):
            if system == "samba" and prefix:
                raise OSError("no such directory")
            return [key for key in self.objects if key.startswith(prefix)]

        def delete(self, key, *, missing_ok=False):
            del self.objects[key]

    store = Store()
    monkeypatch.setattr(deletion_journal, "_store", lambda: store)
    note("user_1", "/v1/threads/thread_1")
    (entry,) = entries(EVER)
    assert json.loads(store.objects[entry.key]) == {
        "subject": subject_hash("user_1"),
        "target": "/v1/threads/thread_1",
        "body": None,
    }
    assert forget_old(now=time.time() + 36 * 86_400) == 1
    assert list(store.objects) == ["pd-up-20261231-file_1_a.txt"]
