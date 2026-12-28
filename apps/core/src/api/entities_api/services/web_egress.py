"""Policy-checked, address-pinned HTTP for the web reader (process invariant PI-06).

The browser container shares a network with Core's databases and internal services, so it
must never open a connection on a model's behalf. The web reader intercepts every request of
a page read, the first navigation included, and fetches it here instead:

* only ``http`` and ``https`` URLs without credentials or ambiguous hosts (``origin``);
* every DNS answer for the host must be a public address (``resolve_public_destination``),
  and one checked address is pinned per origin for the whole read, so DNS rebinding cannot
  move a later request to an internal address;
* the connection goes to the pinned address with the original Host header and TLS name;
* redirects are followed here, each hop checked like the first, and the browser is never
  handed a redirect (Playwright lets the browser follow a redirect without interception);
* each response, and the read as a whole, is bounded in size and in number of requests;
* every connection is a tunnel of the agent egress plane (spec 017), which checks the pinned
  address again, bounds the read's connections per owner and per Run, and records each one.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable, Mapping, Optional
from urllib.parse import urljoin

import httpx

from src.api.entities_api.services.agent_egress_client import (
    current_run,
    httpx_transport,
)
from src.api.entities_api.services.outbound_network_policy import (
    OutboundPolicyError,
    origin,
    resolve_public_destination,
)
from src.api.entities_api.utilities.content_free_log import content_free

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_REDIRECTS = 10
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_READ_BYTES = 50 * 1024 * 1024
MAX_REQUESTS = 400
REQUEST_TIMEOUT_SECONDS = 20.0
RESOLUTION_TIMEOUT_SECONDS = 10.0

# Never forwarded from the browser: hop-by-hop headers, the authority (set from the pinned
# origin), cookies (kept in the read's own jar) and content coding (chosen and decoded here).
_REQUEST_HEADERS_DROPPED = frozenset(
    {
        "accept-encoding",
        "connection",
        "content-length",
        "cookie",
        "host",
        "keep-alive",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Never handed to the browser: framing that no longer matches the decoded body, cookies,
# redirect targets, and headers that would make the browser upgrade or connect on its own.
_RESPONSE_HEADERS_DROPPED = frozenset(
    {
        "alt-svc",
        "connection",
        "content-encoding",
        "content-length",
        "keep-alive",
        "location",
        "proxy-authenticate",
        "set-cookie",
        "strict-transport-security",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


@dataclass(frozen=True)
class EgressResponse:
    """A fetched response: the URL it finally came from, its status, headers and body."""

    url: str
    status: int
    headers: dict[str, str]
    body: bytes


def request_key(url: str) -> tuple[str, bytes, Optional[int], bytes]:
    """Identify a URL as a browser requests it: no fragment, default port and path filled."""
    parsed = httpx.URL(url)
    return parsed.scheme, parsed.raw_host, parsed.port, parsed.raw_path


class PinnedWebEgress:
    """The only network path of one page read; see the module docstring."""

    def __init__(
        self, *, owner_id: Optional[str] = None, run_id: Optional[str] = None
    ) -> None:
        # Whose read this is, for the agent egress plane: the Run is the one whose tool call
        # starts the read (the browser's requests arrive later, from other tasks).
        self._owner_id = owner_id
        self._run_id = run_id if run_id is not None else current_run()
        self._pins: dict[tuple[str, str, int], str] = {}
        self._clients: dict[tuple[str, str, int], httpx.AsyncClient] = {}
        self._cookies = httpx.Cookies()
        self._pin_locks: dict[tuple[str, str, int], asyncio.Lock] = {}
        self._requests = 0
        self._bytes = 0
        self._closed = False

    async def __aenter__(self) -> "PinnedWebEgress":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        self._closed = True
        clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            try:
                await client.aclose()
            except Exception:  # cleanup never masks the outcome of the read
                pass

    async def fetch(
        self,
        method: str,
        url: str,
        headers: Optional[Mapping[str, str]] = None,
        body: Optional[bytes] = None,
        per_hop: Optional[Callable[[str], Mapping[str, str]]] = None,
    ) -> EgressResponse:
        """Fetch *url* under the policy, following redirects here; never return one.

        ``per_hop`` gives the headers that depend on where a request goes: it is asked again
        for the address of every redirect.
        """
        forwarded = {
            name: value
            for name, value in (headers or {}).items()
            if name.lower() not in _REQUEST_HEADERS_DROPPED
        }
        for _hop in range(MAX_REDIRECTS + 1):
            chosen = per_hop(url) if per_hop else {}
            response, location = await self._send(
                method, url, {**forwarded, **chosen}, body
            )
            if location is None:
                return response
            if response.status == 303 or (
                response.status in (301, 302) and method == "POST"
            ):
                method = "HEAD" if method == "HEAD" else "GET"
                body = None
                forwarded = {
                    name: value
                    for name, value in forwarded.items()
                    if not name.lower().startswith("content-")
                }
            next_url = urljoin(url, location)
            if origin(next_url) != origin(url):
                forwarded = {
                    name: value
                    for name, value in forwarded.items()
                    if name.lower() != "authorization"
                }
            url = next_url
        raise OutboundPolicyError("Too many redirects")

    async def _send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: Optional[bytes],
    ) -> tuple[EgressResponse, Optional[str]]:
        """One hop: check and pin the origin, then request the pinned address."""
        target = origin(url)
        if self._closed:
            raise OutboundPolicyError("The web read has ended")
        if self._requests >= MAX_REQUESTS:
            raise OutboundPolicyError("Web read request budget exhausted")
        self._requests += 1
        address = await self._pinned_address(target)
        # Cookies and redirects are judged against the URL the page asked for; only the
        # connection itself goes to the pinned address.
        logical = httpx.Request(method, url)
        scheme, _host, port = target
        host = logical.url.raw_host.decode("ascii")  # IDNA form, as sent on the wire
        authority = f"[{host}]" if ":" in host else host
        if port != (443 if scheme == "https" else 80):
            authority = f"{authority}:{port}"
        self._cookies.set_cookie_header(logical)
        outgoing = {**headers, "Host": authority, "Accept-Encoding": "gzip, deflate"}
        if "cookie" in logical.headers:
            outgoing["Cookie"] = logical.headers["cookie"]
        request = httpx.Request(
            method,
            logical.url.copy_with(host=address),
            headers=outgoing,
            content=body,
            extensions={
                "sni_hostname": host,
                "timeout": httpx.Timeout(REQUEST_TIMEOUT_SECONDS).as_dict(),
            },
        )
        with content_free():
            response = await self._client(target).send(request, stream=True)
        try:
            self._cookies.extract_cookies(
                httpx.Response(
                    response.status_code, headers=response.headers, request=logical
                )
            )
            location = None
            if response.status_code in REDIRECT_STATUSES:
                location = response.headers.get("location")
            data = bytearray()
            if location is None:
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if (
                        len(data) > MAX_RESPONSE_BYTES
                        or self._bytes + len(data) > MAX_READ_BYTES
                    ):
                        raise OutboundPolicyError("Web response too large")
        finally:
            await response.aclose()
        self._bytes += len(data)
        answer = EgressResponse(
            url=str(logical.url),
            status=response.status_code,
            headers={
                name: value
                for name, value in response.headers.items()
                if name.lower() not in _RESPONSE_HEADERS_DROPPED
            },
            body=bytes(data),
        )
        return answer, location

    async def _pinned_address(self, target: tuple[str, str, int]) -> str:
        """Resolve and check an origin once per read; later requests reuse the address.

        Each origin has its own lock, so a slow name never holds up the other origins.
        """
        async with self._pin_locks.setdefault(target, asyncio.Lock()):
            address = self._pins.get(target)
            if address is None:
                address = await asyncio.wait_for(
                    resolve_public_destination(target),
                    timeout=RESOLUTION_TIMEOUT_SECONDS,
                )
                self._pins[target] = address
            return address

    def _client(self, target: tuple[str, str, int]) -> httpx.AsyncClient:
        # One client per origin: connections are never pooled across host names that
        # share an address, so each TLS session keeps the name it was verified for.
        client = self._clients.get(target)
        if client is None:
            client = httpx.AsyncClient(
                transport=httpx_transport(
                    purpose="web",
                    target=target,
                    owner_id=self._owner_id,
                    run_id=self._run_id,
                ),
                trust_env=False,
                follow_redirects=False,
            )
            self._clients[target] = client
        return client
