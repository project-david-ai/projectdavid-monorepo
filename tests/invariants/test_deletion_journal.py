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
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from projectdavid_orm import (
    ApiKey,
    CodingWorkspaceRepository,
    File,
    Thread,
    User,
    VectorStore,
)
from sqlalchemy import inspect
from src.api.entities_api.daemons import purge_expired_evidence, replay_deletions
from src.api.entities_api.services import (
    account_access,
    agent_memory,
    coding_git,
    coding_workspaces,
    deletion_journal,
)
from src.api.entities_api.services.deletion_journal import entries, forget_old, note
from src.api.entities_api.services.erasure_state import erasures, subject_hash
from src.api.entities_api.services.github_app import Repository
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


def _key(db, owner):
    """The secret of a new key of ``owner``, and its prefix."""
    from src.api.entities_api.services.api_key_service import ApiKeyService

    plain, row = ApiKeyService(db).create_key(owner.id, key_name="a key")
    return plain, row.prefix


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
    # nothing that is still there, and asks for each of the two once.
    assert len(entries(backup_made)) == 4
    status, said = _replay(since=backup_made)
    assert (status, said) == (0, "not in the backup: 2\n")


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
@pytest.mark.parametrize(
    "route, protected, in_the_backup",
    [
        ("/v1/users/{0}/apikeys/{1}", False, False),
        # The owner has no right to this one. In an older backup it still is an ordinary key.
        ("/v1/admin/users/{0}/keys/{1}/protection", True, True),
        ("/v1/admin/users/{0}/keys/{1}/protection", True, False),
    ],
    ids=["a_leaked_key", "the_key_of_a_portal", "a_key_that_a_portal_took_since"],
)
def test_what_the_backup_does_not_know_an_administrator_of_is_repeated_as_its_owner(
    db, make, ask, journal, route, protected, in_the_backup
):
    """An administrator ends somebody's key. The backup is older than that administrator."""
    owner, stranger, administrator = make.user(), make.user(), make.user(is_admin=True)
    ids = [each.id for each in (owner, stranger, administrator)]
    _, prefix = _key(db, owner)
    _, kept = _key(db, stranger)
    db.query(ApiKey).update({"is_protected": protected})
    db.commit()
    since = datetime.now(timezone.utc)
    path = route.format(owner.id, prefix)
    assert ask(administrator.id, "DELETE", path).status_code == 204
    (file,) = journal.iterdir()
    # Neither whose key it was nor who asked: the path names the first one.
    assert not [each for each in ids if each in file.read_text() + file.name]

    restored = {"is_active": True, "expires_at": None, "is_protected": in_the_backup}
    db.query(ApiKey).update(restored)
    db.delete(administrator)
    db.commit()
    status, said = _replay("--dry-run", since=since)
    assert status == 0 and said.endswith("found: 1\n")
    status, said = _replay(since=since)
    assert status == 0 and said.endswith("repeated: 1\n") and owner.id in said
    db.expire_all()
    ended = db.query(ApiKey).filter_by(prefix=prefix).one()
    assert (ended.is_active, ended.is_protected) == (False, protected)
    other = db.query(ApiKey).filter_by(prefix=kept).one()
    assert (other.is_active, other.is_protected) == (True, in_the_backup)

    # As its owner, and as nobody else: without that account there is nothing to repeat.
    note(stranger.id, route.format("user_gone", kept))
    assert _replay(since=datetime.now(timezone.utc) - timedelta(seconds=1))[0] == 0
    db.expire_all()
    assert db.query(ApiKey).filter_by(prefix=kept).one().is_active


@pytest.mark.invariant("INV-ARC-14")
def test_a_key_revoked_since_the_backup_stays_off_when_its_closed_account_opens(
    db, make, ask
):
    """The backup is from while the access was closed: every key is off there, revoked or not."""
    owner = make.user()
    (_, revoked), (_, kept) = _key(db, owner), _key(db, owner)
    assert account_access.suspend(owner.id)["keys"] == [revoked, kept]
    copy = _copy(db.query(ApiKey).filter_by(prefix=revoked).one())
    path = f"/v1/users/{owner.id}/apikeys/{revoked}"
    assert ask(owner.id, "DELETE", path).status_code == 204
    db.query(ApiKey).filter_by(prefix=revoked).delete()
    _restore(db, copy)

    assert _replay()[0] == 0
    assert account_access.reopen(owner.id, [revoked, kept])["keys"] == [kept]


@pytest.mark.invariant("INV-ARC-14")
def test_a_file_that_is_deleted_softly_is_deleted_again(db, make, ask):
    owner = make.user()
    file = make.file(owner)
    file_id = file.id
    asked = f"/v1/files/{file_id}/soft-delete"
    assert ask(owner.id, "PATCH", asked).status_code == 200
    (entry,) = entries(EVER)
    assert (entry.method, entry.target) == ("PATCH", asked)

    db.query(File).filter_by(id=file_id).update({"deleted_at": None})
    db.commit()
    status, said = _replay()
    assert status == 0 and said.endswith("repeated: 1\n"), said
    db.expire_all()
    assert db.query(File).filter_by(id=file_id).one().deleted_at is not None
    assert _replay() == (0, "not in the backup: 1\n")


@pytest.mark.invariant("INV-ARC-14")
def test_a_deletion_that_stands_is_noted_although_its_answer_is_an_error(
    db, make, ask, monkeypatch
):
    """A knowledge base is hidden and its end decided before anything outside is asked to go."""
    routes = importlib.import_module("src.api.entities_api.routers.vectors_router")
    owner = make.user()

    def store():
        name = f"vect_{uuid.uuid4().hex[:12]}"
        db.add(
            VectorStore(
                **{"id": name, "user_id": owner.id, "name": "n", "collection_name": name},
                **{"vector_size": 4, "distance_metric": "COSINE", "status": "active"},
                **{"created_at": int(time.time()), "config": {}, "file_count": 0},
            )
        )
        db.commit()
        return name

    def begin(session, owner_id, store_id, collection, *, permanent):
        session.get(VectorStore, store_id).deleted_at = int(time.time())  # SQLite locks no row
        return True

    def down(*_, **__):
        raise RuntimeError("the vector database is down")

    monkeypatch.setattr(routes, "get_vector_runtime", lambda: object())
    monkeypatch.setattr(routes, "finish_store_deletion", down)
    monkeypatch.setattr(routes, "begin_store_deletion", down)
    undecided = store()
    answer = ask(owner.id, "DELETE", f"/v1/vector-stores/{undecided}?permanent=true")
    assert answer.status_code >= 500 and entries(EVER) == []

    monkeypatch.setattr(routes, "begin_store_deletion", begin)
    decided = store()
    asked = f"/v1/vector-stores/{decided}?permanent=true"
    assert ask(owner.id, "DELETE", asked).status_code >= 500
    db.expire_all()
    assert db.get(VectorStore, decided).deleted_at is not None
    (entry,) = entries(EVER)
    assert (entry.subject, entry.target) == (subject_hash(owner.id), asked)

    # What was put into it as a raw text is hidden by the commit, while older points wait.
    kept = store()
    asked = f"/v1/vector-stores/{kept}/files?file_path=a.txt"
    monkeypatch.setattr(routes, "get_vector_runtime", down)
    for detached, noted in (([], 1), (["point_1"], 2)):
        monkeypatch.setattr(routes, "detach_raw_inventory", lambda *_, **__: detached)
        assert ask(owner.id, "DELETE", asked).status_code >= 500
        assert len(entries(EVER)) == noted
    assert entries(EVER)[1].target == asked


#: Every route of the API that takes something away, and whether a restore of the database brings
#: it back. A route that is new belongs in one of the two: repeated without need, it would take
#: what was made since, and without a note what it deleted would come back.
IN_THE_DATABASE = {
    "DELETE /v1/actions/{action_id}",
    "DELETE /v1/admin/users/{target_user_id}/keys/{key_prefix}/protection",
    "DELETE /v1/assistants/{assistant_id}",
    "DELETE /v1/assistants/{assistant_id}/mcp-tools",
    "DELETE /v1/coding/network-credentials/{host}",
    "DELETE /v1/files/{file_id}",
    "DELETE /v1/git/links/github",
    "DELETE /v1/mcp/servers/{server_id}",
    "DELETE /v1/mcp/servers/{server_id}/aws-role",
    "DELETE /v1/mcp/servers/{server_id}/sign-in",
    "DELETE /v1/memories",
    "DELETE /v1/memories/{memory_id}",
    "DELETE /v1/messages/{message_id}",
    "DELETE /v1/provider-keys/{provider_key_id}",
    "DELETE /v1/scratchpads/{scratchpad_id}",
    "DELETE /v1/threads/{thread_id}",
    "DELETE /v1/threads/{thread_id}/workspace",  # the repository that it was cloned from
    "DELETE /v1/users/{user_id}/apikeys/{key_prefix}",
    "DELETE /v1/users/{user_id}/assistants/{assistant_id}",
    "DELETE /v1/vector-stores/{vector_store_id}",
    "DELETE /v1/vector-stores/{vector_store_id}/files",
    "DELETE /v1/vector-stores/{vector_store_id}/files/{file_id}",
    "PATCH /v1/files/{file_id}/soft-delete",
}
ELSEWHERE = {
    "DELETE /v1/scratchpads/{scratchpad_id}/content",  # working notes in Redis
    "DELETE /v1/scratchpads/{scratchpad_id}/entries",
    "POST /v1/scratchpads/{scratchpad_id}/clear",
    "DELETE /v1/users/{user_id}",  # an erasure notes itself, when it begins and when it ends
}


@pytest.mark.invariant("INV-ARC-14")
def test_every_route_that_deletes_is_noted_or_known_to_need_no_note():
    paths = importlib.import_module("src.api.entities_api.app").app.openapi()["paths"]
    deleting = {
        f"{method.upper()} {path}"
        for path, methods in paths.items()
        for method in methods
        if method == "delete"
        or method != "get" and re.search("delet|remov|revok|clear|purge|eras|detach", path)
    }
    assert deleting == IN_THE_DATABASE | ELSEWHERE
    for route in deleting:
        method, path = route.split(" ")
        path = re.sub(r"{\w+}", "x_1", path)
        scope = {"type": "http", "method": method, "path": path}
        assert deletion_journal._deletes(scope) == (route in IN_THE_DATABASE), route


@pytest.mark.invariant("INV-ARC-14")
def test_what_no_restore_brings_back_is_not_deleted_again(db, make, ask, monkeypatch):
    """The files of a coding task are not in the database, so whoever deleted them and worked on
    has new ones. The repository that they came from is in it, and comes back."""
    owner, stranger = make.user(), make.user()
    dump, ids = [], []
    for user in (owner, stranger):
        thread = make.thread(user)
        repository = Repository(7, "an-owner/a-repository", True, "main")
        dump.append(
            _copy(
                coding_git.store_binding(
                    db, user.id, thread.id, repository, "a-branch", "0" * 40, host="a.host"
                )
            )
        )
        ids.append(thread.id)
    asked = []
    monkeypatch.setattr(
        coding_workspaces, "delete", lambda *of: bool(asked.append(of)) or True
    )
    assert ask(owner.id, "DELETE", f"/v1/threads/{ids[0]}/workspace").status_code == 204
    assert len(asked) == 1
    db.query(CodingWorkspaceRepository).delete()
    db.expunge_all()
    _restore(db, *dump)
    # Nobody forgets what another account has cloned.
    note(owner.id, f"/v1/threads/{ids[1]}/workspace")

    status, said = _replay()

    assert status == 0 and said.endswith("repeated: 1, not in the backup: 1\n"), said
    db.expire_all()
    assert [kept.thread_id for kept in db.query(CodingWorkspaceRepository)] == [ids[1]]
    assert len(asked) == 1


@pytest.mark.invariant("INV-ARC-14")
def test_an_entry_that_cannot_be_read_is_said_and_hides_no_other(
    db, make, ask, journal, caplog
):
    owner = make.user()
    thread = make.thread(owner)
    dump = _copy(thread)
    damaged = [
        f"pd-del-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}-{digit * 32}.json"
        for digit in "0123"
    ]
    texts = ("", "[]", '{"subject": "a"', '{"subject": "a", "what": "a customer\'s"}')
    for name, text in zip(damaged, texts):
        (journal / name).write_text(text)
    assert ask(owner.id, "DELETE", f"/v1/threads/{thread.id}").status_code == 200
    _restore(db, dump)

    status, said = _replay()
    assert _threads(db) == set()
    # Something was deleted that nobody can repeat: whoever restores has to know when.
    assert status == 1 and said.endswith("cannot be read: 4, repeated: 1\n"), said
    assert all(f"cannot be read: {name}\n" in said for name in damaged)
    assert "customer" not in said + caplog.text


@pytest.mark.invariant("INV-ARC-14")
def test_repeating_a_deletion_again_and_again_does_not_multiply_it(db, make, ask):
    owner = make.user()
    since = datetime.now(timezone.utc)
    # This one answers "deleted" even where nothing is there.
    assert ask(owner.id, "DELETE", "/v1/memories?all=true").status_code == 200
    for repeated in range(1, 4):
        assert _replay(since=since)[1].endswith("repeated: 1\n")
        assert len(entries(since)) == 1 + repeated


@pytest.mark.invariant("INV-ARC-14")
def test_a_request_is_repeated_with_its_query_and_body(db, make, ask, monkeypatch):
    seen = []

    async def handler(request: Request):
        seen.append((str(request.url.query), await request.body()))
        return {"deleted": True}

    app = importlib.import_module("src.api.entities_api.app").app
    monkeypatch.setattr(app.router, "routes", list(app.router.routes))  # no other test meets it
    app.add_api_route("/v1/later", handler, methods=["DELETE"])
    app.router.routes.insert(0, app.router.routes.pop())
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
        "owner": None,
        "method": "DELETE",
        "target": "/v1/threads/thread_1",
        "body": None,
    }
    assert forget_old(now=time.time() + 36 * 86_400) == 1
    assert list(store.objects) == ["pd-up-20261231-file_1_a.txt"]
