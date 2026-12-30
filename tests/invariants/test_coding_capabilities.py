"""Coding agent context, what a deployment offers one owner and what an account's erasure does to
its coding Runs (specs/016-coding-agent, tasks T085 and T086): INV-COD-32 and INV-COD-34.

* ``GET /v1/coding/capabilities`` tells the caller which parts of the coding tool the operator
  has switched on for them and within which limits. Each answer is proved against the rule that
  would refuse the declaration it offers (``coding_tool.declaration_refusal``, the real one), so
  the route cannot say yes where Core says no; the limits are proved against the sandbox
  service's own reading of the same settings.
* The quarantine of an account that is erased cancels the account's coding Runs that have not
  ended, through the real Run service, and leaves every other Run as it was.

Every secret here is a canary made up for the test; none is a credential.
"""

from __future__ import annotations

import importlib
import json
import logging
import os

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from invariant_support import app_routes, principal
from projectdavid_orm.projectdavid_orm.models import Credential
from src.api.entities_api.egress import credentials as wire_rules
from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.outbound.hosts import DEFAULT_HOSTS
from src.api.entities_api.services import (
    account_erasure,
    coding_capabilities,
    coding_credentials,
    coding_explore,
    coding_git,
    coding_tool,
    coding_workspaces,
)

BODY_CANARY = "key-canary-7f3a91c2"
# The markers of a private key file are put together here so that no line of this file is one
# (the repository's hook that looks for private keys would refuse it).
PEM_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
PEM_END = "-----END " + "PRIVATE KEY-----"
CLIENT_CANARY = "client-canary-4d2e08b5"
ADMIN_CANARY = "admin-canary-90b1c6e7"
ADDRESS_CANARY = "sandbox-canary.internal"
AUTHOR_CANARY = "author-canary@example.invalid"
PRIVATE_HOST = "pypi.private-canary.example"
PRIVATE_NETWORK = "10.20.30.0/24"
APP_SLUG = "pd-capabilities-test"

#: Every setting that the answer reads, so that no one of them leaks in from the environment.
OPERATOR = (
    "SANDBOX_SERVER_URL",
    "ADMIN_API_KEY",
    "CODING_ENVIRONMENTS",
    "CODING_EGRESS_ENABLED",
    "CODING_EGRESS_OWNERS",
    "CODING_EGRESS_DENIED_OWNERS",
    "CODING_EGRESS_DEFAULT_HOSTS",
    "CODING_EGRESS_DENIED_HOSTS",
    "CODING_EGRESS_MAX_OWNER_HOSTS",
    "CODING_EGRESS_PRIVATE_ORIGINS",
    "CODING_EGRESS_CREDENTIALS",
    "CODING_GIT_ENABLED",
    "CODING_GIT_OWNERS",
    "CODING_GIT_DENIED_OWNERS",
    "CODING_GIT_BRANCH_PREFIX",
    "CODING_GIT_AUTHOR_NAME",
    "CODING_GIT_AUTHOR_EMAIL",
    "CODING_GIT_GITHUB_URL",
    "CODING_GIT_GITHUB_APP_ID",
    "CODING_GIT_GITHUB_APP_SLUG",
    "CODING_GIT_GITHUB_CLIENT_ID",
    "CODING_GIT_GITHUB_PRIVATE_KEY_FILE",
    "CODING_GIT_GITHUB_CLIENT_SECRET_FILE",
    "CODING_EXPLORERS",
    "CODING_EXPLORER_SECONDS",
    "CODING_APPROVAL_SECONDS",
    "CODING_SESSIONS_PER_OWNER",
    "CODING_SESSIONS_TOTAL",
    "CODING_WORKSPACES_PER_OWNER",
    "CODING_WORKSPACE_BYTES",
    "CODING_WORKSPACE_RETENTION_SECONDS",
    "CODING_SESSION_LIFETIME_SECONDS",
)


@pytest.fixture
def operator(monkeypatch, tmp_path):
    """The operator's settings, all unset; ``operator(NAME=value)`` sets some (``None`` removes
    one). ``operator.git()`` sets what git needs (the key and secret are files of canaries)."""
    for name in OPERATOR:
        monkeypatch.delenv(name, raising=False)

    def apply(**changes):
        for name, value in changes.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)

    def git(**changes):
        key_file, secret_file = tmp_path / "app-key.pem", tmp_path / "client-secret"
        key_file.write_text(f"{PEM_BEGIN}\n{BODY_CANARY}\n{PEM_END}\n")
        secret_file.write_text(CLIENT_CANARY + "\n")
        apply(
            CODING_GIT_ENABLED="true",
            CODING_GIT_OWNERS="*",
            CODING_GIT_GITHUB_APP_ID="424242",
            CODING_GIT_GITHUB_APP_SLUG=APP_SLUG,
            CODING_GIT_GITHUB_CLIENT_ID="Iv1.capabilitiestest",
            CODING_GIT_GITHUB_PRIVATE_KEY_FILE=str(key_file),
            CODING_GIT_GITHUB_CLIENT_SECRET_FILE=str(secret_file),
            CODING_GIT_AUTHOR_NAME="Coding agent",
            CODING_GIT_AUTHOR_EMAIL=AUTHOR_CANARY,
        )
        apply(**changes)

    apply.git = git
    return apply


class Routes:
    """The route in an application of its own, with the key of whoever calls."""

    def __init__(self, session_factory):
        from src.api.entities_api.dependencies import get_api_key, get_db
        from src.api.entities_api.routers.coding_capabilities_router import router

        self.caller = None
        app = FastAPI()
        app.include_router(router, prefix="/v1")

        def sessions():
            session = session_factory()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = sessions
        app.dependency_overrides[get_api_key] = lambda: principal(self.caller)
        self.http = TestClient(app, raise_server_exceptions=False)

    def read(self, user):
        self.caller = user.id
        return self.http.get("/v1/coding/capabilities")


@pytest.fixture
def routes(session_factory):
    return Routes(session_factory)


def _environ() -> dict:
    return dict(os.environ)


def _refusal(owner_id, **fields):
    """The fixed text that refuses a declaration of the owner's, or None: the real rules."""
    entry = {"type": "coding", "mode": "build", **fields}
    return coding_tool.declaration_refusal(
        [entry], agent_mode="autonomous", environ=_environ(), owner_id=owner_id
    )


def _agrees(caps: dict, owner_id: str) -> None:
    """Each yes of an answer is a declaration that the rules accept, each no one that they
    refuse, and each number is the bound at which they refuse."""
    network = caps["network"]
    assert network["enabled"] is (_refusal(owner_id, network="allowlist") is None)
    if network["enabled"]:
        added = [f"host{index}.example.net" for index in range(network["max_hosts"] + 1)]
        here = _refusal(owner_id, network="allowlist", allowed_hosts=added[:-1])
        assert here is None
        over = _refusal(owner_id, network="allowlist", allowed_hosts=added)
        assert over == coding_tool.TEXT_HOST_COUNT
    else:
        assert network["max_hosts"] == 0
    credentials = network["credentials"]
    named = list(DEFAULT_HOSTS)
    assert credentials["enabled"] is (
        _refusal(owner_id, network="allowlist", credentials=named[:1]) is None
    )
    if credentials["enabled"]:
        per = credentials["per_agent"]
        assert per == wire_rules.MAX_DECLARED and per < len(named)
        ok = _refusal(owner_id, network="allowlist", credentials=named[:per])
        assert ok is None
        over = _refusal(owner_id, network="allowlist", credentials=named[: per + 1])
        assert over == egress_policy.TEXT_CREDENTIAL_COUNT
    else:
        assert credentials["max"] == 0 and credentials["per_agent"] == 0
    git = caps["git"]
    assert git["enabled"] is (_refusal(owner_id, git="fetch") is None)
    assert (git["host"] is not None) is git["enabled"]
    explorers = caps["explorers"]
    assert explorers["enabled"] is (_refusal(owner_id, explore=True) is None)
    assert explorers["max"] == coding_explore.explorers(_environ())
    # the time an explorer has is the one that the engine gives it
    assert explorers["seconds"] == coding_explore.explorer_seconds(_environ()) > 0
    for mode in ("plan", "build", "approve", "admin"):
        assert (mode in caps["modes"]) is (_refusal(owner_id, mode=mode) is None)
    for name in (*caps["environments"], "no-such-environment"):
        listed = name in caps["environments"]
        assert listed is (_refusal(owner_id, environment=name) is None)


# --- INV-COD-32: what the deployment offers the caller ---------------------------------------------

#: The operator's settings of each case, as functions of the two owners' ids.
CASES = {
    "everything off, as shipped": lambda a, b: {},
    "network on for every owner, no credentials": lambda a, b: {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
    },
    "network and credentials on, few hosts": lambda a, b: {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_CREDENTIALS": "4",
        "CODING_EGRESS_MAX_OWNER_HOSTS": "5",
    },
    "network for the first owner only": lambda a, b: {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": a,
        "CODING_EGRESS_CREDENTIALS": "3",
    },
    "network for every owner but the second": lambda a, b: {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_DENIED_OWNERS": b,
        "CODING_EGRESS_CREDENTIALS": "3",
    },
    "switch off, owners and credentials set": lambda a, b: {
        "CODING_EGRESS_ENABLED": "false",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_CREDENTIALS": "3",
    },
    "no host for an owner to add": lambda a, b: {
        "CODING_EGRESS_ENABLED": "true",
        "CODING_EGRESS_OWNERS": "*",
        "CODING_EGRESS_MAX_OWNER_HOSTS": "0",
        "CODING_EGRESS_CREDENTIALS": "2",
    },
    "git for every owner": lambda a, b: {"__git__": {"CODING_GIT_OWNERS": "*"}},
    "git for the second owner only": lambda a, b: {"__git__": {"CODING_GIT_OWNERS": b}},
    "git for every owner but the first": lambda a, b: {
        "__git__": {"CODING_GIT_OWNERS": "*", "CODING_GIT_DENIED_OWNERS": a}
    },
    "git switched on for nobody": lambda a, b: {"__git__": {"CODING_GIT_OWNERS": None}},
    "explorers off": lambda a, b: {"CODING_EXPLORERS": "0"},
    "explorers held at eight": lambda a, b: {"CODING_EXPLORERS": "99"},
    "two environments": lambda a, b: {
        "CODING_ENVIRONMENTS": json.dumps(
            {
                "standard": {"root": "/opt/a", "workspace_path": "/workspace"},
                "heavy": {"root": "/opt/b", "workspace_path": "/workspace"},
            }
        )
    },
}


@pytest.mark.invariant("INV-COD-32")
@pytest.mark.parametrize("case", sorted(CASES))
def test_the_capabilities_say_yes_exactly_where_a_declaration_is_accepted(
    case, db, make, operator, routes
):
    first, second = make.user(), make.user()
    settings = CASES[case](first.id, second.id)
    git = settings.pop("__git__", None)
    operator(**settings)
    if git is not None:
        operator.git(**git)
    for owner in (first, second):
        answer = routes.read(owner)
        assert answer.status_code == 200, answer.text
        _agrees(answer.json(), owner.id)
        # the route gives what the service computes: no field is lost on the way out
        db.expire_all()
        assert answer.json() == coding_capabilities.capabilities(db, owner.id)


@pytest.mark.invariant("INV-COD-32")
def test_the_capabilities_are_the_callers_own_and_count_only_their_credentials(
    db, make, operator, routes
):
    mine, theirs, nobody = make.user(), make.user(), make.user()
    operator(
        CODING_EGRESS_ENABLED="true",
        CODING_EGRESS_OWNERS=f"{mine.id},{theirs.id}",
        CODING_EGRESS_CREDENTIALS="5",
    )
    for owner, count in ((mine, 2), (theirs, 1)):
        for index in range(count):
            db.add(
                Credential(
                    id=f"ncr_{owner.id}_{index}",
                    owner_id=owner.id,
                    kind=coding_credentials.KIND,
                    encrypted_payload="not a ciphertext: the count never reads one",
                )
            )
    # a credential of another kind is not a network credential
    db.add(
        Credential(
            id="other_kind",
            owner_id=mine.id,
            kind="mcp",
            encrypted_payload="not a ciphertext",
        )
    )
    db.commit()
    used = {
        owner.id: routes.read(owner).json()["network"]["credentials"]["used"]
        for owner in (mine, theirs, nobody)
    }
    assert used == {mine.id: 2, theirs.id: 1, nobody.id: 0}
    assert routes.read(nobody).json()["network"]["enabled"] is False
    assert routes.read(mine).json()["network"]["enabled"] is True
    # a limit lowered below what the owner holds shows that they hold more than the limit
    operator(CODING_EGRESS_CREDENTIALS="1")
    shown = routes.read(mine).json()["network"]["credentials"]
    assert (shown["max"], shown["used"]) == (1, 2)


@pytest.mark.invariant("INV-COD-32")
def test_the_capabilities_hold_no_secret_and_no_address_of_the_operators(
    db, make, operator, routes, caplog
):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    operator.git()
    operator(
        SANDBOX_SERVER_URL=f"http://{ADDRESS_CANARY}:8000",
        ADMIN_API_KEY=ADMIN_CANARY,
        CODING_EGRESS_ENABLED="true",
        CODING_EGRESS_OWNERS="*",
        CODING_EGRESS_CREDENTIALS="3",
        CODING_EGRESS_PRIVATE_ORIGINS=json.dumps(
            {f"https://{PRIVATE_HOST}": [PRIVATE_NETWORK]}
        ),
    )
    answer = routes.read(owner)
    assert answer.status_code == 200
    body = answer.text
    for canary in (
        BODY_CANARY,
        CLIENT_CANARY,
        ADMIN_CANARY,
        ADDRESS_CANARY,
        AUTHOR_CANARY,
        PRIVATE_HOST,
        PRIVATE_NETWORK,
        "424242",
        "Iv1.capabilitiestest",
        owner.id,
    ):
        assert canary not in body, canary
    assert not [r for r in caplog.records if BODY_CANARY in r.getMessage()]
    caps = answer.json()
    assert caps["available"] is True
    assert caps["git"] == {
        "enabled": True,
        "host": "github.com",
        "install_url": f"https://github.com/apps/{APP_SLUG}/installations/new",
    }
    # every field is always there, so that a client never guesses
    assert set(caps) == {
        "available",
        "modes",
        "environments",
        "network",
        "git",
        "explorers",
        "limits",
    }
    assert set(caps["limits"]) == {
        "sessions_per_owner",
        "sessions_total",
        "workspaces_per_owner",
        "workspace_bytes",
        "retention_seconds",
        "lifetime_seconds",
        "approval_seconds",
    }


@pytest.mark.invariant("INV-COD-32")
def test_the_install_address_is_githubs_own_and_only_where_git_is_on(
    db, make, operator, routes
):
    from src.api.entities_api.gitproxy.host import GitHost
    from src.api.entities_api.services.github_app import App

    def config(host, slug=APP_SLUG):
        app = App(
            app_id="1",
            client_id="Iv1.x",
            slug=slug,
            private_key="k",
            client_secret="s",
            host=host,
        )
        return coding_git.GitConfig(enabled=True, every_owner=True, app=app, host=host)

    github = coding_git.GITHUB_COM
    assert (
        coding_capabilities.install_url(config(github))
        == f"https://github.com/apps/{APP_SLUG}/installations/new"
    )
    server = GitHost(host="ghe.example.net", api_host="ghe.example.net", api_prefix="/api/v3")
    residency = GitHost(host="acme.ghe.com", api_host="api.acme.ghe.com")
    assert coding_capabilities.install_url(config(server)) is None
    assert coding_capabilities.install_url(config(residency)) is None
    assert coding_capabilities.install_url(coding_git.OFF) is None
    # git off for the owner: no host and no address, whatever the app is
    owner = make.user()
    operator.git(CODING_GIT_OWNERS=None)
    git = routes.read(owner).json()["git"]
    assert git == {"enabled": False, "host": None, "install_url": None}


@pytest.mark.invariant("INV-COD-32")
def test_the_limits_are_those_that_the_sandbox_reads_with_the_same_names_and_defaults(
    db, make
):
    from sandbox.services.coding.settings import DEFAULTS, coding_settings_from_env

    owner = make.user()
    assert coding_capabilities.DEFAULT_SESSIONS_PER_OWNER == DEFAULTS.sessions_per_owner
    assert coding_capabilities.DEFAULT_SESSIONS_TOTAL == DEFAULTS.sessions_total
    assert (
        coding_capabilities.DEFAULT_WORKSPACES_PER_OWNER
        == DEFAULTS.workspaces_per_owner
    )
    assert coding_capabilities.DEFAULT_RETENTION_SECONDS == DEFAULTS.retention_seconds
    assert coding_capabilities.DEFAULT_LIFETIME_SECONDS == DEFAULTS.lifetime_seconds
    assert coding_workspaces.DEFAULT_WORKSPACE_BYTES == DEFAULTS.workspace_bytes
    settings = {
        "CODING_SESSIONS_PER_OWNER": "3",
        "CODING_SESSIONS_TOTAL": "5",
        "CODING_WORKSPACES_PER_OWNER": "7",
        "CODING_WORKSPACE_BYTES": "123456789",
        "CODING_WORKSPACE_RETENTION_SECONDS": "7200",
        "CODING_SESSION_LIFETIME_SECONDS": "1800",
    }
    for environ in ({}, settings, {"CODING_SESSIONS_TOTAL": "1"}):
        read = coding_settings_from_env(environ)
        limits = coding_capabilities.capabilities(db, owner.id, environ)["limits"]
        assert limits["sessions_per_owner"] == read.sessions_per_owner
        assert limits["sessions_total"] == read.sessions_total
        assert limits["workspaces_per_owner"] == read.workspaces_per_owner
        assert limits["workspace_bytes"] == read.workspace_bytes
        assert limits["retention_seconds"] == read.retention_seconds
        assert limits["lifetime_seconds"] == read.lifetime_seconds
    # a setting that is no positive whole number: the sandbox service refuses to start with it
    # (and names it), so no session runs on it; here it shows as the default, never as itself
    from sandbox.services.coding.settings import CodingConfigError

    defaults = coding_capabilities.capabilities(db, owner.id, {})["limits"]
    for name, value in (
        ("CODING_SESSIONS_PER_OWNER", "two"),
        ("CODING_SESSIONS_TOTAL", "0"),
        ("CODING_WORKSPACES_PER_OWNER", "-3"),
        ("CODING_WORKSPACE_BYTES", "0"),
        ("CODING_WORKSPACE_RETENTION_SECONDS", "0"),
        ("CODING_SESSION_LIFETIME_SECONDS", "1.5"),
    ):
        with pytest.raises(CodingConfigError):
            coding_settings_from_env({name: value})
        shown = coding_capabilities.capabilities(db, owner.id, {name: value})["limits"]
        assert shown == defaults, (name, value)
    # the approval wait is held between its bounds, as the engine holds it
    for raw, seconds in (("30", 30), ("1", 10), ("99999", 3600), ("x", 600), (None, 600)):
        environ = {} if raw is None else {"CODING_APPROVAL_SECONDS": raw}
        limits = coding_capabilities.capabilities(db, owner.id, environ)["limits"]
        assert limits["approval_seconds"] == seconds


@pytest.mark.invariant("INV-COD-32")
@pytest.mark.parametrize(
    "address, key, available",
    [
        (None, None, False),
        ("http://sandbox:8000", None, False),
        (None, "service-key", False),
        ("http://sandbox:8000", "service-key", True),
    ],
)
def test_coding_is_available_where_a_call_can_reach_a_sandbox_and_not_otherwise(
    address, key, available, db, make, operator, routes
):
    operator(SANDBOX_SERVER_URL=address, ADMIN_API_KEY=key)
    assert routes.read(make.user()).json()["available"] is available
    assert coding_workspaces.configured() is available
    # the same condition refuses every call of the workspace client
    if available:
        coding_workspaces._endpoint("status")
    else:
        with pytest.raises(coding_workspaces.WorkspaceFailure) as refused:
            coding_workspaces._endpoint("status")
        assert refused.value.status_code == 503


@pytest.mark.invariant("INV-COD-32")
def test_the_route_is_the_callers_alone_and_a_request_without_a_key_gets_nothing(
    db, make, operator, session_factory
):
    from src.api.entities_api.dependencies import get_api_key, get_db
    from src.api.entities_api.routers.coding_capabilities_router import router

    (route,) = [r for r in router.routes if r.path.endswith("/coding/capabilities")]
    assert route.methods == {"GET"}
    assert get_api_key in [item.call for item in route.dependant.dependencies]

    app = FastAPI()
    app.include_router(router, prefix="/v1")

    def sessions():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = sessions
    http = TestClient(app, raise_server_exceptions=False)
    refused = http.get("/v1/coding/capabilities")
    assert refused.status_code in (401, 403, 422)
    assert "available" not in refused.text
    wrong = http.get("/v1/coding/capabilities", headers={"X-API-Key": "not-a-key"})
    assert wrong.status_code in (401, 403)
    assert "available" not in wrong.text
    # the application itself mounts it under the public prefix, behind the real authentication
    real = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    mounted = {
        (method, route.path)
        for route in app_routes(real)
        for method in getattr(route, "methods", None) or ()
    }
    assert ("GET", "/v1/coding/capabilities") in mounted
    anonymous = TestClient(real, raise_server_exceptions=False)
    unauthenticated = anonymous.get("/v1/coding/capabilities")
    assert unauthenticated.status_code == 401
    assert "available" not in unauthenticated.text


# --- INV-COD-34: erasure cancels the account's coding Runs --------------------------------------


class _Closes:
    """Core's asks to the sandbox to close a Run's sessions, once an ending has committed."""

    def __init__(self):
        self.asked: list = []

    def __call__(self, run_id, reason, attempt_id):
        self.asked.append((run_id, reason))


@pytest.fixture
def closes(monkeypatch):
    recorded = _Closes()
    monkeypatch.setattr(coding_tool, "_post_close", recorded)
    return recorded


def _run(db, make, owner, status, *, declared=True, agent_mode="autonomous"):
    thread, assistant = make.thread(owner), make.assistant(owner)
    run = make.run(owner, thread, assistant, status=status, agent_mode=agent_mode)
    if declared:
        run.tools = [{"type": "coding", "mode": "build"}]
        db.commit()
    return run.id


def _status(db, run_id):
    from projectdavid_orm import Run

    db.expire_all()
    return str(getattr(db.get(Run, run_id).status, "value", None))


def _spy_on_cancel(monkeypatch) -> list:
    """The Run service's cancel as it is, recording each ask as (Run id, the owner asked for)."""
    from src.api.entities_api.services.runs_service import RunService

    asked: list = []
    real = RunService.cancel_run

    def cancel(self, run_id, *, user_id):
        asked.append((run_id, user_id))
        return real(self, run_id, user_id=user_id)

    monkeypatch.setattr(RunService, "cancel_run", cancel)
    return asked


@pytest.mark.invariant("INV-COD-34")
def test_an_accounts_quarantine_cancels_its_coding_runs_that_have_not_ended(
    db, make, closes, monkeypatch
):
    owner, other = make.user(), make.user()
    working = _run(db, make, owner, "in_progress")
    queued = _run(db, make, owner, "queued")
    waiting = _run(db, make, owner, "action_required")
    finished = _run(db, make, owner, "completed")
    plain = _run(db, make, owner, "in_progress", declared=False)
    chat = _run(db, make, owner, "in_progress", agent_mode=None)
    theirs = _run(db, make, other, "in_progress")
    monkeypatch.setattr(account_erasure, "close_owner_later", lambda user_id: None)
    monkeypatch.setattr(account_erasure, "forget_owner_later", lambda user_id: None)
    asked = _spy_on_cancel(monkeypatch)

    assert account_erasure.begin_erasure(owner.id) == account_erasure.PENDING

    assert [_status(db, run_id) for run_id in (working, queued, waiting)] == [
        "cancelled"
    ] * 3
    # the Run service is asked only for these Runs, for their owner: not for an ended Run, a Run
    # that is not a coding one, or a Run of another account, which its own checks would refuse
    assert sorted(asked) == sorted((run_id, owner.id) for run_id in (working, queued, waiting))
    # nothing else changes: an ended Run, a Run of the account that does not declare the tool
    # or is not in Agent Mode, and every Run of another account
    assert _status(db, finished) == "completed"
    assert _status(db, plain) == "in_progress"
    assert _status(db, chat) == "in_progress"
    assert _status(db, theirs) == "in_progress"
    # each cancelled Run's sessions are closed once its ending committed (PI-16)
    assert sorted(closes.asked) == sorted(
        (run_id, "cancelled") for run_id in (working, queued, waiting)
    )
    # a second quarantine finds nothing to cancel and changes nothing
    closes.asked.clear()
    assert account_erasure.begin_erasure(owner.id) == account_erasure.PENDING
    assert closes.asked == [] and _status(db, theirs) == "in_progress"


@pytest.mark.invariant("INV-COD-34")
def test_erasure_no_longer_waits_hours_for_a_coding_run_but_still_waits_for_other_runs(
    db, make, erase, closes
):
    coder, writer = make.user(), make.user()
    _run(db, make, coder, "in_progress")
    _run(db, make, writer, "in_progress", declared=False)
    # a coding Run that is working does not hold the erasure up
    assert erase(coder.id) == (204, None)
    # an ordinary Run that is working still does, as it did before
    status, text = erase(writer.id)
    assert status == 409 and "pending resource reconciliation" in text


@pytest.mark.invariant("INV-COD-34")
def test_a_coding_run_that_cannot_be_cancelled_does_not_stop_the_quarantine_or_the_others(
    db, make, closes, monkeypatch, caplog
):
    from src.api.entities_api.services.runs_service import RunService

    caplog.set_level(logging.DEBUG)
    owner = make.user()
    broken = _run(db, make, owner, "in_progress")
    gone = _run(db, make, owner, "in_progress")
    fine = _run(db, make, owner, "in_progress")
    monkeypatch.setattr(account_erasure, "close_owner_later", lambda user_id: None)
    monkeypatch.setattr(account_erasure, "forget_owner_later", lambda user_id: None)
    real = RunService.cancel_run

    def cancel(self, run_id, *, user_id):
        if run_id == broken:
            raise RuntimeError("canary-cancel-failure-5a1c")
        if run_id == gone:
            raise HTTPException(status_code=400, detail="Run is already finished")
        return real(self, run_id, user_id=user_id)

    monkeypatch.setattr(RunService, "cancel_run", cancel)
    assert account_erasure.begin_erasure(owner.id) == account_erasure.PENDING
    assert _status(db, fine) == "cancelled"
    assert _status(db, broken) == "in_progress" and _status(db, gone) == "in_progress"
    # the failure is logged without its text, and the account's keys are revoked all the same
    assert "canary-cancel-failure-5a1c" not in caplog.text
    # one line, for the Run that failed: a Run that ended meanwhile is not a failure
    assert caplog.text.count("was not cancelled") == 1
    # the next attempt tries the Run again
    monkeypatch.setattr(RunService, "cancel_run", real)
    assert set(account_erasure.cancel_coding_runs(owner.id)) == {broken, gone}
    assert _status(db, broken) == "cancelled" and _status(db, gone) == "cancelled"


@pytest.mark.invariant("INV-COD-34")
def test_a_failure_to_list_the_coding_runs_does_not_stop_the_quarantine(
    db, make, closes, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    working = _run(db, make, owner, "in_progress")
    monkeypatch.setattr(account_erasure, "close_owner_later", lambda user_id: None)
    monkeypatch.setattr(account_erasure, "forget_owner_later", lambda user_id: None)
    real = coding_tool.run_declaration

    def explode(run):
        raise RuntimeError("canary-listing-failure-83be")

    monkeypatch.setattr(coding_tool, "run_declaration", explode)
    # the quarantine has committed by then and goes on: the Run is left for the next attempt
    assert account_erasure.begin_erasure(owner.id) == account_erasure.PENDING
    assert _status(db, working) == "in_progress"
    assert "canary-listing-failure-83be" not in caplog.text
    assert caplog.text.count("could not be listed") == 1
    monkeypatch.setattr(coding_tool, "run_declaration", real)
    assert account_erasure.begin_erasure(owner.id) == account_erasure.PENDING
    assert _status(db, working) == "cancelled"


@pytest.mark.invariant("INV-COD-34")
def test_the_cancel_is_made_for_the_owner_through_the_run_service_and_returns_what_it_cancelled(
    db, make, closes, monkeypatch
):
    owner, other = make.user(), make.user()
    mine = _run(db, make, owner, "in_progress")
    theirs = _run(db, make, other, "in_progress")
    asked = _spy_on_cancel(monkeypatch)
    assert account_erasure.cancel_coding_runs(owner.id) == [mine]
    assert asked == [(mine, owner.id)]
    assert account_erasure.cancel_coding_runs(owner.id) == []
    assert asked == [(mine, owner.id)]
    assert _status(db, mine) == "cancelled" and _status(db, theirs) == "in_progress"
    assert account_erasure.cancel_coding_runs(other.id) == [theirs]
    assert _status(db, theirs) == "cancelled"
