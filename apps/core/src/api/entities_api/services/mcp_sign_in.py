"""The way into an owner's own account behind an MCP server (spec 009, User Story 8; INV-TOL-21 to
INV-TOL-23).

Servers such as Google's for Gmail, Drive and Calendar act for a person, and take no token that the
person could copy. The person signs in, in a browser, at the service that the server names, and
allows what agents may do there: OAuth 2.1, as the Model Context Protocol asks for it (RFC 6750,
7009, 7591, 7636, 8414, 8707, 9207 and 9728). Core finds the service, makes the address for the
browser, changes the code that the browser brings back into tokens, keeps them, encrypted, for the
registration, and renews them in time. Only the registered server is sent the access token.

Each address of a service is a stranger's word, because the server names it: Core asks there as it
asks any MCP server, over the egress plane and only at public addresses. The clients by which a
service knows this deployment are the operator's (``MCP_SIGN_IN_CLIENTS_FILE``), each for the
servers and the rights that the operator lists with it. Without one, Core registers a client at the
service, where that is offered, or the owner brings their own.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from typing import Any
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx2
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    extract_field_from_www_auth,
    issuers_match,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url
from pydantic import TypeAdapter, ValidationError

from src.api.entities_api.orchestration.mcp_outbound_transport import (
    McpOutboundTransport,
    note,
)
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialService,
)
from src.api.entities_api.services.github_app import pkce_challenge
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    operator_origins,
    origin,
)
from src.api.entities_api.services.request_activity import create_account_task

logger = logging.getLogger(__name__)

#: The operator's clients at sign-in services: a JSON file, because it holds their secrets.
CLIENTS_SETTING = "MCP_SIGN_IN_CLIENTS_FILE"
#: The kind of the encrypted credential in which a registration keeps its sign-in.
KIND = "mcp_sign_in"
#: The name under which Core registers a client: the service shows it to the owner.
CLIENT_NAME = "Project David"
#: How long an owner has to sign in, and under which key the start of it waits.
SIGN_IN_SECONDS = 600
STATE_PREFIX = "mcp:sign-in:"
#: One request to a service, and all that it takes to find one.
REQUEST_SECONDS = 10.0
SEARCH_SECONDS = 20.0
MAX_ANSWER_BYTES = 256 * 1024
#: A token is renewed this long before its end, by one call at a time, which has this long.
RENEWED_BEFORE = 60.0
RENEWAL_SECONDS = 30.0
#: How often a call that waits for another's renewal looks for it.
MOMENT = 0.2

#: What some services ask of a browser's address before they give a token that can be renewed.
LASTING = {
    "https://accounts.google.com": {"access_type": "offline", "prompt": "consent"}
}

#: How a client that has a secret proves itself to a service, in the order of preference.
SECRET_METHODS = ("client_secret_post", "client_secret_basic")

#: Why an owner is not signed in, for them and for the model. None names an account or a token.
REFUSALS = {
    "not_offered": (409, "This MCP server names no service to sign in at"),
    "unusable": (
        409,
        "The sign-in service of this MCP server cannot be used: what it says of itself is "
        "missing, contradicts itself or lacks PKCE",
    ),
    "no_client": (
        409,
        "The sign-in service of this MCP server does not know this platform: a client of your "
        "own is needed",
    ),
    "has_access": (
        409,
        "This registration has another way in: a token, or a role of an AWS account",
    ),
    "scopes": (422, "The platform's client may not ask for these scopes"),
    "redirect": (422, "The platform's client may not send a browser back there"),
    "state": (400, "This sign-in is not valid, was used or has expired: start again"),
    "refused": (400, "The sign-in service refused the sign-in: start again"),
    "needed": (
        409,
        "The MCP server asks for a sign-in: the owner of this agent has to sign in to it",
    ),
    "ended": (
        409,
        "The sign-in to this MCP server has ended: the owner of this agent has to sign in again",
    ),
    "scope": (
        409,
        "The sign-in to this MCP server does not allow this: the owner of this agent has to "
        "sign in again and allow it",
    ),
    "unavailable": (
        503,
        "The sign-in service of this MCP server could not be asked",
    ),
}
#: Said of a server that refuses the token that was made or given for it.
TOKEN_REFUSED = "The MCP server does not accept the token of its owner"  # nosec B105


class SignInRefused(RuntimeError):
    """A sign-in that is not made or not used: ``code`` says why, in words of ``REFUSALS``."""

    def __init__(self, code: str) -> None:
        self.status, text = REFUSALS[code]
        super().__init__(text)
        self.code = code


def refusal(reason: str) -> SignInRefused | None:
    """The refusal whose text a call was given as the reason for which it got no response."""
    for code, (_status, text) in REFUSALS.items():
        if text == reason:
            return SignInRefused(code)
    return None


# -- the operator's clients -----------------------------------------------------------------------


@dataclass(frozen=True)
class PlatformClient:
    """One of the operator's clients: where it is known, and what it may be used for."""

    issuer: str
    client_id: str
    redirect_uris: tuple[str, ...]
    servers: dict[str, tuple[str, ...]]  # the scopes that it may ask for, by server
    client_secret: str | None = field(default=None, repr=False)


_CLIENTS = TypeAdapter(tuple[PlatformClient, ...])


def platform_clients() -> tuple[PlatformClient, ...]:
    """The operator's clients. A file that cannot be read gives none, and the log says so."""
    path = os.getenv(CLIENTS_SETTING, "").strip()
    if not path:
        return ()
    try:
        with open(path, encoding="utf-8") as file:
            return _CLIENTS.validate_json(file.read())
    except (OSError, ValueError) as exc:
        logger.error(
            "%s cannot be read (%s): no MCP server has a client of the platform's.",
            CLIENTS_SETTING,
            type(exc).__name__,
        )
        return ()


def _platform_client(server: str, issuer: str) -> PlatformClient | None:
    """The operator's client for one server. Its tokens would open the same account behind every
    server that names the same service, so it serves only those that the operator listed.
    """
    for one in platform_clients():
        if server in one.servers and issuers_match(one.issuer, issuer):
            return one
    return None


# -- finding the service of a server --------------------------------------------------------------


@dataclass(frozen=True)
class Service:
    """A sign-in service as it describes itself, and what the MCP server asks for there."""

    issuer: str
    authorize: str
    token: str
    register: str | None
    revoke: str | None
    methods: tuple[str, ...]  # by which a client proves itself to ``token``
    names_itself: bool  # in the address to which it sends the browser back (RFC 9207)
    offline: bool  # whether it knows the scope ``offline_access``
    resource: str
    scopes: tuple[str, ...]


def _texts(value: Any) -> tuple[str, ...]:
    """The texts of a list that a service wrote; whatever else it wrote holds none."""
    if not isinstance(value, list):
        return ()
    return tuple(one for one in value if isinstance(one, str))


@contextmanager
def _asking():
    """Whatever keeps a service from answering is the same to its caller."""
    try:
        yield
    except (httpx2.HTTPError, httpx2.StreamError, OutboundPolicyError, OSError):
        raise SignInRefused("unavailable") from None


async def _ask(
    method: str, url: str, owner_id: str, *, read: bool = True, **request: Any
) -> tuple[httpx2.Response, Any]:
    """One request to a service, or to the server that names it, and what the answer says in
    JSON. No redirect is followed, and a long answer is not read."""
    transport = McpOutboundTransport(url, owner_id=owner_id, max_bytes=MAX_ANSWER_BYTES)
    async with (
        asyncio.timeout(REQUEST_SECONDS),
        httpx2.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=REQUEST_SECONDS,
        ) as client,
        client.stream(method, url, **request) as response,
    ):
        try:
            said = json.loads(await response.aread()) if read else None
        except (ValueError, RecursionError):
            said = None
        return response, said


def _silent(response: httpx2.Response) -> bool:
    """Whether a service could not answer, rather than refused."""
    return response.status_code == 429 or response.status_code >= 500


async def _document(urls: Iterable[str], owner_id: str) -> dict[str, Any] | None:
    """What the first of some addresses says that holds a JSON object. Where one could not be
    asked, it is not known that there is none."""
    unknown = None
    for url in urls:
        try:
            with _asking():
                response, said = await _ask(
                    "GET", url, owner_id, headers={"Accept": "application/json"}
                )
        except SignInRefused as unavailable:
            unknown = unavailable
            continue
        if response.status_code == 200 and isinstance(said, dict):
            return said
        if _silent(response):
            unknown = SignInRefused("unavailable")
    if unknown:
        raise unknown
    return None


def _safe(address: Any) -> bool:
    """Whether a service may send a browser, or Core, there: HTTPS, or the operator's origin."""
    if not isinstance(address, str):
        return False
    try:
        target = origin(address)
    except OutboundPolicyError:
        return False
    return target[0] == "https" or target in dict(operator_origins())


def _described(said: Mapping[str, Any], issuer: str) -> dict[str, Any]:
    """What a service says of itself, once it is the one that was asked and is safe to use."""
    named = said.get("issuer")
    needed = [said.get("authorization_endpoint"), said.get("token_endpoint")]
    offered = [said.get("registration_endpoint"), said.get("revocation_endpoint")]
    if (
        not isinstance(named, str)
        or not issuers_match(named, issuer)
        or "S256" not in _texts(said.get("code_challenge_methods_supported"))
        or not all(map(_safe, needed))
        or not all(one is None or _safe(one) for one in offered)
    ):
        raise SignInRefused("unusable")
    return {
        "issuer": named,
        "authorize": needed[0],
        "token": needed[1],
        "register": offered[0],
        "revoke": offered[1],
        # RFC 8414: a service that says nothing of it takes HTTP Basic.
        "methods": _texts(said.get("token_endpoint_auth_methods_supported"))
        or ("client_secret_basic",),
        "names_itself": bool(
            said.get("authorization_response_iss_parameter_supported")
        ),
        "offline": "offline_access" in _texts(said.get("scopes_supported")),
    }


async def _find(server: str, owner_id: str) -> Service:
    # Asked without a sign-in, a server answers with the address of its own description and with
    # the rights that it wants. Google's asks for a sign-in only once a tool is called.
    with _asking():
        answer, _ = await _ask(
            "POST",
            server,
            owner_id,
            read=False,
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    named = wanted = None
    if answer.status_code == 401:
        named = extract_field_from_www_auth(answer, "resource_metadata")
        wanted = extract_field_from_www_auth(answer, "scope")

    described = await _document(
        build_protected_resource_metadata_discovery_urls(named, server), owner_id
    )
    resource = resource_url_from_server_url(server)
    if described is None:
        # The first version of the protocol: the server is its own sign-in service.
        issuer, described = urlunsplit(urlsplit(server)[:2] + ("", "", "")), {}
        places = build_oauth_authorization_server_metadata_discovery_urls(None, server)
    else:
        issuers = _texts(described.get("authorization_servers"))
        asked, resource = resource, described.get("resource")
        if (
            not issuers
            or not isinstance(resource, str)
            or not check_resource_allowed(asked, resource)
        ):
            raise SignInRefused("unusable")
        issuer = issuers[0]
        places = build_oauth_authorization_server_metadata_discovery_urls(
            issuer, server
        )
    said = await _document(places, owner_id)
    if said is None:
        raise SignInRefused("unusable" if described else "not_offered")
    return Service(
        **_described(said, issuer),
        resource=resource,
        scopes=(
            tuple(wanted.split())
            if wanted
            else _texts(described.get("scopes_supported"))
        ),
    )


async def find(server: str, owner_id: str) -> Service:
    """The sign-in service that an MCP server names."""
    try:
        async with asyncio.timeout(SEARCH_SECONDS):
            return await _find(server, owner_id)
    except TimeoutError:
        raise SignInRefused("unavailable") from None


# -- signing in -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class SignIn:
    """An owner's sign-in to one MCP server, as its registration keeps it.

    Of a client of the operator's it holds no secret. It is a flat object, equal to what is read
    back of it, so that a change can be refused that somebody else was faster with.
    """

    server: str
    resource: str
    issuer: str
    token: str
    revoke: str | None
    client_id: str
    method: str
    platform: bool
    scope: str
    client_secret: str | None = field(default=None, repr=False)
    access_token: str | None = field(default=None, repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    ends: float | None = None  # when the access token does
    renewing: float = 0.0  # until when a call has this one to renew
    ended: bool = False

    def status(self) -> dict[str, Any]:
        """What its owner is told of it."""
        over = self.ended or (
            not self.refresh_token
            and self.ends is not None
            and self.ends <= time.time()
        )
        return {
            "signed_in": not over,
            "ended": over,
            "issuer": self.issuer,
            "scopes": self.scope.split(),
        }


def _method(service: Service, client_secret: str | None) -> str:
    """How a client proves to a service that it is the one."""
    if not client_secret:
        return "none"
    return next(
        (one for one in SECRET_METHODS if one in service.methods), SECRET_METHODS[-1]
    )


def _with_tokens(sign_in: SignIn, said: Any) -> SignIn | None:
    """The sign-in with what the service gave for it, or None where that is no usable token."""
    try:
        given = OAuthToken.model_validate(said)
    except ValidationError:
        return None
    if not given.access_token or not all(
        33 <= ord(c) <= 126 for c in given.access_token
    ):
        return None
    return replace(
        sign_in,
        access_token=given.access_token,
        refresh_token=given.refresh_token or sign_in.refresh_token,
        ends=None if given.expires_in is None else time.time() + given.expires_in,
        scope=sign_in.scope if given.scope is None else given.scope,
        renewing=0.0,
    )


async def _asked(
    address: str, sign_in: SignIn, owner_id: str, **form: str
) -> tuple[httpx2.Response, Any]:
    """Ask the service something as the client of a sign-in."""
    secret, headers = sign_in.client_secret, {"Accept": "application/json"}
    if sign_in.platform:
        client = _platform_client(sign_in.server, sign_in.issuer)
        if client is None:
            raise SignInRefused("unavailable")
        if client.client_id != sign_in.client_id:
            # The operator has another client now, which cannot use what the former was given.
            raise SignInRefused("ended")
        secret = client.client_secret
    form["client_id"] = sign_in.client_id
    if sign_in.method == "client_secret_post":
        form["client_secret"] = secret or ""
    elif sign_in.method == "client_secret_basic":
        pair = f"{quote(sign_in.client_id, safe='')}:{quote(secret or '', safe='')}"
        headers["Authorization"] = f"Basic {base64.b64encode(pair.encode()).decode()}"
    with _asking():
        answer = await _ask("POST", address, owner_id, data=form, headers=headers)
    said = answer[1]
    if isinstance(said, dict) and said.get("error") in (
        "invalid_client",
        "unauthorized_client",
    ):
        if sign_in.platform:
            logger.error(
                "A sign-in service does not accept the client that %s holds for it.",
                CLIENTS_SETTING,
            )
            raise SignInRefused("unavailable")
    return answer


async def _registered(
    service: Service, redirect_uri: str, scope: str, owner_id: str
) -> dict[str, Any]:
    """A client of Core's at a service that registers any (RFC 7591), for one sign-in."""
    if service.register is None:
        raise SignInRefused("no_client")
    asked = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": next(
            (one for one in SECRET_METHODS if one in service.methods), "none"
        ),
        "application_type": "web" if redirect_uri.startswith("https:") else "native",
    }
    with _asking():
        response, said = await _ask(
            "POST",
            service.register,
            owner_id,
            json=asked | ({"scope": scope} if scope else {}),
            headers={"Accept": "application/json"},
        )
    if _silent(response):
        raise SignInRefused("unavailable")
    try:
        client = OAuthClientInformationFull.model_validate(said)
    except ValidationError:
        raise SignInRefused("no_client") from None
    return {
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "method": client.token_endpoint_auth_method
        or _method(service, client.client_secret),
    }


def state_key(state: str) -> str:
    return STATE_PREFIX + hashlib.sha256(state.encode()).hexdigest()


@dataclass(frozen=True)
class Started:
    """A sign-in that waits for its owner: the address for their browser, and what ``complete``
    needs of it, which is kept under ``key`` until then."""

    authorization_url: str
    expires_at: float
    key: str
    record: dict[str, Any] = field(repr=False)


async def start(
    server: str,
    *,
    owner_id: str,
    server_id: str,
    redirect_uri: str,
    scopes: list[str] | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
) -> Started:
    """Begin an owner's sign-in to one of their servers, with the owner's own client, the
    operator's or one that Core registers."""
    service = await find(server, owner_id)
    platform = None if client_id else _platform_client(server, service.issuer)
    offered = platform.servers[server] if platform else service.scopes
    if platform and redirect_uri not in platform.redirect_uris:
        raise SignInRefused("redirect")
    if platform and not set(scopes or ()) <= set(offered):
        raise SignInRefused("scopes")
    asked = list(offered if scopes is None else scopes)
    extra = dict(LASTING.get(service.issuer, {}))
    if service.offline and "offline_access" not in asked:
        asked.append("offline_access")
        extra["prompt"] = "consent"
    scope = " ".join(asked)

    if platform:
        client = {
            "client_id": platform.client_id,
            "method": _method(service, platform.client_secret),
        }
    elif client_id:
        client = {
            "client_id": client_id,
            "client_secret": client_secret,
            "method": _method(service, client_secret),
        }
    else:
        client = await _registered(service, redirect_uri, scope, owner_id)
    sign_in = SignIn(
        server=server,
        resource=service.resource,
        issuer=service.issuer,
        token=service.token,
        revoke=service.revoke,
        platform=platform is not None,
        scope=scope,
        **client,
    )

    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    expires_at = time.time() + SIGN_IN_SECONDS
    query = {
        "response_type": "code",
        "client_id": sign_in.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "resource": service.resource,
        **({"scope": scope} if scope else {}),
        **extra,
    }
    page = urlsplit(service.authorize)
    joined = "&".join(filter(None, (page.query, urlencode(query))))
    return Started(
        authorization_url=urlunsplit(page._replace(query=joined, fragment="")),
        expires_at=expires_at,
        key=state_key(state),
        record={
            "owner_id": owner_id,
            "server_id": server_id,
            "expires_at": expires_at,
            "redirect_uri": redirect_uri,
            "verifier": verifier,
            "names_itself": service.names_itself,
            "sign_in": asdict(sign_in),
        },
    )


def pending(record: Mapping[str, Any] | None, owner_id: str) -> Mapping[str, Any]:
    """The start of a sign-in, for the owner who made it and while it lasts."""
    if (
        record is None
        or record["owner_id"] != owner_id
        or record["expires_at"] <= time.time()
    ):
        raise SignInRefused("state")
    return record


async def complete(
    record: Mapping[str, Any], *, owner_id: str, code: str, iss: str | None
) -> SignIn:
    """Change the code that the owner's browser brought back into the tokens of their sign-in."""
    sign_in = SignIn(**record["sign_in"])
    # The browser may bring the code of another service than the one it was sent to (RFC 9207).
    if iss != sign_in.issuer and (iss is not None or record["names_itself"]):
        raise SignInRefused("state")
    response, said = await _asked(
        sign_in.token,
        sign_in,
        owner_id,
        grant_type="authorization_code",
        code=code,
        redirect_uri=record["redirect_uri"],
        code_verifier=record["verifier"],
        resource=sign_in.resource,
    )
    if _silent(response):
        raise SignInRefused("unavailable")
    made = _with_tokens(sign_in, said) if response.status_code == 200 else None
    if made is None:
        raise SignInRefused("refused")
    return made


# -- while it lasts -------------------------------------------------------------------------------


async def renew(sign_in: SignIn, owner_id: str) -> SignIn:
    """The sign-in with its next access token."""
    response, said = await _asked(
        sign_in.token,
        sign_in,
        owner_id,
        grant_type="refresh_token",
        refresh_token=sign_in.refresh_token or "",
        resource=sign_in.resource,
    )
    renewed = _with_tokens(sign_in, said) if response.status_code == 200 else None
    if renewed is not None:
        return renewed
    # Only what the service says of the sign-in itself ends it: its owner took it back there, it
    # has run out, or their own client is gone.
    error = said.get("error") if isinstance(said, dict) else None
    over = error in ("invalid_grant", "invalid_client", "unauthorized_client")
    raise SignInRefused("ended" if over else "unavailable")


async def revoke(sign_in: SignIn, owner_id: str) -> bool:
    """End a sign-in at its service too, where that can be asked; says whether it did."""
    token = sign_in.refresh_token or sign_in.access_token
    if sign_in.revoke is None or token is None:
        return False
    try:
        response, _ = await _asked(sign_in.revoke, sign_in, owner_id, token=token)
    except SignInRefused:
        return False
    return response.status_code == 200


def end_later(owner_id: str) -> None:
    """An account is being erased: its sign-ins, read before they are deleted, end at their
    services too. Nothing waits for it."""
    try:
        kept = CredentialService().resolve_all(user_id=owner_id, expected_kind=KIND)
    except CredentialConfigurationError:
        return

    async def end() -> None:
        for one in kept:
            await revoke(SignIn(**one), owner_id)

    if kept:
        threading.Thread(target=lambda: asyncio.run(end()), daemon=True).start()


class SignedIn(httpx2.Auth):
    """Sends each request of one connection with the token of its owner's sign-in.

    The sign-in is read again for each: a sign-out and another sign-in count at once, and a token
    that one worker renewed serves them all. Where there is none, a request goes as anybody's.
    Some services take a token for the next one only once, and end the sign-in where it comes
    again, so one call at a time renews it, in whichever worker.
    """

    def __init__(
        self,
        owner_id: str,
        read: Callable[[], SignIn | None],
        change: Callable[[SignIn, SignIn], bool],
    ) -> None:
        self._owner_id = owner_id
        self._read = read
        self._change = change

    async def _renewed(self, kept: SignIn) -> SignIn | None:
        """Renew a sign-in, or find that another call is at it, or that its owner has taken it
        back or signed in again meanwhile (None): the next look says what there is."""
        mine = replace(kept, renewing=time.time() + RENEWAL_SECONDS)
        if not await asyncio.to_thread(self._change, kept, mine):
            return None
        try:
            new = await renew(mine, self._owner_id)
        except SignInRefused as refused:
            over = {"access_token": None, "refresh_token": None, "ended": True}
            left = replace(kept, **over) if refused.code == "ended" else kept
            await asyncio.to_thread(self._change, mine, left)
            raise
        return new if await asyncio.to_thread(self._change, mine, new) else None

    async def _token(self, refused: str | None = None) -> str | None:
        """The token to send: another than *refused*, and a minute before its end the next. None
        where the owner is not signed in."""
        while True:
            kept = await asyncio.to_thread(self._read)
            if kept is None:
                return None
            left = float("inf") if kept.ends is None else kept.ends - time.time()
            usable = kept.access_token not in (None, refused) and left > 0
            if usable and (left > RENEWED_BEFORE or not kept.refresh_token):
                return kept.access_token
            if not kept.refresh_token:
                raise SignInRefused("ended")
            if kept.renewing > time.time():
                if usable:
                    return kept.access_token
                await asyncio.sleep(MOMENT)
                continue
            # A call that is cancelled does not lose the token that the service gives for it: the
            # renewal goes on, as work of the account.
            renewal = create_account_task(self._owner_id, partial(self._renewed, kept))
            renewal.add_done_callback(lambda done: done.cancelled() or done.exception())
            try:
                renewed = await asyncio.shield(renewal)
            except SignInRefused as failed:
                if failed.code == "unavailable" and usable:
                    return kept.access_token
                raise
            if renewed is not None:
                return renewed.access_token

    async def _sign(
        self, request: httpx2.Request, refused: str | None = None
    ) -> str | None:
        try:
            token = await self._token(refused)
        except SignInRefused as why:
            note(REFUSALS[why.code][1])
            raise
        request.headers.pop("Authorization", None)
        if token is not None:
            request.headers["Authorization"] = f"Bearer {token}"
        return token

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        token = await self._sign(request)
        response = yield request
        if response.status_code == 401 and token is not None:
            # Taken back, or over before its time: the next one is tried, once.
            token = await self._sign(request, refused=token)
            response = yield request
        if response.status_code == 401:
            note(REFUSALS["needed"][1] if token is None else TOKEN_REFUSED)
        elif (
            response.status_code == 403
            and extract_field_from_www_auth(response, "error") == "insufficient_scope"
        ):
            note(str(SignInRefused("scope")))


def explain_401(reason: str) -> dict[str, list]:
    """Hooks of an HTTP client that give a call the reason for which a server asks who it is."""

    async def explain(response: httpx2.Response) -> None:
        if response.status_code == 401:
            note(reason)

    return {"response": [explain]}
