"""Billed sandbox time (specs/016-coding-agent, sandbox time): INV-COD-56..58.

Core's routes, record and reconciliation run over the suite's database with the billing bridge
replaced by a recording double. The sandbox service runs its real ``CodingService`` with the
stand-in runtime of ``test_coding_agent`` (which isolates nothing: gVisor is proven under the real
runtime) and the real ``SessionTime``, whose two calls to Core are doubles here.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import secrets
import sys
import time

import httpx
import pytest
import sqlalchemy as sa
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from projectdavid_orm import Run
from projectdavid_orm.enums import StatusEnum

from src.api.entities_api.clients import sandbox_billing_bridge as bridge_module
from src.api.entities_api.clients.sandbox_billing_bridge import (
    InsufficientSandboxCredit,
    SandboxAdmissionReceipt,
    SandboxBillingBridge,
    SandboxBillingUnavailable,
)
from src.api.entities_api.services import coding_explore
from src.api.entities_api.services.sandbox_billing_service import (
    SANDBOX_BILLING_SESSIONS,
    SandboxBillingConflict,
    SandboxBillingService,
    sandbox_billing_sessions_table,
)

from invariant_support import principal

agent = importlib.import_module("test_coding_agent")

from sandbox.services import core_artifacts  # noqa: E402
from sandbox.services.coding.billing import (  # noqa: E402
    KEEP_SECONDS,
    BillingUnavailable,
    NoCredit,
    SessionTime,
)
from sandbox.services.coding.environments import CodingEnvironment  # noqa: E402
from sandbox.services.coding.service import CodingService  # noqa: E402
from sandbox.services.coding.session import (  # noqa: E402
    TEXT_BILLING_UNAVAILABLE,
    TEXT_NO_CREDIT,
)

VERSION = "sandbox-v1-" + "a" * 64


# -- Core: the record, the routes and the reconciliation -------------------------------------


class _Bridge:
    """The billing service as Core asks it, with every request and what was committed then."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.calls: list = []
        self.refuse = None
        self.granted = None
        self.confirm_fails = False

    def _committed(self, session_id):
        with self.sessions() as db:
            found = db.execute(
                sa.select(SANDBOX_BILLING_SESSIONS).where(
                    SANDBOX_BILLING_SESSIONS.c.session_id == session_id
                )
            ).first()
        return None if found is None else dict(found._mapping)

    async def admit(self, *, core_user_id, session_id, run_id, max_seconds):
        row = self._committed(session_id)
        self.calls.append(("admit", core_user_id, session_id, run_id, max_seconds, row))
        if self.refuse is not None:
            raise self.refuse
        return SandboxAdmissionReceipt(
            session_id, VERSION, 500, self.granted or max_seconds
        )

    async def settle(self, *, core_user_id, session_id):
        self.calls.append(("settle", core_user_id, session_id))
        if self.confirm_fails:
            raise SandboxBillingUnavailable("down")
        return 7

    async def reject(self, *, core_user_id, session_id):
        self.calls.append(("reject", core_user_id, session_id))
        if self.confirm_fails:
            raise SandboxBillingUnavailable("down")

    def asked(self):
        return [call[0] for call in self.calls]


@pytest.fixture
def billing(db, session_factory, monkeypatch):
    sandbox_billing_sessions_table(sa.MetaData()).create(db.get_bind(), checkfirst=True)
    monkeypatch.setenv("SANDBOX_BILLING_TRANSPORT_ENABLED", "true")
    fake = _Bridge(session_factory)
    monkeypatch.setattr(SandboxBillingBridge, "load", classmethod(lambda cls: fake))
    return fake


def _rows(session_factory):
    with session_factory() as db:
        return [
            dict(row._mapping)
            for row in db.execute(sa.select(SANDBOX_BILLING_SESSIONS))
        ]


def _open(bundle, *, seconds=14_400, session_id=None, attempt=None, run_id=None):
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.dependencies import SANDBOX_SERVICE
    from src.api.entities_api.routers.sandbox_billing_router import (
        SessionOpenReport,
        open_billed_session,
    )

    report = SessionOpenReport(
        session_id=session_id or secrets.token_hex(16),
        run_id=run_id or bundle.run.id,
        attempt_id=attempt or bundle.session.epoch_id,
        max_seconds=seconds,
    )
    with SessionLocal() as db:
        try:
            return (
                asyncio.run(
                    open_billed_session(report, db=db, auth_key=SANDBOX_SERVICE)
                ),
                report.session_id,
            )
        except HTTPException as refused:
            return refused.status_code, report.session_id


def _close(session_id, *, elapsed_ms, opened=True):
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.dependencies import SANDBOX_SERVICE
    from src.api.entities_api.routers.sandbox_billing_router import (
        SessionCloseReport,
        close_billed_session,
    )

    report = SessionCloseReport(
        session_id=session_id, elapsed_ms=elapsed_ms, opened=opened
    )
    background = BackgroundTasks()
    with SessionLocal() as db:
        try:
            close_billed_session(report, background, db=db, auth_key=SANDBOX_SERVICE)
        except HTTPException as refused:
            return refused.status_code
    asyncio.run(background())
    return 200


def _explorer(db, bundle):
    run = db.get(Run, bundle.run.id)
    run.meta_data = {
        coding_explore.METADATA_KEY: {"parent_run_id": "run_parent", "action_id": "a"}
    }
    db.commit()


@pytest.mark.invariant("INV-COD-56")
def test_core_records_and_holds_a_session_before_it_says_that_it_may_start(
    db, make, billing, session_factory
):
    bundle = agent._admission_bundle(db, make)
    answer, session_id = _open(bundle, seconds=14_400)

    assert answer == {"billed": True, "max_seconds": 14_400}
    ((kind, owner, asked_id, run_id, seconds, committed),) = billing.calls
    assert (kind, owner, asked_id, run_id, seconds) == (
        "admit",
        bundle.owner.id,
        session_id,
        bundle.run.id,
        14_400,
    )
    # what the billing service can read at that moment: the pending record of this session
    assert committed["terminal_status"] == "pending"
    assert committed["owner_user_id"] == bundle.owner.id
    (row,) = _rows(session_factory)
    assert (row["price_version"], row["max_seconds"]) == (VERSION, 14_400)


@pytest.mark.invariant("INV-COD-56")
def test_a_hold_covers_at_most_a_day_and_an_explorer_at_most_an_hour(
    db, make, billing, session_factory
):
    bundle = agent._admission_bundle(db, make)
    assert _open(bundle, seconds=10**9)[0] == {"billed": True, "max_seconds": 86_400}
    _explorer(db, bundle)
    assert _open(bundle, seconds=14_400)[0] == {"billed": True, "max_seconds": 3_600}
    billing.granted = 90
    assert _open(bundle, seconds=14_400)[0] == {"billed": True, "max_seconds": 90}


@pytest.mark.invariant("INV-COD-56")
@pytest.mark.parametrize(
    "why",
    ["ended", "superseded", "other_run", "erasure", "no_coding"],
)
def test_an_attempt_that_may_not_work_gets_no_hold(
    db, make, billing, session_factory, why
):
    bundle = agent._admission_bundle(db, make)
    arguments = {}
    if why == "ended":
        agent._set(db, Run, bundle.run.id, status=StatusEnum.cancelled)
    elif why == "superseded":
        arguments["attempt"] = "attempt_of_a_lost_worker"
    elif why == "other_run":
        arguments["run_id"] = "run_that_is_not_there"
    elif why == "erasure":
        make.receipt(bundle.owner)
    else:
        agent._set(db, Run, bundle.run.id, tools=[])

    status, _ = _open(bundle, **arguments)

    assert status == 409
    assert billing.calls == [] and _rows(session_factory) == []


@pytest.mark.invariant("INV-COD-56")
def test_without_billing_core_says_so_and_records_nothing(
    db, make, billing, session_factory, monkeypatch
):
    bundle = agent._admission_bundle(db, make)
    monkeypatch.delenv("SANDBOX_BILLING_TRANSPORT_ENABLED")

    assert _open(bundle)[0] == {"billed": False}
    assert billing.calls == [] and _rows(session_factory) == []


@pytest.mark.invariant("INV-COD-56", "INV-COD-57")
def test_an_account_without_credit_gets_no_session_and_nothing_stays_open(
    db, make, billing, session_factory
):
    bundle = agent._admission_bundle(db, make)
    billing.refuse = InsufficientSandboxCredit("no")

    assert _open(bundle)[0] == 402

    (row,) = _rows(session_factory)
    assert row["terminal_status"] == "failed"
    assert row["billing_outcome"] == "non_billable_failure"
    assert row["confirmed_at_us"] is not None  # nothing was held: nothing more to ask
    assert billing.asked() == ["admit"]


@pytest.mark.invariant("INV-COD-56", "INV-COD-58")
def test_an_unknown_answer_of_the_billing_service_starts_nothing_and_is_released_later(
    db, make, billing, session_factory
):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        confirm_outcomes,
    )

    bundle = agent._admission_bundle(db, make)
    billing.refuse = SandboxBillingUnavailable("timeout")

    status, session_id = _open(bundle)

    assert status == 503
    (row,) = _rows(session_factory)
    assert (row["terminal_status"], row["confirmed_at_us"]) == ("failed", None)
    asyncio.run(confirm_outcomes(session_factory, billing))
    assert billing.calls[-1] == ("reject", bundle.owner.id, session_id)
    assert _rows(session_factory)[0]["confirmed_at_us"] is not None


@pytest.mark.invariant("INV-COD-56")
def test_with_billing_on_a_sandbox_that_holds_no_time_gets_no_coding_call(
    db, make, billing, monkeypatch
):
    from src.api.entities_api.dependencies import SANDBOX_SERVICE

    router = importlib.import_module("src.api.entities_api.routers.sandbox_auth_router")

    bundle = agent._admission_bundle(db, make)
    claims = agent._claims(bundle.run.id, bundle.session.epoch_id, bundle.action.id)
    monkeypatch.setattr(router, "_decode_admission_claims", lambda request: claims)

    def admit(**more):
        request = router.SandboxAdmissionRequest(token="t", mode="coding", **more)
        try:
            router.admit_sandbox_session(request, db=db, auth_key=SANDBOX_SERVICE)
        except HTTPException as refused:
            return refused.status_code
        return 200

    assert admit() == 403
    assert admit(holds_session_time=True) == 200
    monkeypatch.delenv("SANDBOX_BILLING_TRANSPORT_ENABLED")
    assert admit() == 200


@pytest.mark.invariant("INV-COD-57")
def test_a_session_has_one_outcome_and_the_first_one_stands(
    db, make, billing, session_factory
):
    bundle = agent._admission_bundle(db, make)
    _, session_id = _open(bundle)
    time.sleep(0.02)

    assert _close(session_id, elapsed_ms=15) == 200
    assert _close(session_id, elapsed_ms=10, opened=False) == 200

    (row,) = _rows(session_factory)
    assert (row["terminal_status"], row["billing_outcome"], row["billed_ms"]) == (
        "completed",
        "billable",
        15,
    )
    assert billing.asked() == ["admit", "settle"]
    assert _close("f" * 32, elapsed_ms=1) == 404


@pytest.mark.invariant("INV-COD-57")
def test_a_session_is_never_billed_for_more_than_its_hold_or_the_time_that_passed(
    db, make, billing, session_factory
):
    bundle = agent._admission_bundle(db, make)
    billing.granted = 1  # one second
    _, long_one = _open(bundle)
    billing.granted = None
    _, claimed = _open(bundle)
    _, never = _open(bundle)
    with session_factory() as db2, db2.begin():
        db2.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(SANDBOX_BILLING_SESSIONS.c.session_id == long_one)
            .values(started_at_us=SANDBOX_BILLING_SESSIONS.c.started_at_us - 10**10)
        )

    _close(long_one, elapsed_ms=5_000_000)  # past the hold
    _close(claimed, elapsed_ms=5_000_000)  # past the time that passed here
    _close(never, elapsed_ms=900_000, opened=False)  # it never started

    billed = {row["session_id"]: row for row in _rows(session_factory)}
    assert billed[long_one]["billed_ms"] == 1_000
    assert 0 < billed[claimed]["billed_ms"] < 10_000
    assert billed[never]["billed_ms"] is None
    assert billed[never]["billing_outcome"] == "non_billable_failure"


@pytest.mark.invariant("INV-COD-57")
def test_a_session_that_was_never_priced_is_not_billed(db, billing, session_factory):
    from src.api.entities_api.db.database import SessionLocal

    owner = secrets.token_hex(8)
    session_id = secrets.token_hex(16)
    with SessionLocal() as writer, writer.begin():
        writer.execute(
            SANDBOX_BILLING_SESSIONS.insert().values(
                session_id=session_id,
                owner_user_id=owner,
                run_id="run_a",
                attempt_id="att_a",
                max_seconds=60,
                seen_ms=50_000,
                terminal_status="pending",
                billing_outcome="pending",
                started_at_us=1,
                confirm_asks=0,
            )
        )
    with SessionLocal() as writer, writer.begin():
        row = SandboxBillingService.finalize(
            writer, session_id=session_id, elapsed_ms=50_000, opened=True
        )
    assert row["billing_outcome"] == "non_billable_failure"
    with SessionLocal() as writer, writer.begin():
        with pytest.raises(SandboxBillingConflict):
            SandboxBillingService.record_admission(
                writer, session_id=session_id, price_version=VERSION, max_seconds=60
            )


@pytest.mark.invariant("INV-COD-57")
def test_the_record_is_read_by_an_administrator_alone(db, make, billing):
    from src.api.entities_api.dependencies import get_api_key

    bundle = agent._admission_bundle(db, make)
    _, session_id = _open(bundle)
    admin = make.user(is_admin=True)
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    client = TestClient(app)

    def read(user, path=session_id):
        app.dependency_overrides[get_api_key] = lambda: principal(user.id)
        return client.get(f"/v1/sandbox-billing/{path}")

    assert read(bundle.owner).status_code == 403
    assert read(admin, "0" * 32).status_code == 404
    assert read(admin, "not-a-session").status_code == 422
    found = read(admin)
    assert found.status_code == 200
    assert found.json()["session_id"] == session_id
    assert found.json()["owner_user_id"] == bundle.owner.id
    assert not set(found.json()) & {"seen_ms", "confirmed_at_us", "asked_at_us"}


def _pending(session_factory, billing, db, make, bundle, *, age_us=0):
    _, session_id = _open(bundle)
    if age_us:
        with session_factory() as writer, writer.begin():
            writer.execute(
                SANDBOX_BILLING_SESSIONS.update()
                .where(SANDBOX_BILLING_SESSIONS.c.session_id == session_id)
                .values(started_at_us=SANDBOX_BILLING_SESSIONS.c.started_at_us - age_us)
            )
    return session_id


@pytest.mark.invariant("INV-COD-58")
def test_the_reconciliation_closes_only_what_the_sandbox_no_longer_runs(
    db, make, billing, session_factory
):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        close_ended_sessions,
    )

    bundle = agent._admission_bundle(db, make)
    old = 3 * 24 * 3600 * 10**6  # days old: age alone closes nothing
    live = _pending(session_factory, billing, db, make, bundle, age_us=old)
    ended = _pending(session_factory, billing, db, make, bundle, age_us=old)
    gone = _pending(session_factory, billing, db, make, bundle, age_us=old)
    opening = _pending(session_factory, billing, db, make, bundle, age_us=old)

    def entry(session_id, elapsed, *, closed=False, opened=True):
        return {
            "session_id": session_id,
            "elapsed_ms": elapsed,
            "closed": closed,
            "opened": opened,
        }

    listed = {
        live: entry(live, 40_000),
        ended: entry(ended, 30_000, closed=True),
        gone: entry(gone, 20_000),
        opening: entry(opening, 0, opened=False),
    }
    assert close_ended_sessions(session_factory, lambda: dict(listed)) == 1
    states = {r["session_id"]: r for r in _rows(session_factory)}
    assert states[ended]["billed_ms"] == 30_000
    assert states[live]["terminal_status"] == "pending"
    assert states[live]["seen_ms"] == 40_000
    assert states[opening]["terminal_status"] == "pending"

    # the service cannot be asked: nothing is closed
    assert close_ended_sessions(session_factory, lambda: None) == 0
    assert _rows(session_factory)[0]["terminal_status"] in ("pending", "completed")

    # it restarted and knows none of them: what was last seen is billed
    assert close_ended_sessions(session_factory, lambda: {}) == 3
    states = {r["session_id"]: r for r in _rows(session_factory)}
    assert states[live]["billed_ms"] == 40_000
    assert states[gone]["billed_ms"] == 20_000
    assert states[opening]["billing_outcome"] == "non_billable_failure"


@pytest.mark.invariant("INV-COD-58")
def test_the_sandbox_is_asked_after_the_rows_were_read(
    db, make, billing, session_factory
):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        close_ended_sessions,
    )

    bundle = agent._admission_bundle(db, make)
    first = _pending(session_factory, billing, db, make, bundle)

    def listed():
        # a session that is opened while the service answers is not among the rows
        _open(bundle)
        return {}

    assert close_ended_sessions(session_factory, listed) == 1
    states = {r["session_id"]: r["terminal_status"] for r in _rows(session_factory)}
    assert states.pop(first) == "failed"
    assert list(states.values()) == ["pending"]


@pytest.mark.invariant("INV-COD-58")
def test_an_unconfirmed_settlement_is_asked_again_less_often(
    db, make, billing, session_factory
):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        confirm_outcomes,
    )

    bundle = agent._admission_bundle(db, make)
    _, session_id = _open(bundle)
    time.sleep(0.02)
    billing.confirm_fails = True
    _close(session_id, elapsed_ms=10)
    assert billing.asked() == ["admit", "settle"]

    asyncio.run(confirm_outcomes(session_factory, billing))
    assert billing.asked() == ["admit", "settle"]  # not due yet
    with session_factory() as writer, writer.begin():
        writer.execute(
            SANDBOX_BILLING_SESSIONS.update().values(
                asked_at_us=SANDBOX_BILLING_SESSIONS.c.asked_at_us - 61 * 10**6
            )
        )
    billing.confirm_fails = False
    asyncio.run(confirm_outcomes(session_factory, billing))
    assert billing.asked() == ["admit", "settle", "settle"]
    (row,) = _rows(session_factory)
    assert row["confirmed_at_us"] is not None
    asyncio.run(confirm_outcomes(session_factory, billing))
    assert billing.asked() == ["admit", "settle", "settle"]


def _age(session_factory, session_id, seconds):
    with session_factory() as writer, writer.begin():
        writer.execute(
            SANDBOX_BILLING_SESSIONS.update()
            .where(SANDBOX_BILLING_SESSIONS.c.session_id == session_id)
            .values(
                started_at_us=SANDBOX_BILLING_SESSIONS.c.started_at_us
                - seconds * 10**6
            )
        )


@pytest.mark.invariant("INV-COD-58")
def test_an_operator_closes_a_session_only_after_its_held_time_and_on_their_word(
    db, make, billing, session_factory
):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        CloseRefused,
        close_by_hand,
        confirm_outcomes,
    )

    bundle = agent._admission_bundle(db, make)
    billing.granted = 600
    seen = _pending(session_factory, billing, db, make, bundle)
    never_seen = _pending(session_factory, billing, db, make, bundle)
    with session_factory() as writer, writer.begin():
        SandboxBillingService.mark_seen(writer, session_id=seen, elapsed_ms=40_000)

    for age in (0, 590):  # the hold's ten minutes have not passed
        _age(session_factory, seen, age)
        with pytest.raises(CloseRefused, match="has not passed"):
            close_by_hand(session_factory, seen, confirmed_stopped=True)
    _age(session_factory, seen, 20)

    row = close_by_hand(session_factory, seen, confirmed_stopped=False)
    assert (row["terminal_status"], row["seen_ms"]) == ("pending", 40_000)
    assert {r["terminal_status"] for r in _rows(session_factory)} == {"pending"}

    row = close_by_hand(session_factory, seen, confirmed_stopped=True)
    assert (row["billing_outcome"], row["billed_ms"]) == ("billable", 40_000)
    _age(session_factory, never_seen, 610)
    row = close_by_hand(session_factory, never_seen, confirmed_stopped=True)
    assert row["billing_outcome"] == "non_billable_failure"
    asyncio.run(confirm_outcomes(session_factory, billing))
    assert sorted(billing.asked()[2:]) == ["reject", "settle"]

    with pytest.raises(CloseRefused, match="closed already"):
        close_by_hand(session_factory, seen, confirmed_stopped=True)
    with pytest.raises(CloseRefused, match="no such session"):
        close_by_hand(session_factory, "f" * 32, confirmed_stopped=True)


@pytest.mark.invariant("INV-COD-58")
def test_the_operators_command_writes_nothing_without_the_confirmation(
    db, make, billing, session_factory, monkeypatch, capsys
):
    from src.api.entities_api.daemons import reconcile_sandbox_billing as daemon

    bundle = agent._admission_bundle(db, make)
    session_id = _pending(session_factory, billing, db, make, bundle)
    _age(session_factory, session_id, 14_401)

    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["reconcile_sandbox_billing", *arguments])
        daemon.main()
        return capsys.readouterr().out

    out = run("--close", session_id)
    assert out.startswith("pending:") and "--confirmed-stopped" in out
    assert _rows(session_factory)[0]["terminal_status"] == "pending"
    assert run("--close", session_id, "--confirmed-stopped").startswith("closed:")
    assert _rows(session_factory)[0]["terminal_status"] == "failed"
    for arguments, code in (
        (("--close", session_id), 1),  # it is closed already
        (("--close", "not-a-session"), 1),
        (("--confirmed-stopped",), 2),
    ):
        with pytest.raises(SystemExit) as refused:
            run(*arguments)
        assert refused.value.code == code


@pytest.mark.invariant("INV-COD-58")
@pytest.mark.parametrize(
    "reply",
    [
        (500, {}),
        (200, {"sessions": [{"session_id": "x"}]}),
        (200, {"sessions": [{"session_id": "a" * 32, "elapsed_ms": -1}]}),
        (
            200,
            {
                "sessions": [
                    {
                        "session_id": "a" * 32,
                        "elapsed_ms": -1,
                        "closed": False,
                        "opened": True,
                    }
                ]
            },
        ),
        (200, {"other": []}),
    ],
)
def test_an_answer_of_the_sandbox_that_is_not_the_agreed_one_closes_nothing(
    monkeypatch, reply
):
    from src.api.entities_api.daemons import reconcile_sandbox_billing as daemon

    status, body = reply
    monkeypatch.setattr(daemon.coding_tool, "sandbox_base_url", lambda: "http://s")
    monkeypatch.setattr(daemon, "key_for_sandbox", lambda: "k")
    real = httpx.Client

    def client(**kwargs):
        return real(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body))
        )

    monkeypatch.setattr(daemon.httpx, "Client", client)
    assert daemon.listed_sessions() is None


@pytest.mark.invariant("INV-COD-58")
def test_core_reads_the_list_with_the_sandbox_key(monkeypatch):
    from src.api.entities_api.daemons import reconcile_sandbox_billing as daemon

    seen = {}
    body = {
        "sessions": [
            {
                "session_id": "a" * 32,
                "elapsed_ms": 5,
                "closed": False,
                "opened": True,
            }
        ]
    }

    def handle(request):
        seen["url"], seen["key"] = str(request.url), request.headers["X-API-Key"]
        return httpx.Response(200, json=body)

    real = httpx.Client
    monkeypatch.setattr(daemon.coding_tool, "sandbox_base_url", lambda: "http://s")
    monkeypatch.setattr(daemon, "key_for_sandbox", lambda: "core-key")
    monkeypatch.setattr(
        daemon.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(handle)),
    )
    assert list(daemon.listed_sessions()) == ["a" * 32]
    assert seen == {"url": "http://s/ws/internal/coding/billing", "key": "core-key"}


# -- the bridge to the billing service -------------------------------------------------------


def _bridge_env(monkeypatch, tmp_path, **changes):
    secret = tmp_path / "secret"
    secret.write_text("b" * 64)
    values = {
        "SANDBOX_BILLING_TRANSPORT_ENABLED": "true",
        "SANDBOX_BILLING_BRIDGE_URL": "https://portal.invalid",
        "SANDBOX_BILLING_BRIDGE_SECRET_FILE": str(secret),
    }
    values.update(changes)
    for name in (
        "SANDBOX_BILLING_ALLOW_DEV_HTTP",
        "MANAGED_BILLING_BRIDGE_SECRET_FILE",
        "VECTOR_STORAGE_BRIDGE_SECRET_FILE",
        "PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE",
        "INTERNAL_TLS_CA_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return secret


@pytest.mark.invariant("INV-COD-56")
def test_the_bridge_has_its_own_secret_and_speaks_https(monkeypatch, tmp_path):
    _bridge_env(monkeypatch, tmp_path)
    assert SandboxBillingBridge.load().base_url == "https://portal.invalid"
    for url in (
        "http://portal.invalid",
        "https://user@portal.invalid",
        "https://portal.invalid/path",
        "ftp://portal.invalid",
    ):
        _bridge_env(monkeypatch, tmp_path, SANDBOX_BILLING_BRIDGE_URL=url)
        with pytest.raises(SandboxBillingUnavailable):
            SandboxBillingBridge.load()
    _bridge_env(
        monkeypatch,
        tmp_path,
        SANDBOX_BILLING_BRIDGE_URL="http://portal.invalid",
        SANDBOX_BILLING_ALLOW_DEV_HTTP="true",
    )
    assert SandboxBillingBridge.load()
    for other in (
        "MANAGED_BILLING_BRIDGE_SECRET_FILE",
        "VECTOR_STORAGE_BRIDGE_SECRET_FILE",
        "PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE",
    ):
        secret = _bridge_env(monkeypatch, tmp_path)
        monkeypatch.setenv(other, str(secret))
        with pytest.raises(SandboxBillingUnavailable):
            SandboxBillingBridge.load()


def _answering(monkeypatch, handle):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        bridge_module.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handle)),
    )


@pytest.mark.invariant("INV-COD-56")
def test_the_bridge_takes_only_the_agreed_answers(monkeypatch, tmp_path):
    _bridge_env(monkeypatch, tmp_path)
    bridge = SandboxBillingBridge.load()
    session_id = "c" * 32
    good = {
        "session_id": session_id,
        "price_version": VERSION,
        "reserved_nanos": "10",
        "max_seconds": 60,
    }
    answers: list = []
    sent: list = []

    def handle(request):
        sent.append((request.url.path, request.headers["Authorization"]))
        status, body = answers.pop(0)
        return httpx.Response(status, json=body)

    _answering(monkeypatch, handle)

    def admit():
        return asyncio.run(
            bridge.admit(
                core_user_id="user_a",
                session_id=session_id,
                run_id="run_a",
                max_seconds=60,
            )
        )

    answers.append((200, good))
    assert admit() == SandboxAdmissionReceipt(session_id, VERSION, 10, 60)
    assert sent[-1] == ("/internal/sandbox-billing/v1/admit", "Bearer " + "b" * 64)
    answers.append((402, {}))
    with pytest.raises(InsufficientSandboxCredit):
        admit()
    for wrong in (
        (500, good),
        (200, {**good, "session_id": "d" * 32}),
        (200, {**good, "max_seconds": 61}),
        (200, {**good, "max_seconds": 0}),
        (200, {**good, "reserved_nanos": "0"}),
        (200, {**good, "reserved_nanos": 10}),
        (200, {**good, "price_version": "tool-v1-" + "a" * 64}),
        (200, {**good, "extra": 1}),
    ):
        answers.append(wrong)
        with pytest.raises(SandboxBillingUnavailable):
            admit()
    answers.append((200, {"session_id": session_id, "charged_nanos": "0"}))
    assert asyncio.run(bridge.settle(core_user_id="u", session_id=session_id)) == 0
    answers.append((200, {"session_id": session_id, "state": "held"}))
    with pytest.raises(SandboxBillingUnavailable):
        asyncio.run(bridge.reject(core_user_id="u", session_id=session_id))
    answers.append((402, {}))
    with pytest.raises(SandboxBillingUnavailable):
        asyncio.run(bridge.settle(core_user_id="u", session_id=session_id))


@pytest.mark.invariant("INV-COD-56")
def test_the_settings_of_the_sandbox_bridge_are_in_every_example_file(code_root):
    names = set()
    for source in (code_root / "apps/core/src").rglob("*.py"):
        names |= set(re.findall(r'"(SANDBOX_BILLING_[A-Z_]+)"', source.read_text()))
    assert len(names) >= 4, names
    checked = []
    for example in (
        "packages/platform/projectdavid_platform/.env.example",
        "apps/core/.env.example",
        "apps/core/env.example",
    ):
        if not (code_root / example).is_file():
            continue  # a mutant copy carries the platform package's example only
        text = (code_root / example).read_text()
        missing = [name for name in names if f"# {name}=" not in text]
        assert not missing, (example, missing)
        checked.append(example)
    assert checked and checked[0].startswith("packages/platform/"), checked


# -- the sandbox service ---------------------------------------------------------------------


class _Core:
    """Core as the sandbox service asks it: the hold, and the reports of ends."""

    def __init__(self, runtime, *, granted=600, refuse=None, accept=True):
        self.runtime = runtime
        self.granted, self.refuse, self.accept = granted, refuse, accept
        self.held: list = []
        self.reports: list = []

    async def hold(self, session_id, run_id, attempt_id, lifetime_seconds):
        self.held.append((session_id, run_id, attempt_id, lifetime_seconds))
        self.launched_when_held = len(self.runtime.requests)
        if self.refuse is not None:
            raise self.refuse
        return self.granted

    async def report(self, session_id, elapsed_ms, opened):
        self.reports.append((session_id, elapsed_ms, opened))
        return self.accept


@pytest.fixture
def sandbox(tmp_path):
    """A coding service whose session time is billed through ``_Core``."""
    services: list = []
    start = tmp_path / "start"
    start.mkdir()
    loop = asyncio.new_event_loop()

    def build(**core):
        runtime = agent._StandInRuntime(tmp_path)
        stand_in = _Core(runtime, **core)
        session_time = SessionTime(stand_in.hold, stand_in.report)
        service = CodingService(
            settings=agent._settings(tmp_path / f"root{len(services)}"),
            environments={
                "standard": CodingEnvironment(
                    name="standard",
                    root="/",
                    workspace_path="/workspace",
                    python=agent.sys.executable,
                    shell="/bin/bash",
                    start_path=str(start),
                )
            },
            runtime=runtime,
            billing=session_time,
        )
        services.append(service)
        return service, stand_in

    build.run = loop.run_until_complete
    yield build
    for service in services:
        loop.run_until_complete(service.close_all())
    loop.close()


def _view(service, sandbox, admission):
    return sandbox.run(
        service.call(admission, "file_editor", agent._view(service, admission))
    )


@pytest.mark.invariant("INV-COD-56", "INV-COD-57")
def test_a_billed_session_starts_only_once_its_time_is_held(sandbox):
    service, core = sandbox()
    admission = agent._admission()

    result = _view(service, sandbox, admission)

    assert result["outcome"] != "refused"
    ((session_id, run_id, attempt_id, lifetime),) = core.held
    assert (run_id, attempt_id, lifetime) == ("run_a", "att_1", 14_400)
    assert core.launched_when_held == 0  # nothing ran before the hold
    (listed,) = service.billing.listing()
    assert (listed["session_id"], listed["opened"], listed["closed"]) == (
        session_id,
        True,
        False,
    )

    session = service.sessions[admission.key]
    sandbox.run(service.close(session, "run_ended"))
    sandbox.run(service.close(session, "run_ended"))
    ((reported, elapsed, opened),) = core.reports
    assert reported == session_id and opened and elapsed >= 0
    assert service.billing.listing() == []


@pytest.mark.invariant("INV-COD-56")
@pytest.mark.parametrize(
    "refuse,text",
    [(NoCredit(), TEXT_NO_CREDIT), (RuntimeError("down"), TEXT_BILLING_UNAVAILABLE)],
)
def test_without_a_hold_nothing_is_launched(sandbox, refuse, text):
    service, core = sandbox(refuse=refuse)
    admission = agent._admission()

    result = _view(service, sandbox, admission)

    assert result["text"] == text
    assert service.runtime.requests == [] and service.sessions == {}
    assert service.billing.listing() == []
    if isinstance(refuse, NoCredit):
        assert core.reports == []  # Core released it itself
    else:
        ((reported, elapsed, opened),) = core.reports
        assert (elapsed, opened) == (0, False)


@pytest.mark.invariant("INV-COD-56")
def test_where_sandbox_time_is_not_billed_nothing_is_kept(sandbox):
    service, core = sandbox(granted=None)
    admission = agent._admission()
    assert _view(service, sandbox, admission)["outcome"] != "refused"
    sandbox.run(service.close_all())
    assert core.reports == [] and service.billing.listing() == []


@pytest.mark.invariant("INV-COD-57")
def test_a_session_that_does_not_come_up_is_reported_as_never_started(
    sandbox, monkeypatch
):
    service, core = sandbox()

    async def fail(request):
        raise OSError("no room")

    monkeypatch.setattr(service.runtime, "launch_session", fail)
    result = _view(service, sandbox, agent._admission())

    assert result["outcome"] == "failed"
    ((_, elapsed, opened),) = core.reports
    assert (elapsed, opened) == (0, False)
    assert service.billing.listing() == []


@pytest.mark.invariant("INV-COD-57")
def test_a_session_that_is_closed_while_it_opens_is_still_reported(sandbox):
    service, core = sandbox()

    async def close_at_once(kind, session, details):
        if kind == "coding_session_opened":
            await service.close(session, "limit")

    service.events = close_at_once
    _view(service, sandbox, agent._admission())

    ((_, elapsed, opened),) = core.reports
    assert opened and elapsed >= 0
    assert service.billing.listing() == []


@pytest.mark.invariant("INV-COD-57")
def test_a_session_whose_teardown_fails_is_still_reported(sandbox, monkeypatch):
    service, core = sandbox()
    admission = agent._admission()
    _view(service, sandbox, admission)
    session = service.sessions[admission.key]

    async def broken(egress_id):
        raise OSError("the egress proxy is gone")

    monkeypatch.setattr(service, "_close_network", broken)
    with pytest.raises(OSError):
        sandbox.run(service.close(session, "run_ended"))

    ((_, elapsed, opened),) = core.reports
    assert opened and elapsed >= 0
    assert service.billing.listing() == []


@pytest.mark.invariant("INV-COD-57")
def test_a_billed_session_closes_when_the_time_that_is_held_runs_out(sandbox):
    service, core = sandbox(granted=60)
    admission = agent._admission()
    _view(service, sandbox, admission)
    session = service.sessions[admission.key]

    sandbox.run(service.sweep(now=session.opened_at + 59))
    assert session.closed_reason is None
    sandbox.run(service.sweep(now=session.opened_at + 61))
    assert session.closed_reason == "lifetime"
    assert len(core.reports) == 1


@pytest.mark.invariant("INV-COD-58")
def test_a_report_that_core_did_not_take_is_listed_and_sent_again(sandbox):
    service, core = sandbox(accept=False)
    admission = agent._admission()
    _view(service, sandbox, admission)
    sandbox.run(service.close_all())

    (listed,) = service.billing.listing()
    assert listed["closed"] and listed["opened"]
    elapsed = listed["elapsed_ms"]
    time.sleep(0.02)
    assert service.billing.listing()[0]["elapsed_ms"] == elapsed  # it stopped counting

    core.accept = True
    sandbox.run(service.sweep())
    assert service.billing.listing() == []
    assert [report[1] for report in core.reports] == [elapsed, elapsed]


@pytest.mark.invariant("INV-COD-58")
def test_a_report_that_stays_refused_is_given_up_after_a_day():
    clock = [1_000.0]

    async def hold(*_):
        return 60

    async def report(*_):
        return False

    async def play():
        sessions = SessionTime(hold, report, clock=lambda: clock[0])
        entry = await sessions.hold("run_a", "att_1", 60)
        sessions.started(entry)
        await sessions.end(entry)
        clock[0] += KEEP_SECONDS - 1
        await sessions.retry()
        kept = len(sessions.listing())
        clock[0] += 2
        await sessions.retry()
        return kept, sessions.listing()

    assert asyncio.run(play()) == (1, [])


@pytest.mark.invariant("INV-COD-58")
def test_the_list_needs_the_key_of_core(monkeypatch):
    from sandbox.routers import coding as routes
    from sandbox.services.coding import installed

    class _Listing:
        def listing(self):
            return [
                {
                    "session_id": "a" * 32,
                    "elapsed_ms": 1,
                    "closed": False,
                    "opened": True,
                }
            ]

    async def from_the_api(presented):
        return presented == "core-key"

    monkeypatch.setattr(routes, "from_the_api", from_the_api)
    monkeypatch.setitem(
        installed.state, "service", type("S", (), {"billing": _Listing()})()
    )
    with pytest.raises(HTTPException) as refused:
        asyncio.run(routes.billed_sessions("someone-else"))
    assert refused.value.status_code == 403
    assert len(asyncio.run(routes.billed_sessions("core-key"))["sessions"]) == 1


@pytest.mark.invariant("INV-COD-56")
def test_the_sandbox_reads_cores_answers(monkeypatch):
    import contextlib

    answers: list = []

    class Client:
        async def post(self, path, **kwargs):
            status, body = answers.pop(0)
            return httpx.Response(status, json=body)

    @contextlib.asynccontextmanager
    async def connection():
        yield Client()

    monkeypatch.setattr(core_artifacts, "_connection", connection)

    def hold(status, body=None):
        answers.append((status, body or {}))
        return asyncio.run(core_artifacts.hold_session_time("s", "r", "a", 60))

    assert hold(200, {"billed": False}) is None
    assert hold(200, {"billed": True, "max_seconds": 30}) == 30
    assert hold(404, {"detail": "Not Found"}) is None  # a Core that bills nothing
    with pytest.raises(NoCredit):
        hold(402)
    for status, body in (
        (409, {}),
        (503, {}),
        (200, {"billed": True}),
        (200, {"billed": True, "max_seconds": 0}),
        (200, {"billed": True, "max_seconds": "60"}),
        (200, {}),
    ):
        with pytest.raises(BillingUnavailable):
            hold(status, body)

    def report(status):
        answers.append((status, {}))
        return asyncio.run(core_artifacts.report_session_time("s", 1, True))

    assert report(200) and report(404)
    assert not report(500) and not report(403)


@pytest.mark.invariant("INV-COD-58")
def test_a_listed_record_is_what_the_daemon_reads(sandbox):
    from src.api.entities_api.daemons.reconcile_sandbox_billing import (
        SESSION_ID_PATTERN,
    )

    service, _ = sandbox()
    _view(service, sandbox, agent._admission())
    (entry,) = json.loads(json.dumps(service.billing.listing()))
    assert SESSION_ID_PATTERN.fullmatch(entry["session_id"])
    assert set(entry) == {"session_id", "elapsed_ms", "closed", "opened"}
