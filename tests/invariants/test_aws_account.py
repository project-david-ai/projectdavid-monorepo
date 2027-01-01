"""The way into an owner's own AWS account (spec 009, User Story 7).

AWS's sign-in service and its MCP server are stand-ins that check what AWS checks: who may take a
role and with which external ID, and the signature of every request. Nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import fnmatch
import importlib
import logging
import re
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

import httpx2
import pytest
from botocore import httpsession
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest, AWSResponse
from botocore.credentials import Credentials
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from projectdavid_orm.projectdavid_orm.models import (
    AssistantMcpTool,
    Credential,
    McpServerRegistration,
)
from src.api.entities_api.services import aws_account_access as access
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialService,
)

from invariant_support import principal
from test_tooling import (  # noqa: F401 - dns is a fixture, used by its name
    _call_tool,
    _executor,
    _mcp_server,
    _remote_call,
    dns,
)

HOST = "aws-mcp.us-east-1.api.aws"
SERVER = f"https://{HOST}/mcp"
CORE = "arn:aws:iam::111111111111:role/deployment/core-api"
OWNERS_ACCOUNT = "222222222222"


def role(name: str) -> str:
    return f"arn:aws:iam::{OWNERS_ACCOUNT}:role/{name}"


class Aws:
    """AWS's sign-in service: the deployment calls it, and owners have made roles there."""

    def __init__(self):
        self.core_runs_as = "arn:aws:sts::111111111111:assumed-role/core-api/session"
        self.roles: dict = {}  # the external ID, or its pattern, that each trust policy asks for
        self.lasting = timedelta(minutes=15)
        self.failure = None
        self.answers = threading.Event()  # cleared while AWS is slow
        self.answers.set()
        self.threads: set = set()  # that asked for a role
        self.asked: list = []
        self.given: dict = {}  # by access key: the secret, the token and the role

    def send(self, _session, request):
        asked = dict(parse_qsl(request.body if isinstance(request.body, str) else request.body.decode()))
        self.asked.append(asked)
        status, text = self._answer(**asked)
        response = AWSResponse(request.url, status, {}, None)
        response._content = text.encode()
        return response

    def _answer(self, Action, RoleArn=None, ExternalId=None, **_others):
        if self.failure:
            return self._refusal(self.failure)
        if Action == "GetCallerIdentity":
            return 200, self._result(Action, f"<Arn>{self.core_runs_as}</Arn>")
        assert Action == "AssumeRole"
        self.threads.add(threading.current_thread().name.partition("_")[0])
        assert self.answers.wait(5), "a call has waited for AWS"
        if not fnmatch.fnmatchcase(ExternalId, self.roles.get(RoleArn, "nobody's")):
            return self._refusal("AccessDenied")
        key = f"ASIA{len(self.given):016d}"
        self.given[key] = (f"secret-{key}", f"token-{key}", RoleArn)
        ends = f"{datetime.now(timezone.utc) + self.lasting:%Y-%m-%dT%H:%M:%SZ}"
        return 200, self._result(
            Action,
            f"<Credentials><AccessKeyId>{key}</AccessKeyId>"
            f"<SecretAccessKey>secret-{key}</SecretAccessKey>"
            f"<SessionToken>token-{key}</SessionToken>"
            f"<Expiration>{ends}</Expiration></Credentials>",
        )

    @staticmethod
    def _result(action, inner):
        return (
            f'<{action}Response xmlns="https://sts.amazonaws.com/doc/2011-06-15/">'
            f"<{action}Result>{inner}</{action}Result></{action}Response>"
        )

    @staticmethod
    def _refusal(code):
        return 403, (
            f"<ErrorResponse><Error><Code>{code}</Code><Message>{OWNERS_ACCOUNT}</Message>"
            "</Error></ErrorResponse>"
        )

    def signer_of(self, request, body) -> str:
        """The role whose session signed a request, once its signature holds."""
        headers = {name.lower(): value for name, value in request.headers.items()}
        key, scope, names, signature = re.fullmatch(
            r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\S+), SignedHeaders=(\S+), Signature=(\S+)",
            headers["authorization"],
        ).groups()
        secret, token, taken = self.given[key]
        date = headers["x-amz-date"]
        assert scope == f"{date[:8]}/us-east-1/aws-mcp/aws4_request"
        assert {"host", "x-amz-date", "x-amz-security-token"} <= set(names.split(";"))
        assert headers["x-amz-security-token"] == token
        copy = AWSRequest(
            method=request.method,
            url=f"https://{headers['host']}{request.url.path}",
            data=body,
            headers={name: headers[name] for name in names.split(";")},
        )
        copy.context["timestamp"] = date
        aws = SigV4Auth(Credentials(key, secret, token), "aws-mcp", "us-east-1")
        assert signature == aws.signature(aws.string_to_sign(copy, aws.canonical_request(copy)), copy)
        return taken

    def sessions(self) -> list:
        return [asked for asked in self.asked if asked["Action"] == "AssumeRole"]


@pytest.fixture
def aws(monkeypatch):
    """The deployment connects AWS accounts, and AWS is a stand-in."""
    stand_in = Aws()
    monkeypatch.setattr(httpsession.URLLib3Session, "send", lambda *a: stand_in.send(*a))
    monkeypatch.setattr(access, "_confirmed", set())
    monkeypatch.setattr(access, "MOMENT", 30.0)  # no proof depends on how fast the machine is
    monkeypatch.setenv("MCP_AWS_PRINCIPAL_ARN", CORE)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAIOSFODNN7EXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "unused")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/dev/null")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/dev/null")
    return stand_in


@pytest.fixture
def api(engine, monkeypatch):
    """Core's application: ``api(user, method, path)`` calls the routes of a user's servers."""
    from src.api.entities_api.dependencies import get_api_key

    monkeypatch.setenv("PROJECT_DAVID_CREDENTIAL_KEY", Fernet.generate_key().decode())
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    http = TestClient(app, raise_server_exceptions=False)

    def call(user, method, path="", **body):
        app.dependency_overrides[get_api_key] = lambda: principal(user.id)
        return http.request(method, f"/v1/mcp/servers{path}", json=body or None)

    return call


def registered(api, owner, url=SERVER, **more) -> str:
    answer = api(owner, "POST", name="aws", url=url, **more)
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def connected(api, aws, owner, name="Reader") -> str:
    """A registration of AWS's server with a role that its owner made for this deployment."""
    server = registered(api, owner)
    aws.roles[role(name)] = owner.id
    answer = api(owner, "PUT", f"/{server}/aws-role", role_arn=role(name))
    assert answer.status_code == 200, answer.text
    aws.asked.clear()
    return server


def credentials(db) -> list:
    db.expire_all()
    return db.query(Credential).all()


def awss_server(monkeypatch, aws, db, server):
    """AWS's MCP server for a registration; ``signed`` holds each request with who signed it."""
    stand_in = _mcp_server(monkeypatch)
    answer = httpx2.AsyncHTTPTransport.handle_async_request
    stand_in.signed = []

    async def send(self, request):
        taken = aws.signer_of(request, await request.aread())
        stand_in.signed.append((request.method, taken))
        return await answer(self, request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    db.expire_all()
    row = db.get(McpServerRegistration, server)
    stand_in.registration |= {"url": row.url, "owner_id": row.owner_id, "server_id": server}
    stand_in.registration["credential_id"] = row.credential_id
    return stand_in


# ------------------------------------------------------------------ whose account (INV-TOL-18)
@pytest.mark.invariant("INV-TOL-18")
def test_a_role_is_kept_only_when_it_is_kept_for_its_owner(api, aws, db, make):
    owner, other = make.user(), make.user()
    server = registered(api, owner)
    aws.roles = {
        role("path/Mine"): owner.id,
        role("Theirs"): other.id,  # of somebody else on this deployment
        role("Anybodys"): "*",  # its trust policy asks for no external ID
        role("Everybodys"): "user_*",
        role("Shaped"): "user_" + "?" * len(owner.id.removeprefix("user_")),
        role("Loose"): f"{owner.id}*",
    }
    for arn, code in (
        (role("Theirs"), "refused"),
        (role("Gone"), "refused"),
        (role("Anybodys"), "open"),
        (role("Everybodys"), "open"),
        (role("Shaped"), "open"),
        (role("Loose"), "open"),
        (f"arn:aws:iam::{OWNERS_ACCOUNT}:user/ann", "not_a_role"),
        ("arn:aws:iam::2222:role/Mine", "not_a_role"),
        ("Mine", "not_a_role"),
    ):
        answer = api(owner, "PUT", f"/{server}/aws-role", role_arn=arn)
        assert (answer.status_code, answer.json()) == (
            422,
            {"detail": access.TEXTS[code], "code": code},
        ), arn
        assert credentials(db) == []

    answer = api(owner, "PUT", f"/{server}/aws-role", role_arn=f" {role('path/Mine')} ")
    assert answer.status_code == 200
    assert answer.json()["role_arn"] == role("path/Mine")
    (kept,) = credentials(db)
    assert kept.owner_id == owner.id and OWNERS_ACCOUNT not in kept.encrypted_payload
    # The last role was first asked for as others, whose ids AWS has to refuse.
    *others, last = (asked["ExternalId"] for asked in aws.sessions()[-3:])
    assert owner.id not in others and last == owner.id


@pytest.mark.invariant("INV-TOL-18")
def test_only_a_registration_of_awss_server_takes_a_role_and_only_from_its_owner(
    api, aws, db, make
):
    owner, other = make.user(), make.user()
    aws.roles[role("Reader")] = owner.id
    token = {"type": "bearer", "token": "a-token"}
    for server in (
        registered(api, owner, url=f"https://{HOST}.example.com/mcp"),
        registered(api, owner, url=f"{SERVER}/other"),
        registered(api, owner, auth=token),
    ):
        for method, body in (("GET", {}), ("PUT", {"role_arn": role("Reader")}), ("DELETE", {})):
            answer = api(owner, method, f"/{server}/aws-role", **body)
            assert (answer.status_code, answer.json()["code"]) == (409, "not_aws"), method
    assert aws.asked == []

    # Another owner's registration answers like one that does not exist.
    server = registered(api, other)
    for method, body in (("GET", {}), ("PUT", {"role_arn": role("Reader")}), ("DELETE", {})):
        foreign, missing = (
            api(owner, method, f"/{ident}/aws-role", **body) for ident in (server, "mcpreg_none")
        )
        assert foreign.status_code == missing.status_code == 404, method
        assert foreign.json() == missing.json(), method
    assert aws.asked == []


@pytest.mark.invariant("INV-TOL-18")
@pytest.mark.parametrize(
    "named, core_runs_as, trusted",
    [
        (CORE, "arn:aws:sts::111111111111:assumed-role/core-api/session", True),
        ("arn:aws:iam::111111111111:user/core", "arn:aws:iam::111111111111:user/core", True),
        (CORE, "arn:aws:sts::111111111111:assumed-role/core-api-2/session", False),
        (CORE, "arn:aws:sts::333333333333:assumed-role/core-api/session", False),
        ("arn:aws:iam::111111111111:user/core", "arn:aws:iam::111111111111:user/cora", False),
        ("arn:aws:iam::111111111111:root", "arn:aws:iam::111111111111:root", False),
        ("", "arn:aws:sts::111111111111:assumed-role/core-api/session", False),
    ],
)
def test_owners_trust_only_the_identity_that_core_runs_with(
    api, aws, make, monkeypatch, named, core_runs_as, trusted
):
    monkeypatch.setenv("MCP_AWS_PRINCIPAL_ARN", named)
    aws.core_runs_as = core_runs_as
    owner = make.user()
    server = registered(api, owner)
    aws.roles[role("Reader")] = owner.id
    shown = [api(owner, "GET", f"/{server}/aws-role").json() for _ in range(2)]
    kept = api(owner, "PUT", f"/{server}/aws-role", role_arn=role("Reader"))
    if not trusted:
        assert shown[0]["available"] is False and shown[0]["trust_policy"] is None
        assert (kept.status_code, kept.json()["code"]) == (409, "off")
        assert aws.sessions() == []
        return
    assert kept.status_code == 200
    assert shown[1] == {
        "role_arn": None,
        "available": True,
        "principal_arn": named,
        "external_id": owner.id,
        "policy_arn": "arn:aws:iam::aws:policy/ReadOnlyAccess",
        "trust_policy": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"AWS": named},
                    "Action": "sts:AssumeRole",
                    "Condition": {"StringEquals": {"sts:ExternalId": owner.id}},
                }
            ],
        },
    }
    assert [asked["Action"] for asked in aws.asked].count("GetCallerIdentity") == 1


@pytest.mark.invariant("INV-TOL-18")
def test_an_owner_is_not_told_that_no_account_is_connected_while_aws_cannot_say_so(
    api, aws, db, dns, make, monkeypatch  # noqa: F811 - the fixture
):
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server_id = connected(api, aws, owner)
    server = awss_server(monkeypatch, aws, db, server_id)
    access._confirmed.clear()  # another worker, that AWS has not told yet
    aws.failure = "Throttling"
    unavailable = {"detail": access.TEXTS["unavailable"], "code": "unavailable"}
    for method, body in (("GET", {}), ("PUT", {"role_arn": role("Reader")})):
        answer = api(owner, method, f"/{server_id}/aws-role", **body)
        assert (answer.status_code, answer.json()) == (503, unavailable), method
    assert access.TEXTS["unavailable"] in _call_tool(server).content
    aws.failure = None
    assert api(owner, "GET", f"/{server_id}/aws-role").json()["available"] is True
    assert _call_tool(server).content == "done"


@pytest.mark.invariant("INV-TOL-18")
def test_a_role_that_is_replaced_or_taken_back_is_gone(api, aws, db, make):
    owner = make.user()
    server = connected(api, aws, owner, "First")
    aws.roles[role("Second")] = owner.id
    (first,) = [row.encrypted_payload for row in credentials(db)]
    assert api(owner, "PUT", f"/{server}/aws-role", role_arn=role("Second")).status_code == 200
    (second,) = [row.encrypted_payload for row in credentials(db)]
    assert second != first
    assert api(owner, "GET", f"/{server}/aws-role").json()["role_arn"] == role("Second")

    assert api(owner, "DELETE", f"/{server}/aws-role").status_code == 204
    assert api(owner, "GET", f"/{server}/aws-role").json()["role_arn"] is None
    assert credentials(db) == []

    connected(api, aws, owner, "Third")
    assert api(owner, "DELETE", f"/{server}").status_code == 204
    assert credentials(db) == []

    # The Playground's agent is changed with the console's own key alone, its tools included.
    server = connected(api, aws, owner, "Fourth")
    playground = make.assistant(owner, protected=True)
    db.add(
        AssistantMcpTool(
            id="amt_aws0001",
            assistant_id=playground.id,
            registration_id=server,
            remote_name="tool",
            canonical_id=f"{server}:tool",
            provider_name="aws_tool",
            enabled=True,
        )
    )
    db.commit()
    assert api(owner, "DELETE", f"/{server}/aws-role").status_code == 403
    assert len(credentials(db)) == 1


@pytest.mark.invariant("INV-TOL-18")
def test_core_does_not_start_without_the_key_of_a_stored_role(api, aws, make, monkeypatch):
    connected(api, aws, make.user())
    CredentialService().validate_runtime_configuration()
    monkeypatch.delenv("PROJECT_DAVID_CREDENTIAL_KEY")
    with pytest.raises(CredentialConfigurationError):
        CredentialService().validate_runtime_configuration()


# ------------------------------------------------------------ what is done in it (INV-TOL-19)
@pytest.mark.invariant("INV-TOL-19")
def test_every_request_is_signed_with_the_role_in_a_session_that_only_reads(
    api, aws, db, dns, make, monkeypatch  # noqa: F811 - the fixture
):
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server = awss_server(monkeypatch, aws, db, connected(api, aws, owner))
    told = _call_tool(server)
    assert not told.is_error and told.content == "done"
    methods = [method for method, _ in server.signed]
    assert methods.count("POST") >= 3 and "DELETE" not in methods[:1]
    assert {taken for _, taken in server.signed} == {role("Reader")}

    (asked,) = aws.sessions()  # one session for the whole connection
    assert asked["RoleArn"] == role("Reader") and asked["ExternalId"] == owner.id
    assert asked["DurationSeconds"] == "900"
    policies = {name: value for name, value in asked.items() if name.startswith("Polic")}
    assert policies == {"PolicyArns.member.1.arn": "arn:aws:iam::aws:policy/ReadOnlyAccess"}
    # On a thread that nothing else needs: AWS may be slow to answer.
    assert "aws-role" in aws.threads


def in_a_run(server, *steps, executor=None) -> list:
    """What the model reads: one call before the first step and one after each of them, in one
    Run, that is over one connection for as long as it holds. ``executor`` is the tool where it
    is Core's own, and not the stand-in's."""
    from src.api.entities_api.orchestration.mcp_run_session_manager import (
        McpRunSessionManager,
    )

    manager, executor, told = McpRunSessionManager(), executor or _executor(server), []
    call = replace(_remote_call(), name=executor.provider_name)

    async def play():
        for step in (None, *steps):
            if step is not None:
                await asyncio.to_thread(step)
            answer = await manager.execute(
                owner_scope=server.registration["owner_id"],
                executor=executor,
                call=call,
            )
            told.append(answer.content)
        await manager.close_all(cancel=True)

    asyncio.run(play())
    return told


def failed(code) -> str:
    return f"ERROR: MCP tool 'remote_tool' failed: {access.TEXTS[code]}."


@pytest.mark.invariant("INV-TOL-19")
def test_a_role_that_is_replaced_or_taken_back_ends_with_its_session(
    api, aws, db, dns, make, monkeypatch  # noqa: F811
):
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server_id = connected(api, aws, owner)
    server = awss_server(monkeypatch, aws, db, server_id)
    aws.roles[role("Second")] = owner.id
    aws.lasting = access.RENEWED_BEFORE - timedelta(seconds=5)  # each request needs the next
    signed = []

    def replaced():
        signed.extend(server.signed)
        assert {taken for _, taken in signed} == {role("Reader")}
        api(owner, "PUT", f"/{server_id}/aws-role", role_arn=role("Second"))
        del server.signed[:]

    def taken_back():
        assert {taken for _, taken in server.signed} == {role("Second")}
        api(owner, "DELETE", f"/{server_id}/aws-role")
        del server.signed[:]

    told = in_a_run(server, replaced, taken_back)
    assert told == ["done", "done", failed("gone")]
    assert server.signed == []


@pytest.mark.invariant("INV-TOL-19")
def test_a_session_is_used_to_its_end_where_aws_cannot_give_the_next(
    api, aws, db, dns, make, monkeypatch  # noqa: F811
):
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server = awss_server(monkeypatch, aws, db, connected(api, aws, owner))
    aws.lasting = access.RENEWED_BEFORE - timedelta(seconds=5)  # each request needs the next

    def fails(code):
        return lambda: setattr(aws, "failure", code)

    told = in_a_run(server, fails("Throttling"), fails("AccessDenied"))
    assert told == ["done", "done", failed("refused")]
    aws.failure, aws.lasting = None, timedelta(seconds=30)  # it ends before it is of use
    assert in_a_run(server, fails("Throttling")) == ["done", failed("unavailable")]


@pytest.mark.invariant("INV-TOL-19")
def test_no_call_waits_for_a_slow_aws_while_its_session_still_works(
    api, aws, db, dns, make, monkeypatch  # noqa: F811
):
    """Every call of a Run waited until its own time was up, and each one asked AWS once more."""
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server_id = connected(api, aws, owner)
    server = awss_server(monkeypatch, aws, db, server_id)
    aws.roles[role("Second")] = owner.id
    aws.lasting = access.RENEWED_BEFORE - timedelta(seconds=5)  # each request needs the next
    asked, ask = [], access._ASKING.submit
    monkeypatch.setattr(access._ASKING, "submit", lambda *a: asked.append(a) or ask(*a))

    def becomes_slow():
        api(owner, "PUT", f"/{server_id}/aws-role", role_arn=role("Second"))
        monkeypatch.setattr(access, "MOMENT", 0.05)
        aws.answers.clear()
        del server.signed[:], asked[:]

    def answers():
        assert {taken for _, taken in server.signed} == {role("Reader")}
        assert len(asked) == 1  # for all the requests that need it
        monkeypatch.setattr(access, "MOMENT", 30.0)
        aws.answers.set()
        del server.signed[:]

    assert in_a_run(server, becomes_slow, lambda: None, answers) == ["done"] * 4
    assert {taken for _, taken in server.signed} == {role("Second")}


@pytest.mark.invariant("INV-TOL-19")
@pytest.mark.parametrize("failure, code", [("AccessDenied", "refused"), ("Throttling", "unavailable")])
def test_nothing_is_asked_of_the_server_without_the_role_and_the_reason_is_told(
    api, aws, db, dns, make, monkeypatch, caplog, failure, code  # noqa: F811
):
    caplog.set_level(logging.INFO)
    dns.table[HOST] = ["93.184.215.14"]
    owner = make.user()
    server_id = connected(api, aws, owner)
    server = awss_server(monkeypatch, aws, db, server_id)
    aws.failure = failure
    told = _call_tool(server)
    assert told.is_error and told.content == failed(code)
    assert in_a_run(server) == [failed(code)]

    looked_up = api(owner, "GET", f"/{server_id}/tools")
    assert looked_up.status_code == 502
    assert looked_up.json()["detail"].endswith(access.TEXTS[code])
    with pytest.raises(HTTPException) as attached:
        asyncio.run(
            server.service._discover_all_tools(
                **server.registration,
                provider_namespace="aws",
                reserved_provider_names=(),
            )
        )
    assert attached.value.detail.endswith(access.TEXTS[code])
    assert server.signed == []
    assert OWNERS_ACCOUNT not in caplog.text + looked_up.text + told.content


@pytest.mark.invariant("INV-TOL-19")
def test_a_call_learns_that_the_owner_has_to_connect_a_role(dns, monkeypatch):  # noqa: F811
    """AWS's server takes a role: an owner who reads of a sign-in finds none there."""
    dns.table[HOST] = ["93.184.215.14"]
    server = _mcp_server(monkeypatch)
    server.registration |= {"url": SERVER}
    answer = httpx2.AsyncHTTPTransport.handle_async_request

    async def refuses_calls(self, request):
        called = b'"tools/call"' in await request.aread()
        return httpx2.Response(401, request=request) if called else await answer(self, request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", refuses_calls)
    assert _call_tool(server).content == failed("none")
