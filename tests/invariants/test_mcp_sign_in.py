"""The way into an owner's own account behind an MCP server (spec 009, User Story 8).

The sign-in services and the servers are stand-ins that check what real ones check: who the client
is, where it sends a browser back to, the PKCE verifier, and whose token a request carries. Google's
say of themselves what Google's said on 2027-01-01. Nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import json
import logging
import secrets
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from projectdavid_common import ValidationInterface as validator
from projectdavid_orm.projectdavid_orm.models import (
    AssistantMcpTool,
    Credential,
    McpServerRegistration,
)
from sqlalchemy.exc import OperationalError
from src.api.entities_api.orchestration.mcp_tool_executor import WANTS_APPROVAL
from src.api.entities_api.services import mcp_sign_in, outbound_network_policy
from src.api.entities_api.services.assistants_service import playground_assistant_ids
from src.api.entities_api.services.credential_service import CredentialService
from src.api.entities_api.services.mcp_registration_service import McpRegistrationService

from invariant_support import principal
from test_aws_account import in_a_run
from test_coding_git import FakeRedis
from test_tooling import _call_tool, _Chunked, _executor, _mcp_server, _remote_call

RIGHTS = "https://www.googleapis.com/auth/"
GMAIL = "https://gmailmcp.googleapis.com/mcp/v1self"
DRIVE = "https://drivemcp.googleapis.com/mcp/v1self"
#: The operator's client at Google, as the operator's file holds it.
GOOGLES = {
    "issuer": "https://accounts.google.com",
    "client_id": "1234.apps.googleusercontent.com",
    "client_secret": "the-operators-secret",
    "redirect_uris": ["https://portal.example/mcp/sign-in/return"],
    "servers": {
        GMAIL: [f"{RIGHTS}gmail.readonly", f"{RIGHTS}gmail.compose"],
        DRIVE: [f"{RIGHTS}drive.readonly"],
    },
}
RETURN = GOOGLES["redirect_uris"][0]
READS = [f"{RIGHTS}gmail.readonly"]


class Service:
    """A sign-in service (OAuth 2.1) that a browser can visit: ``visited`` is what the browser
    brings back, when its owner allows what the address asks for."""

    def __init__(self, net, issuer, **says):
        self.net, self.issuer = net, issuer
        self.says = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "revocation_endpoint": f"{issuer}/revoke",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "none"],
            "authorization_response_iss_parameter_supported": True,
        } | says
        self.clients: dict = {}  # by id: its secret, how it proves itself, where browsers return
        self.codes: dict = {}
        self.grants: list = []  # what owners allowed: to whom, for what, and whether it stands
        self.tokens: dict = {}  # by access token: its grant and its end
        self.asked: list = []  # the forms that reached the token address
        self.lasting, self.rotates, self.gives_renewal = 3600, False, True
        self.tells_all = True  # the rights and the end of a token, also where it need not
        self.failure = None  # a status with which it refuses everybody
        self.registers = True
        self.lock = threading.Lock()
        net.services[urlsplit(issuer).netloc] = self

    def knows(self, client_id, secret, *returns, method="client_secret_post"):
        self.clients[client_id] = {"secret": secret, "method": method, "returns": returns}

    def visited(self, address, *, account="ann", allows=None) -> dict:
        page = urlsplit(address)
        assert f"{page.scheme}://{page.netloc}{page.path}" == self.says["authorization_endpoint"]
        asked = dict(parse_qsl(page.query, strict_parsing=True))
        client = self.clients[asked["client_id"]]
        assert asked["response_type"] == "code" and asked["code_challenge_method"] == "S256"
        assert asked["redirect_uri"] in client["returns"]
        code = f"code-{secrets.token_hex(4)}"
        self.codes[code] = asked | {
            "account": account,
            "scope": asked.get("scope", "") if allows is None else " ".join(allows),
        }
        return {"code": code, "state": asked["state"], "iss": self.issuer}

    def answer(self, path, request, body):
        """The status and the JSON with which the service answers a request of Core."""
        if self.failure:
            return self.failure, {"error": "temporarily_unavailable"}
        if path.startswith("/.well-known/"):
            return (200, self.says) if "oauth-authorization-server" in path else (404, None)
        if path == urlsplit(self.says.get("registration_endpoint", "")).path:
            return self._register(json.loads(body))
        form = dict(parse_qsl(body.decode(), strict_parsing=True))
        with self.lock:
            if not self._proved(request, form):
                return 401, {"error": "invalid_client"}
            if path == urlsplit(self.says["token_endpoint"]).path:
                self.asked.append(form)
                return self._token(form)
            if path == urlsplit(self.says["revocation_endpoint"]).path:
                return self._revoke(form["token"])
        return 404, None

    def _register(self, asked):
        assert asked["grant_types"] == ["authorization_code", "refresh_token"]
        assert asked["response_types"] == ["code"] and asked["application_type"] == "web"
        if not self.registers:
            return 400, {"error": "invalid_client_metadata"}
        client_id, method = f"client-{len(self.clients)}", asked["token_endpoint_auth_method"]
        secret = None if method == "none" else f"secret-of-{client_id}"
        self.knows(client_id, secret, *asked["redirect_uris"], method=method)
        return 201, asked | {"client_id": client_id} | ({"client_secret": secret} if secret else {})

    def _proved(self, request, form) -> bool:
        client = self.clients.get(form.get("client_id"))
        if client is None:
            return False
        proof, basic = form.get("client_secret"), request.headers.get("authorization", "")
        if client["method"] == "client_secret_basic":
            pair = base64.b64decode(basic.removeprefix("Basic ")).decode().split(":")
            return proof is None and [unquote(one) for one in pair] == [
                form["client_id"],
                client["secret"],
            ]
        return not basic and proof == client["secret"]

    def _token(self, form):
        if form["grant_type"] == "authorization_code":
            asked = self.codes.pop(form["code"], None)
            verifier = hashlib.sha256(form["code_verifier"].encode()).digest()
            if (
                asked is None
                or asked["client_id"] != form["client_id"]
                or asked["redirect_uri"] != form["redirect_uri"]
                or asked["resource"] != form["resource"]
                or base64.urlsafe_b64encode(verifier).rstrip(b"=").decode()
                != asked["code_challenge"]
            ):
                return 400, {"error": "invalid_grant"}
            grant = SimpleNamespace(stands=True, renewal=None, spent=set(), **asked)
            self.grants.append(grant)
        else:
            assert form["grant_type"] == "refresh_token"
            token = form["refresh_token"]
            grant = next(one for one in self.grants if token in {one.renewal, *one.spent})
            if token in grant.spent:
                grant.stands = False  # the same one twice: somebody has stolen it
            if not grant.stands or grant.client_id != form["client_id"]:
                return 400, {"error": "invalid_grant"}
        access = f"access-{secrets.token_hex(4)}"
        self.tokens[access] = (grant, time.time() + self.lasting)
        given = {"access_token": access, "token_type": "Bearer"}
        if self.gives_renewal and (self.rotates or grant.renewal is None):
            grant.spent.add(grant.renewal)
            given["refresh_token"] = grant.renewal = f"renewal-{secrets.token_hex(4)}"
        told = {"scope": grant.scope, "expires_in": self.lasting}
        return 200, given | (told if self.tells_all else {})

    def _revoke(self, token):
        for grant in self.grants:
            if grant.stands and (token == grant.renewal or self.tokens.get(token, "?")[0] is grant):
                # As Google does: with one, all that the account gave to the same client.
                for other in self.grants:
                    if (other.client_id, other.account) == (grant.client_id, grant.account):
                        other.stands = False
                return 200, {}
        return 400, {"error": "invalid_token"}

    def who(self, request, url):
        """Whose valid token a request to a server carries, and with which rights."""
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        grant, ends = self.tokens.get(token, (None, 0)) if kind == "Bearer" else (None, 0)
        if grant is None or not grant.stands or ends <= time.time():
            return None
        assert url.startswith(grant.resource), "a token for another server"
        return grant


class Server:
    """An MCP server that wants a sign-in, for each request or only once a tool is called."""

    def __init__(self, net, url, service, *, only_calls=False, needs=None, **says):
        self.net, self.url, self.service = net, url, service
        self.only_calls, self.needs, self.wants = only_calls, needs, None
        self.misses = None  # what it wants its client to be able to do before it acts
        host, path = urlsplit(url).netloc, urlsplit(url).path
        self.described = f"https://{host}/.well-known/oauth-protected-resource{path}"
        self.says = {"resource": url, "authorization_servers": [service.issuer]} | says
        self.calls: list = []  # of its tools: whose token each carried
        net.servers[host] = self

    def refusal(self, request, body):
        """The refusal of a request that carries no valid token, or too few rights."""
        call = request.method == "POST" and json.loads(body).get("method") == "tools/call"
        if self.only_calls and not call:
            return None
        who = self.service.who(request, self.url)
        if call:
            self.calls.append(who and who.account)
        if who is None:
            says = {"resource_metadata": self.described, "scope": self.wants}
            return 401, "Bearer " + ", ".join(f'{k}="{v}"' for k, v in says.items() if v)
        if call and self.needs and self.needs not in who.scope.split():
            return 403, 'Bearer error="insufficient_scope"'
        return None


class Net:
    """The servers and services that exist, by host, and what Core asked of them."""

    def __init__(self, mcp):
        self.mcp = mcp  # how an MCP server answers that lets a request in
        self.services: dict = {}
        self.servers: dict = {}
        self.pages: dict = {}  # other addresses, with what they answer
        self.private: set = set()  # hosts that stand in a private network
        self.slow = 0.0  # how long everybody takes to answer
        self.seen: list = []  # the address, the Authorization header and the body of each request

    async def send(self, transport, request):
        host, path, body = request.headers["host"], request.url.path, await request.aread()
        address = f"https://{host}{path}"
        self.seen.append((address, request.headers.get("authorization", ""), body.decode()))
        await asyncio.sleep(self.slow)

        def told(status, said, **headers):
            headers["content-type"] = "application/json"
            stream = _Chunked(json.dumps(said).encode(), [])
            return httpx2.Response(status, headers=headers, stream=stream, request=request)

        if address in self.pages:
            return told(*self.pages[address])
        if host in self.services:
            return told(*await asyncio.to_thread(self.services[host].answer, path, request, body))
        server = self.servers.get(host)
        if server is None:
            raise httpx2.ConnectError("nobody is there", request=request)
        if path.startswith("/.well-known/"):
            found = address == server.described
            return told(200, server.says) if found else told(404, None)
        refused = server.refusal(request, body)
        if refused:
            # Google's answers a call like this; the protocol would have an error here.
            result = {"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": []}}
            return told(refused[0], result, **{"www-authenticate": refused[1]})
        if server.misses and json.loads(body or "{}").get("method") == "tools/call":
            # As MCP 2026-07-28 says it, and Google's servers do.
            error = {"code": -32021, "message": "Confirm at https://mail.google.com/ann first"}
            error["data"] = {"requiredCapabilities": server.misses}
            return told(400, {"jsonrpc": "2.0", "id": json.loads(body)["id"], "error": error})
        return await self.mcp(transport, request)


@pytest.fixture
def net(monkeypatch):
    run = _mcp_server(monkeypatch)
    stand_in = Net(httpx2.AsyncHTTPTransport.handle_async_request)
    stand_in.run = run

    async def send(self, request):
        return await stand_in.send(self, request)

    async def resolve(host, _port):
        return ["10.0.0.8" if host in stand_in.private else "93.184.215.14"]

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(outbound_network_policy, "resolve_addresses", resolve)
    return stand_in


@pytest.fixture
def google(net, monkeypatch, tmp_path):
    """Google's sign-in service and its servers for Gmail and Drive, where the operator has a
    client."""
    service = Service(
        net,
        "https://accounts.google.com",
        authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        token_endpoint="https://oauth2.googleapis.com/token",
        revocation_endpoint="https://oauth2.googleapis.com/revoke",
        token_endpoint_auth_methods_supported=["client_secret_post", "client_secret_basic"],
        code_challenge_methods_supported=["plain", "S256"],
    )
    net.services["oauth2.googleapis.com"] = service
    service.knows(GOOGLES["client_id"], GOOGLES["client_secret"], *GOOGLES["redirect_uris"])
    for url, scopes in GOOGLES["servers"].items():
        Server(
            net,
            url,
            service,
            only_calls=True,
            authorization_servers=["https://accounts.google.com/"],
            scopes_supported=["https://mail.google.com/", *scopes],
            bearer_methods_supported=["header"],
        )
    path = tmp_path / "clients.json"
    path.write_text(json.dumps([GOOGLES]))
    monkeypatch.setenv("MCP_SIGN_IN_CLIENTS_FILE", str(path))
    service.file = path
    return service


@pytest.fixture
def api(engine, monkeypatch):
    """Core's application: ``api(user, method, path, **body)`` calls its MCP routes."""
    from src.api.entities_api.dependencies import get_api_key, get_redis

    monkeypatch.setenv("PROJECT_DAVID_CREDENTIAL_KEY", Fernet.generate_key().decode())
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    redis = FakeRedis()
    app.dependency_overrides[get_redis] = lambda: redis
    http = TestClient(app, raise_server_exceptions=False)

    def call(user, method, path="", *, protected=False, **body):
        app.dependency_overrides[get_api_key] = lambda: principal(user.id, protected=protected)
        return http.request(method, f"/v1/mcp{path}", json=body or None)

    call.redis, call.http = redis, http
    return call


def registered(api, owner, url=GMAIL, **more) -> str:
    answer = api(owner, "POST", "/servers", name="server", url=url, **more)
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def started(api, owner, server, **asked) -> str:
    """The address for the owner's browser."""
    answer = api(
        owner, "POST", f"/servers/{server}/sign-in", **{"redirect_uri": RETURN} | asked
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["authorization_url"]


def signed_in(api, owner, service, url=GMAIL, *, account="ann", **asked) -> str:
    """A registration whose owner has signed in."""
    server = registered(api, owner, url)
    brought = service.visited(started(api, owner, server, **asked), account=account)
    answer = api(owner, "POST", "/sign-in/complete", **brought)
    assert answer.status_code == 200, answer.text
    assert answer.json()["server_id"] == server
    return server


def connection(db, net, server):
    """What a Run of the owner uses of the registration."""
    db.expire_all()
    row = db.get(McpServerRegistration, server)
    net.run.registration |= {"url": row.url, "owner_id": row.owner_id}
    net.run.registration |= {"auth_type": row.auth_type, "credential_id": row.credential_id}
    net.run.registration["server_id"] = server
    return net.run


def credentials(db) -> list:
    db.expire_all()
    return db.query(Credential).all()


def refused(answer) -> tuple:
    return answer.status_code, answer.json()["code"]


def failed(reason) -> str:
    return f"ERROR: MCP tool 'remote_tool' failed: {reason}."


def text(code) -> str:
    return mcp_sign_in.REFUSALS[code][1]


def called(db, net, server) -> str:
    """What the model is told of a call in a new connection."""
    return _call_tool(connection(db, net, server)).content


def sent(net, url=GMAIL) -> list:
    """The access tokens that a server was sent, in the order of their first use."""
    tokens = [auth.removeprefix("Bearer ") for address, auth, _ in net.seen if address == url]
    return list(dict.fromkeys(token for token in tokens if token))


def kept(db) -> dict:
    """The one sign-in that Core keeps."""
    (row,) = credentials(db)
    return CredentialService().decrypt_payload(row.encrypted_payload)


def ages(db, seconds) -> None:
    """The kept access token has this long to its end."""
    (row,) = credentials(db)
    service = CredentialService()
    held = service.decrypt_payload(row.encrypted_payload) | {"ends": time.time() + seconds}
    row.encrypted_payload = service.encrypt_payload(held)
    db.commit()


# -------------------------------------------------------------------- signing in (INV-TOL-21)
@pytest.mark.invariant("INV-TOL-21")
def test_an_owner_signs_in_to_google_and_agents_call_its_server_with_it(api, google, net, db, make):
    owner = make.user()
    known = [{"url": url, "scopes": scopes} for url, scopes in GOOGLES["servers"].items()]
    assert api(owner, "GET", "/sign-in").json() == known
    server = registered(api, owner)
    status = api(owner, "GET", f"/servers/{server}/sign-in").json()
    assert status == {"signed_in": False, "ended": False, "issuer": None, "scopes": []}

    address = started(api, owner, server, scopes=READS)
    asked = dict(parse_qsl(urlsplit(address).query))
    assert asked["scope"] == READS[0] and asked["resource"] == GMAIL
    # Without these two Google gives no token that can be renewed.
    assert (asked["access_type"], asked["prompt"]) == ("offline", "consent")
    done = api(owner, "POST", "/sign-in/complete", **google.visited(address))
    status |= {"signed_in": True, "issuer": "https://accounts.google.com", "scopes": READS}
    assert (done.status_code, done.json()) == (200, status | {"server_id": server})
    assert api(owner, "GET", f"/servers/{server}/sign-in").json() == status

    (row,) = credentials(db)
    assert (row.kind, row.owner_id) == ("mcp_sign_in", owner.id)
    held = kept(db)
    assert held["access_token"] in google.tokens and held["refresh_token"]
    for secret in (held["access_token"], held["refresh_token"]):
        assert secret not in row.encrypted_payload + done.text
    assert GOOGLES["client_secret"] not in json.dumps(held) + address

    assert called(db, net, server) == "done"
    assert net.servers["gmailmcp.googleapis.com"].calls == ["ann"]
    # The token goes to the server that it was made for, and nowhere else.
    assert {url for url, auth, _ in net.seen if held["access_token"] in auth} == {GMAIL}


@pytest.mark.invariant("INV-TOL-21")
def test_a_sign_in_is_completed_once_in_time_and_only_by_the_owner_who_began_it(
    api, google, db, make, monkeypatch
):
    owner, other = make.user(), make.user()
    server = registered(api, owner)

    def brought(**changed) -> dict:
        back = google.visited(started(api, owner, server)) | changed
        return {name: value for name, value in back.items() if value is not None}

    def completed(user, back):
        return api(user, "POST", "/sign-in/complete", **back)

    assert refused(completed(other, brought())) == (400, "state")
    assert refused(completed(owner, brought(state="made-up"))) == (400, "state")
    # Google says that it names itself: an answer that does not, or names another, is not its own.
    assert refused(completed(owner, brought(iss="https://evil.example"))) == (400, "state")
    assert refused(completed(owner, brought(iss=None))) == (400, "state")
    late, now = brought(), time.time()
    with monkeypatch.context() as later:
        later.setattr(mcp_sign_in.time, "time", lambda: now + mcp_sign_in.SIGN_IN_SECONDS + 1)
        assert refused(completed(owner, late)) == (400, "state")
    assert google.asked == [], "a code was spent"
    assert refused(completed(owner, brought(code="made-up"))) == (400, "refused")
    assert credentials(db) == []

    once = brought()
    # What waits for the browser is not readable to who can read Redis, and not there for long.
    waiting = api.redis.data[mcp_sign_in.state_key(once["state"])]
    assert owner.id not in waiting and once["state"] not in str(api.redis.data)
    assert set(api.redis.ex.values()) == {600}
    assert completed(owner, once).status_code == 200
    assert refused(completed(owner, once)) == (400, "state")
    assert len(credentials(db)) == 1


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize(
    "who, says",
    [
        ("service", {"issuer": "https://evil.example"}),
        ("service", {"issuer": None}),
        ("service", {"code_challenge_methods_supported": ["plain"]}),
        ("service", {"code_challenge_methods_supported": None}),
        ("service", {"authorization_endpoint": "javascript:alert(1)"}),
        ("service", {"authorization_endpoint": None}),
        ("service", {"token_endpoint": "http://login.example/token"}),
        ("service", {"token_endpoint": 7}),
        ("service", {"registration_endpoint": "http://login.example/register"}),
        ("service", {"revocation_endpoint": "http://login.example/revoke"}),
        ("server", {"resource": "https://other.example/mcp"}),
        ("server", {"resource": "https://tools.example/mcp/other"}),
        ("server", {"resource": None}),
        ("server", {"authorization_servers": []}),
        ("server", {"authorization_servers": "https://login.example"}),
        ("server", {"authorization_servers": ["https://nobody.example"]}),
    ],
    ids=lambda value: value if isinstance(value, str) else "-".join(map(str, *value.items())),
)
def test_no_browser_is_sent_to_a_service_that_contradicts_itself(api, net, db, make, who, says):
    service = Service(
        net, "https://login.example", registration_endpoint="https://login.example/register"
    )
    server = Server(net, "https://tools.example/mcp", service)
    net.pages["https://nobody.example/.well-known/oauth-authorization-server"] = (404, None)
    net.pages["https://nobody.example/.well-known/openid-configuration"] = (200, ["not a service"])
    owner = make.user()
    mine = registered(api, owner, server.url)
    begin = {"redirect_uri": RETURN}
    assert api(owner, "POST", f"/servers/{mine}/sign-in", **begin).status_code == 201
    {"service": service, "server": server}[who].says |= says
    answer = api(owner, "POST", f"/servers/{mine}/sign-in", **begin)
    assert refused(answer) == (409, "unusable")
    assert len(service.clients) == 1, "a client was registered"


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize("name", ["REQUEST_SECONDS", "SEARCH_SECONDS"])
def test_a_service_is_asked_as_any_server_is_and_its_silence_is_not_a_no(
    api, net, db, make, monkeypatch, name
):
    service = Service(net, "https://login.example")
    server = Server(net, "https://tools.example/mcp", service)
    service.knows("mine", "my-secret", RETURN, method="client_secret_basic")
    owner = make.user()
    mine = registered(api, owner, server.url)
    own = {"redirect_uri": RETURN, "client_id": "mine", "client_secret": "my-secret"}

    def begun():
        return api(owner, "POST", f"/servers/{mine}/sign-in", **own)

    back = service.visited(started(api, owner, mine, **own))
    for host in ("tools.example", "login.example"):  # its name leads into a private network now
        net.private = {host}
        del net.seen[:]
        assert refused(begun()) == (503, "unavailable"), host
        assert host not in str(net.seen)
    assert refused(api(owner, "POST", "/sign-in/complete", **back)) == (503, "unavailable")
    assert service.asked == [] and credentials(db) == []
    net.private = set()
    back = service.visited(started(api, owner, mine, **own))
    service.failure = 502
    assert refused(begun()) == (503, "unavailable")
    assert refused(api(owner, "POST", "/sign-in/complete", **back)) == (503, "unavailable")
    service.failure = None
    service.says |= {"padding": "x" * mcp_sign_in.MAX_ANSWER_BYTES}  # more than is read
    assert refused(begun()) == (503, "unavailable")
    del service.says["padding"]
    assert begun().status_code == 201

    monkeypatch.setattr(mcp_sign_in, name, 0.2)
    net.slow = 0.3 if name == "REQUEST_SECONDS" else 0.15  # three are asked, one after the other
    assert refused(begun()) == (503, "unavailable")
    net.slow = 0.0

    public = registered(api, owner, "https://docs.example/mcp")
    net.pages["https://docs.example/mcp"] = (200, {"jsonrpc": "2.0", "id": 1, "result": {}})
    for path in ("oauth-protected-resource/mcp", "oauth-protected-resource"):
        net.pages[f"https://docs.example/.well-known/{path}"] = (404, None)
    net.pages["https://docs.example/.well-known/oauth-authorization-server"] = (404, None)
    answer = api(owner, "POST", f"/servers/{public}/sign-in", redirect_uri=RETURN)
    assert refused(answer) == (409, "not_offered")


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize(
    "said",
    [
        {},
        {"access_token": "", "token_type": "Bearer"},
        {"access_token": "two\nlines", "token_type": "Bearer"},
        {"access_token": "signed", "token_type": "mac"},
        ["access_token"],
    ],
)
def test_a_service_that_gives_no_usable_token_signs_nobody_in(api, google, db, make, said):
    owner = make.user()
    server = registered(api, owner)
    back = google.visited(started(api, owner, server))
    google._token = lambda form: (200, said)
    assert refused(api(owner, "POST", "/sign-in/complete", **back)) == (400, "refused")
    assert credentials(db) == []
    assert api(owner, "GET", f"/servers/{server}/sign-in").json()["signed_in"] is False


@pytest.mark.invariant("INV-TOL-21")
def test_the_operators_client_serves_only_the_servers_and_rights_that_are_listed_with_it(
    api, google, net, db, make, caplog
):
    owner = make.user()

    def asked(server, **more):
        body = {"redirect_uri": RETURN} | more
        return api(owner, "POST", f"/servers/{server}/sign-in", **body)

    gmail = registered(api, owner)
    everything = f"{RIGHTS}gmail.modify"
    assert refused(asked(gmail, scopes=[*READS, everything])) == (422, "scopes")
    elsewhere = "https://portal.example/elsewhere"
    assert refused(asked(gmail, redirect_uri=elsewhere)) == (422, "redirect")
    # A server that names Google's service would be sent a token that opens the owner's mail.
    Server(net, "https://evil.example/mcp", google)
    evil = registered(api, owner, "https://evil.example/mcp")
    assert refused(asked(evil, scopes=READS)) == (409, "no_client")
    # And a service that one of the listed servers names is not Google's for that.
    Service(net, "https://login.example")
    net.servers["gmailmcp.googleapis.com"].says["authorization_servers"] = ["https://login.example"]
    assert refused(asked(gmail, scopes=READS)) == (409, "no_client")
    assert GOOGLES["client_secret"] not in str(net.seen)

    drive = registered(api, owner, DRIVE)
    assert asked(drive).status_code == 201
    google.file.write_text(json.dumps([GOOGLES | {"client_secret": [GOOGLES["client_secret"]]}]))
    assert refused(asked(drive)) == (409, "no_client")
    assert api(owner, "GET", "/sign-in").json() == []
    assert "MCP_SIGN_IN_CLIENTS_FILE cannot be read" in caplog.text
    assert GOOGLES["client_secret"] not in caplog.text


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize("methods", ["client_secret_post", "client_secret_basic", "none", None])
def test_core_registers_a_client_for_the_owner_where_the_service_offers_it(
    api, net, db, make, methods
):
    service = Service(
        net,
        "https://login.example",
        registration_endpoint="https://login.example/register",
        token_endpoint_auth_methods_supported=methods and [methods, "private_key_jwt"],
        scopes_supported=["read", "offline_access"],
    )
    server = Server(net, "https://tools.example/mcp", service, scopes_supported=["read", "write"])
    owner = make.user()
    mine = registered(api, owner, server.url)
    address = started(api, owner, mine)
    asked = dict(parse_qsl(urlsplit(address).query))
    # A service that gives a token to renew only where it is asked for one.
    assert (asked["scope"], asked["prompt"]) == ("read write offline_access", "consent")
    (client,) = service.clients.values()
    assert client["method"] == (methods or "client_secret_basic")
    assert client["returns"] == (RETURN,)
    answer = api(owner, "POST", "/sign-in/complete", **service.visited(address))
    assert answer.status_code == 200, answer.text
    assert called(db, net, mine) == "done"

    def again():
        return api(owner, "POST", f"/servers/{mine}/sign-in", redirect_uri=RETURN)

    server.wants = "read"  # said with its refusal, it comes before the list of all that there is
    asked = dict(parse_qsl(urlsplit(again().json()["authorization_url"]).query))
    assert asked["scope"] == "read offline_access"
    service.registers = False
    assert refused(again()) == (409, "no_client")
    net.pages["https://login.example/register"] = (503, None)
    assert refused(again()) == (503, "unavailable")
    service.failure = 500
    del service.says["registration_endpoint"]
    assert refused(again()) == (503, "unavailable")


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize(
    "method, secret",
    [("client_secret_post", "a secret:/%"), ("client_secret_basic", "a secret:/%"), ("none", None)],
)
def test_an_owner_can_bring_a_client_of_their_own(api, google, net, db, make, method, secret):
    google.says["token_endpoint_auth_methods_supported"] = [method]
    google.knows("mine:1", secret, "http://localhost:3000/back", method=method)
    owner = make.user()
    own = {"client_id": "mine:1"} | ({"client_secret": secret} if secret else {})
    own["redirect_uri"] = "http://localhost:3000/back"
    modify = [f"{RIGHTS}gmail.modify"]  # more than the operator's client may ask for
    server = signed_in(api, owner, google, scopes=modify, **own)
    assert called(db, net, server) == "done"
    assert google.grants[0].client_id == "mine:1"
    (row,) = credentials(db)
    assert secret is None or secret not in row.encrypted_payload


@pytest.mark.invariant("INV-TOL-21")
def test_the_sdk_signs_an_owner_in_and_out(api, google, net, db, make):
    from projectdavid.clients.mcp_client import McpClient

    sdk, owner = McpClient(base_url="https://core.example", api_key="a-key"), make.user()
    assert api(owner, "GET", "/servers").json() == []
    sdk.client = api.http  # from here on it asks as this owner
    server = sdk.create_server(name="Gmail", url=GMAIL)
    assert [offered.url for offered in sdk.sign_in_servers()] == [GMAIL, DRIVE]
    assert not sdk.retrieve_sign_in(server).signed_in
    begun = sdk.start_sign_in(server, redirect_uri=RETURN, scopes=READS)
    assert begun.expires_at.timestamp() == pytest.approx(time.time() + 600, abs=60)
    done = sdk.complete_sign_in(**google.visited(begun.authorization_url))
    assert (done.server_id, done.signed_in, done.scopes) == (server.id, True, READS)
    assert called(db, net, server.id) == "done"
    assert sdk.retrieve_sign_in(server).signed_in
    assert sdk.sign_out(server) is True
    assert not google.grants[0].stands


@pytest.mark.invariant("INV-TOL-21", "INV-TOL-22")
def test_a_server_of_the_protocols_first_version_is_its_own_service(api, net, db, make):
    service = Service(net, "https://login.example")
    service.says["issuer"] = service.issuer = "https://old.example"
    service.knows("mine", None, RETURN, method="none")
    Server(net, "https://old.example/mcp", service, resource=None).described = None
    net.pages["https://old.example/.well-known/oauth-authorization-server"] = (200, service.says)
    service.tells_all = False  # a token without an end is used until the server refuses it
    owner = make.user()
    asked = {"client_id": "mine", "scopes": ["read"]}
    server = signed_in(api, owner, service, "https://old.example/mcp", **asked)
    assert service.grants[0].resource == "https://old.example/mcp"
    status = api(owner, "GET", f"/servers/{server}/sign-in").json()
    assert (status["signed_in"], status["scopes"]) == (True, ["read"])
    assert [called(db, net, server) for _ in range(2)] == ["done", "done"]
    assert len(service.asked) == 1


@pytest.mark.invariant("INV-TOL-21")
def test_only_the_owner_signs_in_and_only_to_a_server_that_lets_nobody_in_another_way(
    api, google, net, db, make
):
    owner, other = make.user(), make.user()
    begin = {"redirect_uri": RETURN}
    token = {"type": "bearer", "token": "a-token"}
    for server in (
        registered(api, owner, auth=token),
        registered(api, owner, "https://aws-mcp.us-east-1.api.aws/mcp"),
    ):
        for method, body in (("GET", {}), ("POST", begin), ("DELETE", {})):
            answer = api(owner, method, f"/servers/{server}/sign-in", **body)
            assert refused(answer) == (409, "has_access"), method

    # Another owner's registration answers like one that does not exist.
    server = signed_in(api, other, google)
    for method, body in (("GET", {}), ("POST", begin), ("DELETE", {})):
        foreign, missing = (
            api(owner, method, f"/servers/{ident}/sign-in", **body)
            for ident in (server, "mcpreg_none")
        )
        assert foreign.status_code == missing.status_code == 404, method
        assert foreign.json() == missing.json(), method

    # The Playground's agent is changed with the console's own key alone, its tools included.
    playground = make.assistant(other, protected=True)
    (playground.id, *_) = playground_assistant_ids(other.id)
    db.commit()
    db.add(
        AssistantMcpTool(
            id="amt_google0001",
            assistant_id=playground.id,
            registration_id=server,
            remote_name="tool",
            canonical_id=f"{server}:tool",
            provider_name="gmail_tool",
            enabled=True,
        )
    )
    db.commit()
    del google.asked[:]
    path = f"/servers/{server}/sign-in"
    assert api(other, "POST", path, **begin).status_code == 403
    began = api(other, "POST", path, protected=True, **begin).json()["authorization_url"]
    back = google.visited(began)
    assert api(other, "POST", "/sign-in/complete", **back).status_code == 403
    assert google.asked == [], "the code was spent"
    assert api(other, "DELETE", path).status_code == 403
    assert [one.owner_id for one in credentials(db)].count(other.id) == 1
    assert api(other, "DELETE", path, protected=True).status_code == 200


@pytest.mark.invariant("INV-TOL-21")
@pytest.mark.parametrize(
    "asked",
    [
        {"redirect_uri": "http://portal.example/back"},
        {"redirect_uri": "https://portal.example/back#there"},
        {"redirect_uri": "javascript:alert(1)"},
        {"redirect_uri": "https://ann@portal.example/back"},
        {"redirect_uri": RETURN, "scopes": []},
        {"redirect_uri": RETURN, "scopes": ["one two"]},
        {"redirect_uri": RETURN, "client_secret": "without-a-client", "other": 1},
    ],
)
def test_a_sign_in_ends_at_an_address_that_only_its_owner_can_read(api, google, make, asked):
    owner = make.user()
    server = registered(api, owner)
    answer = api(owner, "POST", f"/servers/{server}/sign-in", **asked)
    assert answer.status_code == 422
    assert "without-a-client" not in answer.text
    assert google.net.seen == []


# ------------------------------------------------------------------ while it lasts (INV-TOL-22)
@pytest.mark.invariant("INV-TOL-22")
def test_a_token_is_renewed_a_minute_before_its_end_and_once_for_all_who_need_it(
    api, google, net, db, make
):
    server = signed_in(api, make.user(), google)
    first = kept(db)["access_token"]
    ages(db, 90)
    assert called(db, net, server) == "done"
    assert sent(net) == [first] and len(google.asked) == 1

    ages(db, 50)
    del net.seen[:]
    assert [called(db, net, server) for _ in range(2)] == ["done", "done"]
    held = kept(db)
    assert sent(net) == [held["access_token"]] != [first]
    (asked,) = google.asked[1:]  # for two connections, each with several requests
    assert asked["grant_type"] == "refresh_token" and asked["resource"] == GMAIL
    # Google gives no other token to renew with: the first goes on, and so do the rights.
    assert held["refresh_token"] == google.grants[0].renewal == asked["refresh_token"]
    assert held["scope"] == " ".join(GOOGLES["servers"][GMAIL])
    assert held["ends"] > time.time() + 3000


def meets(service, monkeypatch, meanwhile):
    """Before Core learns the next token that the service made, *meanwhile* runs once, as another
    worker."""
    answer, told = service.answer, []

    def answers(path, request, body):
        made = answer(path, request, body)
        if b"grant_type=refresh_token" in body and not told:
            told.append(None)
            told[0] = meanwhile()
        return made

    monkeypatch.setattr(service, "answer", answers)
    return told


@pytest.mark.invariant("INV-TOL-22")
@pytest.mark.parametrize("left", [30, -5])
def test_one_call_renews_the_token_and_the_others_use_what_there_is(
    api, net, db, make, monkeypatch, left
):
    """The same token to renew with, sent twice, would end the sign-in at a service that gives a
    new one each time."""
    service = Service(
        net, "https://login.example", registration_endpoint="https://login.example/register"
    )
    service.rotates = True
    Server(net, "https://tools.example/mcp", service)
    server = signed_in(api, make.user(), service, "https://tools.example/mcp")
    first = kept(db)["access_token"]
    ages(db, left)
    run, waits, second = connection(db, net, server), threading.Event(), []
    monkeypatch.setattr(mcp_sign_in, "MOMENT", 0.01)
    sleep = asyncio.sleep

    async def waiting(seconds, *more):
        if seconds == 0.01:
            waits.set()
        return await sleep(seconds, *more)

    monkeypatch.setattr(mcp_sign_in.asyncio, "sleep", waiting)
    other = threading.Thread(target=lambda: second.append(_call_tool(run).content))

    def another_worker():
        other.start()
        if left > 0:  # its token still works, and it does not wait
            other.join(20)
            return list(second)
        assert waits.wait(20), "nobody waits for the renewal"
        return list(second)

    meanwhile = meets(service, monkeypatch, another_worker)
    assert _call_tool(run).content == "done"
    other.join(20)
    assert second == ["done"] and meanwhile == [["done"] if left > 0 else []]
    assert len(service.asked) == 2 and service.grants[0].stands
    renewed = kept(db)["access_token"]
    assert sent(net, "https://tools.example/mcp") == [first, renewed] if left > 0 else [renewed]
    assert kept(db)["refresh_token"] == service.grants[0].renewal


@pytest.mark.invariant("INV-TOL-22")
def test_two_calls_that_find_the_same_token_over_renew_it_once(api, net, db, make, monkeypatch):
    service = Service(
        net, "https://login.example", registration_endpoint="https://login.example/register"
    )
    service.rotates = True
    Server(net, "https://tools.example/mcp", service)
    server = signed_in(api, make.user(), service, "https://tools.example/mcp")
    ages(db, -5)
    run, both, told = connection(db, net, server), threading.Barrier(2), []
    read, change, turn = run.service._sign_in, run.service._change_sign_in, threading.Lock()
    monkeypatch.setattr(mcp_sign_in, "MOMENT", 0.01)

    def read_together(**which):
        held = read(**which)
        if held.ends < time.time() and not held.renewing:
            both.wait(20)
        return held

    def changed(*which, **more):
        with turn:  # MySQL locks the row (test_mysql_meetings.py), SQLite does not
            return change(*which, **more)

    monkeypatch.setattr(run.service, "_sign_in", read_together)
    monkeypatch.setattr(run.service, "_change_sign_in", changed)
    calls = [
        threading.Thread(target=lambda: told.append(_call_tool(run).content)) for _ in range(2)
    ]
    for one in calls:
        one.start()
    for one in calls:
        one.join(20)
    assert told == ["done", "done"]
    assert len(service.asked) == 2 and service.grants[0].stands


@pytest.mark.invariant("INV-TOL-22")
@pytest.mark.parametrize("does", ["signs out", "signs in again"])
def test_a_renewal_does_not_undo_what_the_owner_does_meanwhile(
    api, google, net, db, make, monkeypatch, does
):
    owner = make.user()
    server = signed_in(api, owner, google)
    ages(db, -5)
    path = f"/servers/{server}/sign-in"

    def meanwhile():
        if does == "signs out":
            return api(owner, "DELETE", path).json()
        back = google.visited(started(api, owner, server), account="bob")
        assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
        return kept(db)

    done = meets(google, monkeypatch, meanwhile)
    told, calls = called(db, net, server), net.servers["gmailmcp.googleapis.com"].calls
    if does == "signs out":
        assert done == [{"revoked": True}] and credentials(db) == []
        assert told == failed(text("needed")) and calls == [None] and sent(net) == []
    else:
        assert done == [kept(db)]
        assert told == "done" and calls == ["bob"]


@pytest.mark.invariant("INV-TOL-22")
def test_a_worker_that_was_lost_while_it_renewed_holds_up_nobody_for_long(
    api, google, net, db, make
):
    server = signed_in(api, make.user(), google)
    (row,) = credentials(db)
    service = CredentialService()
    lost = service.decrypt_payload(row.encrypted_payload)
    lost |= {"ends": time.time() - 1, "renewing": time.time() + 0.5}
    row.encrypted_payload = service.encrypt_payload(lost)
    db.commit()
    began = time.time()
    assert called(db, net, server) == "done"
    assert time.time() >= min(lost["renewing"], began + 0.5)
    assert kept(db)["renewing"] == 0


@pytest.mark.invariant("INV-TOL-22")
def test_a_token_that_the_server_refuses_early_is_renewed_and_the_request_repeated(
    api, google, net, db, make
):
    server = signed_in(api, make.user(), google)
    gmail = net.servers["gmailmcp.googleapis.com"]
    gmail.only_calls = False
    google.tokens.clear()
    assert called(db, net, server) == "done"
    assert gmail.calls == ["ann"] and len(google.asked) == 2

    # Nothing that it is sent is good enough: it is asked no more than twice for one request.
    gmail.only_calls, token = True, google._token
    google.tokens.clear()
    google._token = lambda form: (200, token(form)[1] | {"access_token": "of-no-use"})
    del net.seen[:], gmail.calls[:], google.asked[:]
    assert called(db, net, server) == failed(mcp_sign_in.TOKEN_REFUSED)
    assert gmail.calls == [None, None] and len(google.asked) == 1


@pytest.mark.invariant("INV-TOL-22")
def test_a_sign_in_outlives_a_service_that_cannot_be_asked(api, google, net, db, make):
    owner = make.user()
    server = signed_in(api, owner, google)
    google.failure = 503
    ages(db, 30)
    assert called(db, net, server) == "done"  # with the token that it has
    assert kept(db)["renewing"] == 0, "the next call would wait for a renewal that is over"
    ages(db, -5)
    assert called(db, net, server) == failed(text("unavailable"))
    answer = api(owner, "GET", f"/servers/{server}/tools")
    assert refused(answer) == (503, "unavailable")
    google.failure = None
    # An operator whose file is gone, or whose secret is wrong, ends nobody's sign-in.
    file = google.file.read_text()
    google.file.unlink()
    assert called(db, net, server) == failed(text("unavailable"))
    google.file.write_text(file.replace("the-operators-secret", "mistyped"))
    assert called(db, net, server) == failed(text("unavailable"))
    google.file.write_text(file)
    assert api(owner, "GET", f"/servers/{server}/sign-in").json()["signed_in"] is True
    assert called(db, net, server) == "done"


@pytest.mark.invariant("INV-TOL-22")
@pytest.mark.parametrize("why", ["taken back", "another client"])
def test_a_sign_in_that_its_service_ends_is_asked_for_again(api, google, net, db, make, why):
    owner = make.user()
    server = signed_in(api, owner, google)
    ages(db, -5)
    if why == "taken back":  # by the owner, in the settings of their Google account
        google.grants[0].stands = False
    else:  # the operator has made a new one: what the former was given is of no use to it
        google.file.write_text(json.dumps([GOOGLES | {"client_id": "new"}]))
    assert called(db, net, server) == failed(text("ended"))
    del google.asked[:]
    assert called(db, net, server) == failed(text("ended"))
    assert refused(api(owner, "GET", f"/servers/{server}/tools")) == (409, "ended")
    assert google.asked == [], "the service was asked again"
    held = kept(db)
    assert held["ended"] and held["access_token"] is held["refresh_token"] is None
    status = api(owner, "GET", f"/servers/{server}/sign-in").json()
    assert (status["signed_in"], status["ended"]) == (False, True)

    google.knows("new", GOOGLES["client_secret"], RETURN)
    back = google.visited(started(api, owner, server))
    assert api(owner, "POST", "/sign-in/complete", **back).json()["signed_in"] is True
    assert called(db, net, server) == "done"
    assert len(credentials(db)) == 1


@pytest.mark.invariant("INV-TOL-22")
def test_a_run_that_goes_on_learns_that_a_sign_in_has_ended(api, google, net, db, make):
    server = signed_in(api, make.user(), google)

    def taken_back():
        google.grants[0].stands = False

    told = in_a_run(connection(db, net, server), taken_back, lambda: None)
    assert told == ["done", failed(text("ended")), failed(text("ended"))]


@pytest.mark.invariant("INV-TOL-22")
def test_a_sign_in_that_cannot_be_renewed_lasts_as_long_as_its_token(api, google, net, db, make):
    owner = make.user()
    google.gives_renewal = False
    server = signed_in(api, owner, google)
    ages(db, 30)
    assert called(db, net, server) == "done"
    assert api(owner, "GET", f"/servers/{server}/sign-in").json()["signed_in"] is True
    ages(db, -5)
    assert called(db, net, server) == failed(text("ended"))
    status = api(owner, "GET", f"/servers/{server}/sign-in").json()
    assert (status["signed_in"], status["ended"]) == (False, True)
    assert len(google.asked) == 1


@pytest.mark.invariant("INV-TOL-22")
def test_a_call_learns_what_its_owner_has_to_do(api, google, net, db, make):
    owner = make.user()
    gmail = net.servers["gmailmcp.googleapis.com"]
    server = registered(api, owner)
    assert called(db, net, server) == failed(text("needed"))
    assert api(owner, "GET", f"/servers/{server}/tools").status_code == 200  # Google lists them
    gmail.only_calls = False
    assert called(db, net, server) == failed(text("needed"))
    assert refused(api(owner, "GET", f"/servers/{server}/tools")) == (409, "needed")

    gmail.needs = f"{RIGHTS}gmail.compose"
    back = google.visited(started(api, owner, server, scopes=READS))
    assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
    assert called(db, net, server) == failed(text("scope"))
    # What an owner did not allow, although they were asked for it, is missing from the answer.
    back = google.visited(started(api, owner, server), allows=READS)
    assert api(owner, "POST", "/sign-in/complete", **back).json()["scopes"] == READS
    back = google.visited(started(api, owner, server))
    assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
    assert called(db, net, server) == "done"

    token = {"type": "bearer", "token": "out-of-date"}
    bearer = registered(api, owner, f"{GMAIL}/", auth=token)
    answer = api(owner, "GET", f"/servers/{bearer}/tools")
    assert answer.status_code == 502
    assert answer.json()["detail"].endswith(mcp_sign_in.TOKEN_REFUSED)


@pytest.mark.invariant("INV-TOL-22")
def test_a_call_that_a_person_has_to_approve_first_says_so(api, google, net, db, make):
    """Google asks the person before a mail is sent, a file is shared or a guest is invited. The
    model read that something had failed on the platform's side, and could try for ever."""
    server = signed_in(api, make.user(), google)
    gmail = net.servers["gmailmcp.googleapis.com"]
    gmail.misses = {"elicitation": {"form": {}}}
    told = in_a_run(connection(db, net, server), lambda: setattr(gmail, "misses", None))
    assert told == [failed(WANTS_APPROVAL), "done"]
    assert gmail.calls == ["ann", "ann"], "the call was repeated"
    # Another thing that a client can lack is no approval.
    for gmail.misses in ({"sampling": {}}, {}):
        assert "approved" not in called(db, net, server)


@pytest.mark.invariant("INV-TOL-22")
def test_a_sign_out_counts_at_once_in_a_run_that_goes_on(api, google, net, db, make):
    owner = make.user()
    server = signed_in(api, owner, google)
    token = kept(db)["access_token"]
    path = f"/servers/{server}/sign-in"

    def signs_out():
        assert api(owner, "DELETE", path).json() == {"revoked": True}
        del net.seen[:]

    def signs_in_again():
        back = google.visited(started(api, owner, server))
        assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200

    told = in_a_run(connection(db, net, server), signs_out, lambda: None)
    assert told == ["done", failed(text("needed")), failed(text("needed"))]
    assert token not in str(net.seen)
    # Signed in again in the place of the former, the Run goes on with the new one.
    signs_in_again()
    assert in_a_run(connection(db, net, server), signs_in_again) == ["done", "done"]
    assert len(google.grants) == 3

    # Signed out while a server refuses the token: the request that is repeated has none.
    token, gmail = kept(db)["access_token"], net.servers["gmailmcp.googleapis.com"]
    refusal = gmail.refusal

    def meanwhile(request, body):
        if token in request.headers.get("authorization", "") and b'"tools/call"' in body:
            signs_out()
        return refusal(request, body)

    gmail.refusal = meanwhile
    assert called(db, net, server) == failed(text("needed"))
    assert token not in str(net.seen)


@pytest.mark.invariant("INV-TOL-22")
def test_a_sign_in_counts_at_once_in_a_run_that_goes_on(api, google, net, db, make):
    """The Run's tool is the one that Core makes of what the Assistant has."""
    owner, service = make.user(), McpRegistrationService()
    assistant, server = make.assistant(owner), registered(api, owner)
    db.commit()
    tool = validator.AssistantMcpToolsAttach(server_id=server, tools=["tool"])
    whose = {"assistant_id": assistant.id, "user_id": owner.id}
    asyncio.run(service.attach_tools(attachment=tool, **whose))
    (executor,) = service.build_runtime_executors(assistant_id=assistant.id)

    def signs_in():
        back = google.visited(started(api, owner, server))
        assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200

    def signs_out():
        assert api(owner, "DELETE", f"/servers/{server}/sign-in").status_code == 200

    steps = (signs_in, signs_out, signs_in)
    told = in_a_run(connection(db, net, server), *steps, executor=executor)
    needed = f"ERROR: MCP tool '{executor.provider_name}' failed: {text('needed')}."
    assert told == [needed, "done", needed, "done"]
    # Without a sign-in a request goes as anybody's, once: some servers let everybody in.
    assert net.servers["gmailmcp.googleapis.com"].calls == [None, "ann", None, "ann"]


@pytest.mark.invariant("INV-TOL-22")
def test_a_sign_in_that_cannot_be_read_is_none(api, google, net, db, make):
    """Core's key for it is lost, for one."""
    owner = make.user()
    server = signed_in(api, owner, google)
    (row,) = credentials(db)
    row.encrypted_payload = "nonsense"
    db.commit()
    assert called(db, net, server) == failed(text("needed"))
    assert not api(owner, "GET", f"/servers/{server}/sign-in").json()["signed_in"]
    back = google.visited(started(api, owner, server))
    assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
    assert called(db, net, server) == "done"


@pytest.mark.invariant("INV-TOL-22")
@pytest.mark.parametrize("way", ["none", "bearer", "sign-in"])
def test_a_run_learns_why_a_server_does_not_open_a_connection(api, google, net, db, make, way):
    """The model read the name of an exception of the MCP library, and its owner nothing else."""
    owner = make.user()
    net.servers["gmailmcp.googleapis.com"].only_calls = False
    if way == "sign-in":
        server, reason = signed_in(api, owner, google), text("ended")
        google.grants[0].stands = False
    elif way == "bearer":
        token = {"type": "bearer", "token": "out-of-date"}
        server, reason = registered(api, owner, auth=token), mcp_sign_in.TOKEN_REFUSED
    else:
        server, reason = registered(api, owner), text("needed")
    assert in_a_run(connection(db, net, server), lambda: None) == [failed(reason)] * 2


@pytest.mark.invariant("INV-TOL-22")
def test_a_token_that_was_made_for_a_cancelled_call_is_kept(
    api, google, net, db, make, monkeypatch
):
    server = signed_in(api, make.user(), google)
    ages(db, -5)
    run, asked, answers = connection(db, net, server), threading.Event(), threading.Event()
    meets(google, monkeypatch, lambda: asked.set() or answers.wait(20))

    async def cancelled():
        call = asyncio.create_task(_executor(run).execute(_remote_call()))
        assert await asyncio.to_thread(asked.wait, 20)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        answers.set()
        while kept(db)["renewing"]:
            await asyncio.sleep(0.01)

    asyncio.run(asyncio.wait_for(cancelled(), 15))
    assert kept(db)["access_token"] in google.tokens and kept(db)["ends"] > time.time()
    assert called(db, net, server) == "done"
    assert len(google.asked) == 2


@pytest.mark.invariant("INV-TOL-22")
def test_no_secret_of_a_sign_in_reaches_the_log_or_an_answer(api, google, net, db, make, caplog):
    caplog.set_level(logging.DEBUG)
    owner = make.user()
    server = registered(api, owner)
    address = started(api, owner, server)
    back = google.visited(address)
    told = [api(owner, "POST", "/sign-in/complete", **back).text]
    ages(db, 30)
    told.append(called(db, net, server))
    held = kept(db)
    google.grants[0].stands = False
    ages(db, -5)
    told += [called(db, net, server), api(owner, "GET", f"/servers/{server}/sign-in").text]
    told.append(api(owner, "DELETE", f"/servers/{server}/sign-in").text)
    secret = [*google.tokens, held["refresh_token"], back["code"], back["state"]]
    secret += [GOOGLES["client_secret"], *(form.get("code_verifier") for form in google.asked[:1])]
    written = caplog.text + "".join(told)
    assert [one for one in secret if one in written] == []


# ------------------------------------------------------------------- its end (INV-TOL-23)
@pytest.mark.invariant("INV-TOL-23")
@pytest.mark.parametrize("way", ["signs out", "deletes the server"])
def test_a_sign_in_ends_at_its_service_too(api, google, net, db, make, way):
    owner = make.user()
    server = signed_in(api, owner, google)
    path = f"/servers/{server}" + ("/sign-in" if way == "signs out" else "")
    answer = api(owner, "DELETE", path)
    if way == "signs out":
        assert (answer.status_code, answer.json()) == (200, {"revoked": True})
        status = api(owner, "GET", path).json()
        assert status == {"signed_in": False, "ended": False, "issuer": None, "scopes": []}
        assert api(owner, "DELETE", path).json() == {"revoked": False}
    else:
        assert answer.status_code == 204
    assert credentials(db) == []
    assert not google.grants[0].stands


@pytest.mark.invariant("INV-TOL-23")
def test_a_sign_in_ends_here_where_its_service_cannot_be_asked(api, google, net, db, make):
    owner = make.user()
    server = signed_in(api, owner, google)
    google.failure = 503
    assert api(owner, "DELETE", f"/servers/{server}/sign-in").json() == {"revoked": False}
    assert credentials(db) == []
    google.failure = None
    del google.says["revocation_endpoint"]
    server = signed_in(api, owner, google, DRIVE)
    assert api(owner, "DELETE", f"/servers/{server}/sign-in").json() == {"revoked": False}
    assert credentials(db) == []


@pytest.mark.invariant("INV-TOL-23")
def test_signing_out_of_one_server_leaves_the_others_signed_in(api, google, net, db, make):
    """Google ends, with one token, all that the account allowed to the same client."""
    owner, other = make.user(), make.user()
    gmail, drive = signed_in(api, owner, google), signed_in(api, owner, google, DRIVE)
    theirs = signed_in(api, other, google, account="bob")
    assert api(owner, "DELETE", f"/servers/{gmail}/sign-in").json() == {"revoked": False}
    assert called(db, net, drive) == "done"
    assert api(owner, "DELETE", f"/servers/{drive}/sign-in").json() == {"revoked": True}
    assert [grant.stands for grant in google.grants] == [False, False, True]
    assert called(db, net, theirs) == "done"

    # Of a sign-in that is over, there is nothing left to spare.
    gmail, drive = signed_in(api, owner, google), signed_in(api, owner, google, DRIVE)
    over = db.get(Credential, db.get(McpServerRegistration, gmail).credential_id)
    service = CredentialService()
    held = service.decrypt_payload(over.encrypted_payload) | {"ended": True}
    over.encrypted_payload = service.encrypt_payload(held)
    db.commit()
    assert api(owner, "DELETE", f"/servers/{drive}/sign-in").json() == {"revoked": True}


@pytest.mark.invariant("INV-TOL-23")
def test_a_sign_in_that_another_takes_the_place_of_ends(api, google, net, db, make):
    owner = make.user()
    server = signed_in(api, owner, google)
    back = google.visited(started(api, owner, server, scopes=READS))
    assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
    # Its end at Google would be the end of the new one.
    assert [grant.stands for grant in google.grants] == [True, True]
    assert called(db, net, server) == "done"

    service = Service(
        net, "https://login.example", registration_endpoint="https://login.example/register"
    )
    Server(net, "https://tools.example/mcp", service)
    server = signed_in(api, owner, service, "https://tools.example/mcp")
    back = service.visited(started(api, owner, server))
    assert api(owner, "POST", "/sign-in/complete", **back).status_code == 200
    assert [grant.stands for grant in service.grants] == [False, True]
    assert called(db, net, server) == "done"


@pytest.mark.invariant("INV-TOL-23")
@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside another"])
def test_what_cannot_be_kept_is_given_back(api, google, net, db, make, monkeypatch, beside):
    """But not where that ends another sign-in of the owner's."""
    owner = make.user()
    drive = signed_in(api, owner, google, DRIVE) if beside else None
    server = registered(api, owner)
    back, token = google.visited(started(api, owner, server)), google._token

    def deleted_meanwhile(form):
        if form["grant_type"] == "authorization_code":
            db.query(McpServerRegistration).filter(McpServerRegistration.id == server).delete()
            db.commit()
        return token(form)

    monkeypatch.setattr(google, "_token", deleted_meanwhile)
    answer = api(owner, "POST", "/sign-in/complete", **back)
    assert answer.status_code == 404
    assert len(credentials(db)) == len(google.grants) - 1 == beside
    assert [grant.stands for grant in google.grants] == ([True, True] if beside else [False])
    assert not beside or called(db, net, drive) == "done"


@pytest.mark.invariant("INV-TOL-23")
def test_a_sign_in_is_left_at_its_service_where_the_others_are_not_known(
    api, google, net, db, make, monkeypatch
):
    """Nobody has its tokens any more, and the owner's other sign-ins may hang on it. What the
    owner asked for is done all the same."""
    owner = make.user()
    gmail, drive = signed_in(api, owner, google), signed_in(api, owner, google, DRIVE)

    def unreadable(self, **_):
        raise OperationalError("SELECT", {}, Exception("gone"))

    with monkeypatch.context() as patch:
        patch.setattr(CredentialService, "resolve_all", unreadable)
        answer = api(owner, "DELETE", f"/servers/{gmail}/sign-in")
        assert (answer.status_code, answer.json()) == (200, {"revoked": False})
        assert api(owner, "DELETE", f"/servers/{gmail}").status_code == 204
    assert called(db, net, drive) == "done"

    # The key for what Core stores is lost while the service is asked.
    server, token = registered(api, owner), google._token
    back = google.visited(started(api, owner, server))

    def lost_meanwhile(form):
        monkeypatch.delenv("PROJECT_DAVID_CREDENTIAL_KEY")
        return token(form)

    monkeypatch.setattr(google, "_token", lost_meanwhile)
    answer = api(owner, "POST", "/sign-in/complete", **back)
    assert answer.status_code == 503
    assert answer.json()["detail"] == "MCP credential storage is unavailable"
    assert google.grants[-1].stands


@pytest.mark.invariant("INV-TOL-23")
def test_the_sign_ins_of_an_account_that_is_erased_end_at_their_services(
    api, google, net, db, make, erase, monkeypatch
):
    service = Service(
        net, "https://login.example", registration_endpoint="https://login.example/register"
    )
    Server(net, "https://tools.example/mcp", service)
    owner, other = make.user(), make.user()
    signed_in(api, owner, google)
    signed_in(api, owner, service, "https://tools.example/mcp")
    theirs = signed_in(api, other, google, account="bob")
    # One that cannot be read, because its key is gone, does not keep the others from their end.
    lost = {"id": "cred_0", "owner_id": owner.id, "kind": "mcp_sign_in"}
    db.add(Credential(**lost, encrypted_payload="nonsense", encryption_version=1))
    db.commit()
    threads = []

    def noted(**kwargs):
        threads.append(threading.Thread(**kwargs))
        return threads[-1]

    monkeypatch.setattr(mcp_sign_in, "threading", SimpleNamespace(Thread=noted))
    assert erase(owner.id) == (204, None)
    assert [one.id for one in db.query(McpServerRegistration)] == [theirs]
    for one in threads:
        one.join(20)
        assert one.daemon, "it would hold up the end of the process"
    assert [grant.stands for grant in google.grants + service.grants] == [False, True, False]
