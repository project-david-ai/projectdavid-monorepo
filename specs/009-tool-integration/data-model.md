# Data model: Tool integration and outbound network

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`mcp_schemas.py`) and
Core's `outbound_network_policy.py`, `mcp_registration_service.py`,
`orchestration/mcp_outbound_transport.py` and `web_reader.py`. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md).

## Aggregates

### OutboundOrigin (value object)

`origin(url) -> (scheme, host, port)`: scheme `http` or `https`, a lower-cased plain host (IPv6
literals unbracketed), a port from 1 to 65535 (default 80 or 443). Rejected: credentials
(`user@`, `user:pass@`), backslash tricks, spaces, percent-encoded or control characters, a
missing host, any other scheme (INV-TOL-02).

`public_address(ip)` is true only for ordinary global unicast addresses; false for private,
carrier-grade NAT, loopback, link-local (including `169.254.169.254`), multicast, unspecified,
documentation and other reserved ranges, IPv4-mapped, 6to4 and Teredo addresses, the Azure wire
server `168.63.129.16`, and anything that is not an address (INV-TOL-01).

### McpServerRegistration (root, table `mcp_server_registrations`)

| Field | Meaning | Rule |
|---|---|---|
| `owner_id` | owner | owner-scoped (INV-TOL-03) |
| `url`, `normalized_url` | as given and canonical | case, default port and fragment do not create a new endpoint (INV-TOL-02) |
| `identity_key` | SHA-256 of transport and normalised URL | unique with `owner_id` (`uq_mcp_registration_owner_identity`): registration is idempotent; other authentication on the same endpoint conflicts |
| `transport`, `auth_type`, `credential_id`, `timeout_seconds`, `enabled` | how to connect | the secret lives in an encrypted Credential |
| `name`, timestamps | description | |

Destination rule (`resolve_mcp_destination`, INV-TOL-04): HTTPS only for public endpoints; every
address in the DNS answer must be public, unless `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` names the
exact origin and the networks it may resolve to.

**AssistantMcpTool** rows (owned by the Assistant aggregate,
[004](../004-agent-configuration/data-model.md)) point back to the registration that manages
them.

### McpConnection (session)

One authorised origin, one DNS resolution, one pinned address for the session's lifetime; the
original Host header and TLS SNI are kept; a request to any other origin is blocked
(INV-TOL-05).

## Web reads (PI-06, enforced)

`UniversalWebReader` renders pages a model chose in a headless browser. At baseline neither the
navigation nor its sub-requests passed `outbound_network_policy` (GAP-04, closed 2026-12-11).
Now one `PinnedWebEgress` (`web_egress.py`) is the only network path of a read:

| Element | Rule |
|---|---|
| Destination | `http` or `https` origin without credentials or ambiguous host (`origin`) |
| Resolution | every DNS answer public (`resolve_public_destination`); one address pinned per origin for the whole read |
| Connection | to the pinned address, original Host header and TLS name (SNI); one HTTP client per origin |
| Redirects | followed by the egress, at most 10 hops, each checked like the first; the browser never receives one |
| Budget | at most 10 MiB per response, 50 MiB and 400 requests per read |
| Browser context | every request intercepted and fulfilled from the egress or aborted; images, fonts, media and stylesheets aborted; a dead proxy as its own network; service workers blocked; WebSockets closed; an init script that removes `RTCPeerConnection`, `webkitRTCPeerConnection` and `WebTransport` (their UDP bypasses the proxy and the routes) and refuses `window.open`; every request of a page other than the reader's own aborted, so a popup loads nothing |

The first navigation is fetched before the browser opens it, so the browser opens the final URL
of its redirects and the page keeps the right base URL. Cookies of a read live in the egress,
judged against the URL the page asked for, never against the pinned address.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Agent configuration ([004](../004-agent-configuration/spec.md)) | Downstream: MCP registrations manage assistants' MCP tools |
| Run execution ([005](../005-run-execution/spec.md)) | Customer: runs call MCP tools and the web reader |
| Inference accounting and credentials ([007](../007-inference-accounting/spec.md)) | Shares the Credential aggregate for MCP authentication |
