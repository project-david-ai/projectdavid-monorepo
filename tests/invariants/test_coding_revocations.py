"""Durable propagation of coding credential revocation and Git withdrawal."""

from __future__ import annotations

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


@pytest.mark.invariant("INV-COD-29")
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

    # Simulated restart & proxy recovery: reconciler picks up and confirms pending row.
    proxy_up["ok"] = True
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
    assert reconciler.run_once(sessions) == {"confirmed": 1, "retried": 0}
    assert calls[-1]["owner"] == coding_egress.owner_hash(owner.id)
    assert calls[-1]["host"] == host
    assert coding_revocations.summary(db)["pending"] == 0


@pytest.mark.invariant("INV-COD-22")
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


@pytest.mark.invariant("INV-COD-29")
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


@pytest.mark.invariant("INV-COD-29")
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
