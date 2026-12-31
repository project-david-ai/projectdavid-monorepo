"""Access that is taken away reaches the proxy that holds it (INV-COD-59).

A network credential that is replaced or deleted, a git link that is replaced or deleted and an
account that is erased each leave a record in the transaction of the change, and the record is
worked off until the proxy confirms, also when it was away.
"""

from __future__ import annotations

import configparser
import importlib
import types

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from projectdavid_orm.projectdavid_orm.coding_git import CodingGitLink
from projectdavid_orm.projectdavid_orm.models import Credential

from src.api.entities_api.services import (
    coding_credentials,
    coding_egress,
    coding_git,
    coding_revocations,
)


def _session_factory(db):
    bind = db.get_bind()
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=bind, autoflush=False, autocommit=False)


def _enable_egress(monkeypatch, *, socket_exists: bool):
    monkeypatch.setenv("CODING_EGRESS_ENABLED", "true")
    monkeypatch.setenv("CODING_EGRESS_OWNERS", "*")
    monkeypatch.setenv("CODING_EGRESS_CREDENTIALS", "5")
    monkeypatch.setattr(coding_egress, "_sleep", lambda _s: None)
    monkeypatch.setattr(
        coding_egress.EgressControl, "present", lambda _self: socket_exists
    )


def _enable_git(monkeypatch, *, socket_exists: bool):
    monkeypatch.setattr(coding_egress, "_sleep", lambda _s: None)
    monkeypatch.setattr(
        coding_git,
        "git_config",
        lambda: coding_git.GitConfig(enabled=True, control_dir="/tmp/git-ctrl"),
    )
    monkeypatch.setattr(
        coding_git.GitControl, "present", lambda _self: socket_exists
    )


@pytest.mark.invariant("INV-COD-59", "INV-COD-29")
def test_put_replace_and_delete_persist_pending_revocation_and_retry_until_confirmed(
    db, make, monkeypatch, caplog
):
    reconciler = importlib.import_module(
        "src.api.entities_api.daemons.reconcile_coding_revocations"
    )
    sessions = _session_factory(db)
    monkeypatch.setenv(
        "PROJECT_DAVID_CREDENTIAL_KEY", Fernet.generate_key().decode("ascii")
    )
    monkeypatch.setattr(coding_credentials, "SessionLocal", sessions)
    monkeypatch.setattr(coding_revocations, "SessionLocal", sessions)

    owner = make.user()
    other = make.user()
    host = "api.example.test"
    old_secret = "tok-synthetic-old-secret-1111"
    new_secret = "tok-synthetic-new-secret-2222"

    # Egress enabled, proxy socket present but unreachable during replacement.
    _enable_egress(monkeypatch, socket_exists=True)
    calls: list[dict] = []
    proxy_up = {"ok": False}

    def fake_ask(_self, request, timeout=10):
        calls.append(dict(request))
        if not proxy_up["ok"]:
            return None
        return {"ok": True, "dropped": 1}

    monkeypatch.setattr(coding_egress.EgressControl, "ask", fake_ask)

    with caplog.at_level("WARNING"):
        _, created = coding_credentials.put(
            db, owner.id, host, kind="bearer", value=old_secret
        )
        assert created is True
        # No revocation needed for brand-new credential.
        assert coding_revocations.summary(db)["pending"] == 0

        # Replace while proxy is unreachable -> stays pending durably.
        _, created_replace = coding_credentials.put(
            db, owner.id, host, kind="bearer", value=new_secret
        )
        assert created_replace is False

    stats = coding_revocations.summary(db, now_us=10**18)
    assert stats["pending"] == 1
    assert stats["confirmed"] == 0
    row = db.execute(sa.select(coding_revocations.REVOCATIONS)).first()
    assert row.kind == coding_revocations.KIND_EGRESS_CREDENTIAL
    assert row.owner_hash == coding_egress.owner_hash(owner.id)
    assert row.host == host
    assert row.last_error_code == "proxy_unreachable"
    assert row.attempts == 1
    # Never store or log plaintext secrets or raw owner IDs.
    raw_row = str(dict(row._mapping))
    assert old_secret not in raw_row and new_secret not in raw_row
    assert owner.id not in raw_row and owner.id not in caplog.text
    assert old_secret not in caplog.text and new_secret not in caplog.text

    # Not before its time, and then from the record alone: nothing else survives a restart.
    proxy_up["ok"] = True
    assert coding_revocations.process_due(
        sessions, now_us=row.next_attempt_at_us - 1
    ) == {"confirmed": 0, "retried": 0}
    counts = coding_revocations.process_due(
        sessions, now_us=row.next_attempt_at_us + 1
    )
    assert counts == {"confirmed": 1, "retried": 0}
    assert coding_revocations.summary(db)["pending"] == 0
    assert coding_revocations.summary(db)["confirmed"] == 1

    # Delete while egress is enabled and proxy socket is missing -> stays pending!
    _enable_egress(monkeypatch, socket_exists=False)
    coding_credentials.delete(db, owner.id, host)
    pending_row = db.execute(
        sa.select(coding_revocations.REVOCATIONS).where(
            coding_revocations.REVOCATIONS.c.status
            == coding_revocations.STATUS_PENDING
        )
    ).first()
    assert pending_row is not None
    assert pending_row.last_error_code == "proxy_missing"
    # Tenant isolation: other owner's credential is untouched.
    _enable_egress(monkeypatch, socket_exists=True)
    coding_credentials.put(
        db, other.id, host, kind="bearer", value="tok-other-owner-3333"
    )
    assert (
        db.query(Credential)
        .filter(Credential.owner_id == other.id, Credential.kind == "network")
        .count()
        == 1
    )

    # Once socket returns, daemon run_once confirms pending row when due.
    monkeypatch.setattr(
        coding_revocations,
        "_now_us",
        lambda now_us=None: pending_row.next_attempt_at_us + 1
        if now_us is None
        else int(now_us),
    )
    assert reconciler.run_once(sessions) == {
        "confirmed": 1,
        "retried": 0,
        "purged": 0,
    }
    assert calls[-1]["owner"] == coding_egress.owner_hash(owner.id)
    assert calls[-1]["host"] == host
    assert coding_revocations.summary(db)["pending"] == 0


@pytest.mark.invariant("INV-COD-59", "INV-COD-23")
def test_git_disconnect_and_token_revoke_retry_and_never_log_secrets(
    db, make, monkeypatch, caplog
):
    sessions = _session_factory(db)
    monkeypatch.setattr(coding_revocations, "SessionLocal", sessions)
    monkeypatch.setattr(coding_git, "tables_present", lambda: True)
    _enable_git(monkeypatch, socket_exists=True)

    owner = make.user()
    secret_token = "ghs_synthetic_installation_token_9999"
    db.add(
        CodingGitLink(
            id="gl_synthetic_001",
            owner_id=owner.id,
            host="github.com",
            account_id=12345,
            login="synthetic-user",
        )
    )
    db.commit()

    proxy_state = {"up": False}

    def fake_git_ask(_self, request, timeout=10):
        assert request["op"] == "close_owner"
        assert request["owner"] == coding_egress.owner_hash(owner.id)
        if not proxy_state["up"]:
            return None
        return {"ok": True, "revoke": [secret_token]}

    monkeypatch.setattr(coding_git.GitControl, "ask", fake_git_ask)

    # Patch SessionLocal inside delete_link's lazy import target.
    db_mod = importlib.import_module("src.api.entities_api.db.database")
    monkeypatch.setattr(db_mod, "SessionLocal", sessions)

    # Disconnect while git proxy is down -> link deleted, revocation stays pending.
    coding_git.delete_link(db, owner.id)
    assert (
        db.query(CodingGitLink).filter(CodingGitLink.owner_id == owner.id).count() == 0
    )
    row = db.execute(sa.select(coding_revocations.REVOCATIONS)).first()
    assert row.kind == coding_revocations.KIND_GIT_OWNER
    assert row.status == coding_revocations.STATUS_PENDING
    assert row.last_error_code == "proxy_unreachable"

    # GitHub token revoke fails once, succeeds on retry; never logs the token.
    revoke_calls = {"count": 0}

    class FakeAppClient:
        def __init__(self, _app):
            pass

        def revoke(self, token):
            revoke_calls["count"] += 1
            return revoke_calls["count"] >= 2

    monkeypatch.setattr(coding_git, "GitHubApp", FakeAppClient)
    monkeypatch.setattr(
        coding_git,
        "git_config",
        lambda: coding_git.GitConfig(
            enabled=True, control_dir="/tmp/git-ctrl", app=object()
        ),
    )

    proxy_state["up"] = True
    with caplog.at_level("WARNING"):
        assert coding_revocations.process_due(
            sessions, now_us=row.next_attempt_at_us + 1
        ) == {"confirmed": 1, "retried": 0}
    assert revoke_calls["count"] == 2
    assert secret_token not in caplog.text
    assert owner.id not in caplog.text


@pytest.mark.invariant("INV-COD-59", "INV-COD-29")
def test_erasure_enqueues_and_blocks_until_owner_revocations_confirm(
    db, make, monkeypatch
):
    sessions = _session_factory(db)
    owner = make.user()
    other = make.user()

    # Enqueue owner-wide revocations idempotently (as begin_erasure does).
    with sessions() as session:
        assert (
            coding_revocations.enqueue_owner_if_absent(
                session, kind=coding_revocations.KIND_EGRESS_OWNER, owner_id=owner.id
            )
            is not None
        )
        assert (
            coding_revocations.enqueue_owner_if_absent(
                session, kind=coding_revocations.KIND_EGRESS_OWNER, owner_id=owner.id
            )
            is None
        )
        assert (
            coding_revocations.enqueue_owner_if_absent(
                session, kind=coding_revocations.KIND_GIT_OWNER, owner_id=owner.id
            )
            is not None
        )
        # Other owner has a pending row that must not block this owner.
        coding_revocations.enqueue_owner_if_absent(
            session, kind=coding_revocations.KIND_EGRESS_OWNER, owner_id=other.id
        )
        session.commit()

    _enable_egress(monkeypatch, socket_exists=True)
    _enable_git(monkeypatch, socket_exists=True)
    monkeypatch.setattr(coding_egress.EgressControl, "ask", lambda *a, **k: None)
    monkeypatch.setattr(coding_git.GitControl, "ask", lambda *a, **k: {"ok": True, "revoke": []})

    # Egress fails -> drain_owner returns False (erasure stays pending).
    assert coding_revocations.drain_owner(sessions, owner.id) is False
    # Git confirmed, egress still pending.
    rows = {
        (r.owner_hash, r.kind): r.status
        for r in db.execute(sa.select(coding_revocations.REVOCATIONS)).all()
    }
    assert rows[(coding_egress.owner_hash(owner.id), coding_revocations.KIND_GIT_OWNER)] == "confirmed"
    assert rows[(coding_egress.owner_hash(owner.id), coding_revocations.KIND_EGRESS_OWNER)] == "pending"

    # Egress recovers -> drain_owner succeeds, leaving other owner untouched.
    monkeypatch.setattr(
        coding_egress.EgressControl, "ask", lambda *a, **k: {"ok": True, "dropped": 0}
    )
    assert coding_revocations.drain_owner(sessions, owner.id) is True
    rows = {
        (r.owner_hash, r.kind): r.status
        for r in db.execute(sa.select(coding_revocations.REVOCATIONS)).all()
    }
    assert rows[(coding_egress.owner_hash(owner.id), coding_revocations.KIND_EGRESS_OWNER)] == "confirmed"
    assert rows[(coding_egress.owner_hash(other.id), coding_revocations.KIND_EGRESS_OWNER)] == "pending"


HOUR_US = 3600 * 1_000_000


@pytest.mark.invariant("INV-COD-59")
def test_a_withdrawal_that_is_not_confirmed_is_repeated_less_and_less_often(
    db, make, monkeypatch
):
    sessions = _session_factory(db)
    owner = make.user()
    # The feature is on and the proxy's socket is missing: whoever holds the credential may
    # come back with it, so a missing proxy confirms nothing.
    _enable_egress(monkeypatch, socket_exists=False)
    with sessions() as session:
        coding_revocations.enqueue(
            session,
            kind=coding_revocations.KIND_EGRESS_OWNER,
            owner_id=owner.id,
            now_us=0,
        )
        session.commit()
    waited, now = [], 0
    for attempt in range(1, 10):
        assert coding_revocations.process_due(sessions, now_us=now) == {
            "confirmed": 0,
            "retried": 1,
        }
        db.expire_all()
        row = db.execute(sa.select(coding_revocations.REVOCATIONS)).one()
        assert (row.attempts, row.last_error_code) == (attempt, "proxy_missing")
        waited.append((row.next_attempt_at_us - now) // 1_000_000)
        now = row.next_attempt_at_us
    assert waited == [15, 30, 60, 120, 240, 480, 900, 900, 900]
    # Without the feature no session holds a credential, and there is nothing to withdraw.
    monkeypatch.setenv("CODING_EGRESS_ENABLED", "false")
    assert coding_revocations.process_due(sessions, now_us=now)["confirmed"] == 1


@pytest.mark.invariant("INV-COD-59")
def test_the_reconciler_starts_with_the_api_and_outlives_a_pass_that_fails(
    code_root, monkeypatch, caplog
):
    config = configparser.RawConfigParser()
    config.read_string(
        (code_root / "apps/core/docker/api/supervisord.conf").read_text("utf-8")
    )
    program = config["program:coding_revocation_reconciler"]
    assert program["autostart"] == "true" and program["autorestart"] == "true"
    words = program["command"].split()
    assert words[-1] == "--serve"
    reconciler = importlib.import_module(words[words.index("-m") + 1])

    class Stopped(Exception):
        pass

    passes, slept = [], []

    def one_pass():
        passes.append(len(passes))
        if len(passes) == 1:
            raise RuntimeError("canary-secret")

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            raise Stopped

    monkeypatch.setattr(reconciler, "run_once", one_pass)
    monkeypatch.setattr(reconciler.time, "sleep", sleep)
    with pytest.raises(Stopped):
        reconciler.main(["--serve"])
    assert passes == [0, 1] and slept == [15, 15]
    assert "RuntimeError" in caplog.text and "canary-secret" not in caplog.text


@pytest.mark.invariant("INV-COD-59")
def test_a_confirmed_revocation_goes_after_a_day_and_a_waiting_one_never(
    db, make, monkeypatch, caplog
):
    reconciler = importlib.import_module(
        "src.api.entities_api.daemons.reconcile_coding_revocations"
    )
    sessions = _session_factory(db)
    # Neither proxy answers, so nothing that waits is confirmed by the daemon's own pass.
    _enable_egress(monkeypatch, socket_exists=False)
    owner = make.user()
    now = 10**15

    def record(host, *, created, confirmed=None):
        with sessions() as session:
            row_id = coding_revocations.enqueue(
                session,
                kind=coding_revocations.KIND_EGRESS_CREDENTIAL,
                owner_id=owner.id,
                host=host,
                now_us=now - created * HOUR_US,
            )
            session.commit()
        if confirmed is not None:
            coding_revocations.mark_confirmed(
                sessions, row_id, now_us=now - confirmed * HOUR_US
            )
        return row_id

    def left():
        db.expire_all()
        return set(db.scalars(sa.select(coding_revocations.REVOCATIONS.c.id)))

    old = [
        record(f"old-{n}.example.test", created=25 + n, confirmed=25 + n)
        for n in range(3)
    ]
    # Confirmed within the day, although it waited for days before that.
    recent = record("recent.example.test", created=90, confirmed=23)
    waiting = record("waiting.example.test", created=24 * 60)
    assert left() == {*old, recent, waiting}

    # A pass deletes at most as many as it is told to, the oldest first.
    assert coding_revocations.purge_confirmed(sessions, limit=2, now_us=now) == 2
    assert left() == {old[0], recent, waiting}
    # The daemon's pass deletes the rest, and keeps repeating what waits.
    monkeypatch.setattr(
        coding_revocations,
        "_now_us",
        lambda now_us=None: now if now_us is None else int(now_us),
    )
    with caplog.at_level("INFO"):
        assert reconciler.run_once(sessions) == {
            "confirmed": 0,
            "retried": 1,
            "purged": 1,
        }
    assert left() == {recent, waiting}
    assert reconciler.run_once(sessions)["purged"] == 0
    # The log counts them and names neither the owner nor a host.
    assert "purged=1" in caplog.text
    assert "example.test" not in caplog.text
    assert coding_egress.owner_hash(owner.id) not in caplog.text


@pytest.mark.invariant("INV-COD-59")
def test_an_erased_account_leaves_no_revocation_record(db, make, monkeypatch, erase):
    sessions = _session_factory(db)
    owner, other = make.user(), make.user()
    owner_hash, other_hash = (
        coding_egress.owner_hash(user.id) for user in (owner, other)
    )
    with sessions() as session:
        for user in (owner, other):
            coding_revocations.enqueue(
                session,
                kind=coding_revocations.KIND_EGRESS_CREDENTIAL,
                owner_id=user.id,
                host="registry.example.test",
            )
        session.commit()
    _enable_egress(monkeypatch, socket_exists=True)
    _enable_git(monkeypatch, socket_exists=True)
    monkeypatch.setattr(
        coding_git.GitControl, "ask", lambda *a, **k: {"ok": True, "revoke": []}
    )

    def owners():
        db.expire_all()
        return sorted(
            db.execute(
                sa.select(
                    coding_revocations.REVOCATIONS.c.owner_hash,
                    coding_revocations.REVOCATIONS.c.kind,
                )
            ).all()
        )

    others_row = (other_hash, coding_revocations.KIND_EGRESS_CREDENTIAL)
    # The egress proxy does not answer: the erasure waits, and what it waits for is kept.
    monkeypatch.setattr(coding_egress.EgressControl, "ask", lambda *a, **k: None)
    owner_id = owner.id
    status, _detail = erase(owner_id)
    assert status == 409
    assert owners() == sorted(
        [others_row, *((owner_hash, kind) for kind in coding_revocations.KINDS)]
    )
    # It answers: the erasure ends, and no record names the owner's hash or a host of theirs.
    monkeypatch.setattr(
        coding_egress.EgressControl, "ask", lambda *a, **k: {"ok": True, "dropped": 0}
    )
    assert erase(owner_id) == (204, None)
    assert owners() == [others_row]


@pytest.mark.invariant("INV-COD-59", "INV-COD-23")
def test_a_replaced_link_records_the_closing_that_the_proxy_did_not_confirm(
    db, make, monkeypatch
):
    sessions = _session_factory(db)
    monkeypatch.setattr(
        importlib.import_module("src.api.entities_api.db.database"),
        "SessionLocal",
        sessions,
    )
    monkeypatch.setattr(coding_egress, "_sleep", lambda _s: None)
    config = coding_git.GitConfig(
        enabled=True, control_dir="/tmp/git-ctrl", app=object()
    )
    monkeypatch.setattr(coding_git, "git_config", lambda: config)
    monkeypatch.setattr(coding_git, "_usable", lambda _owner: config)
    monkeypatch.setattr(coding_git.GitControl, "present", lambda _self: True)
    asked: list[dict] = []
    proxy = {"up": False}

    def ask(_self, request, timeout=10):
        asked.append(dict(request))
        return {"ok": True, "revoke": []} if proxy["up"] else None

    monkeypatch.setattr(coding_git.GitControl, "ask", ask)

    class SignIn:
        """GitHub's answers to one sign-in, as the linked account of the moment."""

        account_of = (11, "first-login")

        def exchange(self, _code, _verifier):
            return "ghu_synthetic"

        def account(self, _token):
            return self.account_of

        def delete_user_token(self, _token):
            return True

    client = SignIn()
    owner = make.user()
    owner_id = owner.id

    def link():
        return coding_git.complete_link(db, owner_id, "code", "verifier", client=client)

    def records():
        db.expire_all()
        return db.execute(sa.select(coding_revocations.REVOCATIONS)).all()

    # The first link replaces nothing: nothing closes and nothing is recorded.
    assert link()["login"] == "first-login"
    assert asked == [] and records() == []
    # Another account takes its place while the proxy is away: the link is replaced, the
    # closing is tried at once, and it stays on record for the daemon.
    client.account_of = (22, "second-login")
    assert link()["login"] == "second-login"
    assert {request["op"] for request in asked} == {"close_owner"}
    (row,) = records()
    assert (row.kind, row.owner_hash, row.status, row.last_error_code) == (
        coding_revocations.KIND_GIT_OWNER,
        coding_egress.owner_hash(owner_id),
        coding_revocations.STATUS_PENDING,
        "proxy_unreachable",
    )
    # After a restart of either, the closing is repeated until the proxy confirms it.
    proxy["up"] = True
    asked.clear()
    assert coding_revocations.process_due(
        sessions, now_us=row.next_attempt_at_us + 1
    ) == {"confirmed": 1, "retried": 0}
    assert [request["owner"] for request in asked] == [
        coding_egress.owner_hash(owner_id)
    ]
    assert [row.status for row in records()] == [coding_revocations.STATUS_CONFIRMED]
    # With the proxy up, a replaced link's closing is confirmed in the request itself.
    client.account_of = (33, "third-login")
    assert link()["login"] == "third-login"
    assert [row.status for row in records()] == [
        coding_revocations.STATUS_CONFIRMED
    ] * 2


@pytest.mark.invariant("INV-COD-59")
def test_migration_creates_and_drops_coding_credential_revocations_table(db):
    mig = importlib.import_module(
        "migrations.versions.c4f8a2d19e05_coding_credential_revocations"
    )
    engine = sa.create_engine("sqlite:///:memory:")
    fake_ctx = types.SimpleNamespace(as_sql=False)
    with engine.begin() as conn:
        original_op = mig.op
        mig.op = types.SimpleNamespace(
            get_context=lambda: fake_ctx,
            get_bind=lambda: conn,
        )
        try:
            mig.upgrade()
            assert sa.inspect(conn).has_table(coding_revocations.TABLE_NAME)
            mig.downgrade()
            assert not sa.inspect(conn).has_table(coding_revocations.TABLE_NAME)
        finally:
            mig.op = original_op
