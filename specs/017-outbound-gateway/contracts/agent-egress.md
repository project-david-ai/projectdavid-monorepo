# Contract: the agent egress plane

**Status**: built. Each rule names the invariant that proves it, catalogued under the id that
[proposed-invariants.md](proposed-invariants.md) proposed. Where the build differs from this
contract, [research.md](../research.md), section 11, says how and why.

## 1. What it is

A service of the stack, `agent-egress`, that runs Core's API image with its own entry point
(`python -m src.api.entities_api.agentegress`), like the coding proxies (research E18). It forwards
two kinds of tunnels:

- Core's: every connection of Core whose destination a tenant or a model chooses (MCP calls and
  discovery, web reads and every request of a page, the SERP read, favicons), on `core.sock`;
- SearxNG's: every request of the metasearch service to its engines, on `search.sock`, through the
  relay in SearxNG's namespace ([network-placement.md](network-placement.md)).

It reads nothing inside a tunnel, terminates no TLS and holds no credential (`INV-GWY-02`,
`INV-GWY-03`).

## 2. Start

1. As root: read its settings (section 8); refuse to start on a bad one (a bound that is not a
   positive integer, a path that is not absolute, a search host that is not an exact name, an
   operator network that contains the plane's own address), with a fixed text that names the
   setting.
2. Put its routing rules in place in its namespace (the shared core's wall): refuse private, shared,
   link-local, multicast and reserved destinations, with exceptions only for the networks of
   `PROJECT_DAVID_MCP_PRIVATE_ORIGINS`; check that they refuse; log `rules in place` with the number
   of exceptions.
3. Create its two sockets in their volumes, owned so that only the volume's other mounter can
   connect.
4. Give up root, every capability and any way back (`no_new_privs`); check that none is left.
5. Serve. Any failure in steps 1 to 4 stops the plane before it serves (`INV-GWY-03`).

## 3. Core's socket (`core.sock`)

### 3.1 The head

One HTTP/1.1 request head per connection, read with `h11`, at most 4 KiB, within 10 seconds:

```text
CONNECT 203.0.113.10:443 HTTP/1.1
Host: 203.0.113.10:443
Gateway-Purpose: mcp
Gateway-Origin: https://tools.example.com:443
Gateway-Owner: 3f6c…(64 hex)
Gateway-Run: 9a1e…(the Run's id) | -
```

The target is a numeric address (IPv4, or IPv6 in brackets) and a port, as Core's policy pinned
it; a name is `bad_request` (research D2). Any other method, a missing or malformed header, or a
second header of the same name is `bad_request`.

### 3.2 The checks, by purpose (`INV-GWY-02`)

| Purpose | Origin | Address | Port |
|---|---|---|---|
| `web`, `favicon` | `http` or `https`, Core's normalised form | `public_address` (principle VI) | the origin's port |
| `mcp`, origin listed in `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` | the exact listed origin | `operator_address` within that origin's networks | the origin's port |
| `mcp`, any other origin | `https` only | `public_address` | the origin's port |

The plane never resolves a name for Core, never connects to an address that the head did not name,
and never sends a byte of its own into the tunnel after its answer.

### 3.3 The answers

| Answer | When | Core raises (research D16) |
|---|---|---|
| `200 Connection established`, then bytes both ways | checked, bounded and connected | (the connection proceeds) |
| `400` with `Gateway-Refusal: bad_request` | a malformed head | `OutboundPolicyError` with today's text for a refused destination |
| `403` with `Gateway-Refusal: not_permitted` | an address, origin or port that the purpose does not allow | `OutboundPolicyError` with today's text for a refused destination |
| `429` with `Gateway-Refusal: bound` | a bound reached | `OutboundBoundReached("The outbound gateway's limits were reached.")`, a kind of `OutboundPolicyError` |
| `502` with `Gateway-Refusal: unreachable` | the connection was refused or reset | the HTTP client's connection error, as for an unreachable server today |
| `504` with `Gateway-Refusal: timeout` | no connection within 10 seconds | the HTTP client's connect timeout, as today |

A tunnel that a bound cuts closes both sides; Core's client sees a closed connection, as from a
server that hung up. A model reads of a bound in one fixed text, by a web read and by an MCP call
(INV-GWY-04).

## 4. SearxNG's socket (`search.sock`)

The relay passes SearxNG's proxy connections byte for byte, so the head is what SearxNG's HTTP
client sends to a proxy: `CONNECT <name>:443 HTTP/1.1`. The plane (`INV-GWY-05`):

- accepts only `CONNECT`, only port 443, only a name on `AGENT_EGRESS_SEARCH_HOSTS` (exact names; no
  wildcard);
- resolves the name itself, through the public resolvers that its compose block names, with
  principle VI (`resolve_public_destination`: every answer public, one pinned);
- connects to the pinned address and forwards bytes; TLS is SearxNG's, end to end;
- refuses anything else with the answers of section 3.3 (`not_permitted` for a name off the list, a
  port other than 443 or a method other than `CONNECT`, which a plain `http://` engine would send).

## 5. Bounds (`INV-GWY-04`)

Checked before a tunnel opens (counts) and while it lasts (bytes, time). Defaults (research D11),
which the operator may replace with other positive values only:

| Bound | Default |
|---|---|
| tunnels at once per owner | 32 |
| tunnels per minute per owner | 600 |
| tunnels at once per Run | 16 |
| tunnels at once in all (Core's socket) | 1,024 |
| `web`, `favicon` tunnel: bytes in / out, lifetime / idle | 64 MiB / 4 MiB, 120 s / 30 s |
| `mcp` tunnel: bytes in / out, lifetime / idle | 256 MiB / 64 MiB, 3,600 s / 300 s |
| search: tunnels at once / per minute in all | 64 / 600 |
| search tunnel: bytes in / out, lifetime / idle | 16 MiB / 1 MiB, 60 s / 30 s |

A Run's web read is still bounded by Core's own limits first (400 requests, 10 MiB per response,
50 MiB per read, research E3); the plane's are a second bound, per owner and in all.

## 6. The record (`INV-GWY-04`)

One JSON line per tunnel on the plane's standard output, when the tunnel ends or is refused:

```json
{"event": "agent_egress_tunnel", "plane": "agent", "purpose": "web", "owner": "3f6c…",
 "run": "9a1e…", "host": "docs.example.com", "address_class": "public", "port": 443,
 "outcome": "forwarded", "bytes_in": 48211, "bytes_out": 1840, "seconds": 1.42}
```

Never a path, a query, a header value other than the head's own fields, a body or a bearer token.
The host is the origin's host name that Core sent (for search, the target name), cut to 253
characters; the plane does not use it to decide anything for Core's tunnels. Refusals with the
outcome `bound` are counted for each socket, owner and Run (`INV-GWY-04`): each of those writes at
most one line a second, which carries `count`, the number it stands for (absent for one), and the
host of the last of them. A count that is still pending is written when the second has passed, and
when the plane stops.

## 7. Core's side (`INV-GWY-01`)

- A network backend for the HTTP clients' pools (research D5): `connect_tcp(address, port)` opens
  `AGENT_EGRESS_SOCKET`, sends the head of section 3.1 with the purpose, origin, owner pseudonym and
  Run of the transport that made it, reads the answer, and returns the stream, on which the client
  then starts TLS with the origin's name. The MCP transport, the web egress and the favicon
  resolver build their pools with it; nothing else of them changes.
- Gateway mode is what happens when nothing is set. Without the socket, a connection fails as an
  unreachable destination does; Core logs `agent egress plane unreachable` at most once a minute and
  never connects directly.
- The routing reads two private attributes, the pool of an `httpx` transport and that pool's network
  backend (research E17), which a new version of `httpx` or `httpcore` may rename; a client whose
  pool cannot take the backend is refused, as an unreachable destination is, in either mode. Core
  therefore builds one client of each kind when it starts (`check_routing`: the `httpx` transport
  of the web and the favicons, the `httpx2` transport of MCP, to a name that never resolves, so
  nothing connects) and, when one is refused, logs `agent egress: an HTTP client's connection pool
  does not take the plane's network backend (httpx or httpcore changed), so the connections that a
  tenant or a model directs are refused` at start, and again at most once a minute while a client
  is refused for it; the log names no owner, host or address, and Core still never connects around
  the plane (INV-GWY-01).
- `AGENT_EGRESS_UNSAFE_DIRECT=true`: the pools use the default backend (direct connections, as before
  this change); Core logs, at start, `Model- and tenant-directed connections leave without the agent
  egress plane (AGENT_EGRESS_UNSAFE_DIRECT)`, and one line per connection with its purpose and host.
  No shipped compose file, generator or example environment file contains the setting.
- The closed list: the modules of Core that open outbound clients, each with its destination class
  (research E12). A scan of Core's source finds every client constructor and fails on a module that
  is not on the list, or on a module of the plane class that builds a pool without the backend.

## 8. Settings and container

The plane's compose block (as the coding proxies', research E18): the API's image; `user: "0:0"`
only to put its rules in place and to give its volumes to `nobody`; `cap_drop: [ALL]` and
`cap_add: [NET_ADMIN, CHOWN, SETUID, SETGID]`, all dropped before it serves;
`no-new-privileges:true`; `read_only: true` with a `/tmp` tmpfs; its two volumes; public resolvers
(`dns: [1.1.1.1, 8.8.8.8]`); `agent_egress_network` only; and only its own settings
(data-model.md), never the deployment's `.env`.

## 9. Threats and what stops them

| Threat | What stops it | What remains |
|---|---|---|
| A web page or redirect that points at an internal service (SSRF) | Core's policy (unchanged), then the plane's address check, then its routing rules | nothing known; three walls, two outside Core's code |
| A new client in Core that forgets the policy | the closed-list scan fails the suite; in gateway mode, the plane's rules refuse a private destination even if a pool skips the policy | a client that bypasses the backend and connects directly is caught only by the scan (R6) |
| An MCP registration of a private address | Core's policy (`INV-TOL-04`), then the plane (`INV-GWY-02`) | an origin that the operator listed reaches that origin's networks, by design |
| A tenant using the platform as a relay or scanner | bounds per owner and per Run, the record per tunnel | traffic within bounds to public hosts, as today, now on record |
| A compromised API process | nothing in this design: the API keeps a route to the internet for the operator's destinations | the closed API (spec, User Story 6) |
| A compromised plane | it holds no credential, joins no platform network, runs without privileges, and its sockets reach only the API's and the relay's volumes | the content of tunnels is TLS between Core and the destination; plain `http://` reads are visible to it, as to any network path |
| A compromised SearxNG | its network holds only the API; its way out is the plane, to the listed hosts at public addresses, within bounds | it can still answer Core with hostile results, as today; Core treats them as untrusted text |
| A compromised browser | its network holds only the API; it has no way out at all | it can still reach the API's ports, as it can today; nothing else of the platform |
