# Proposed invariants and gaps: outbound gateway

**Catalogued.** The build catalogued each rule below under the id proposed here, with its proofs
and required mutants (principle VIII), in the new context `gateway` (aggregates `EgressPlane`,
`EgressTunnel`, `NetworkPlacement`) and in `platform` for `INV-ARC-04`, and registered the proposed
gaps as the next free ids, closed: `PG-03` is `GAP-59`, `PG-04` `GAP-60`, `PG-05` `GAP-61`, `PG-06`
`GAP-62`, `PG-07` `GAP-63` and `PG-08` `GAP-64`. This page keeps the proposals as they were approved;
the catalogue (`tests/invariants/invariants.yaml`) and the contracts rendered from it in spec 001
hold the rules as built.

## The context `gateway`

| Id | Aggregate | Rule |
|---|---|---|
| INV-GWY-01 | EgressTunnel | In gateway mode, every connection of Core whose destination a tenant or a model can influence (MCP calls and discovery, web reads with their redirects and the page's requests, the SERP read, favicons) is opened as a tunnel through the agent egress plane, to the address that Core's policy pinned; the modules of Core that open outbound clients are a closed list, each naming its destination class; without the plane such a call fails as an unreachable destination fails, never by connecting directly; direct mode exists only under `AGENT_EGRESS_UNSAFE_DIRECT=true`, which no shipped or generated configuration contains, and Core says so when it starts and for each connection. |
| INV-GWY-02 | EgressTunnel | The agent egress plane forwards a tunnel of Core only to the numeric address and port of its head, after checking them for its purpose: for `web` and `favicon` a public address at the origin's port; for `mcp` a public address over HTTPS, or for an origin that the operator listed, an address inside that exact origin's networks; it never resolves a name for Core, adds nothing to a tunnel and reads nothing inside it. |
| INV-GWY-03 | EgressPlane | The agent egress plane serves only on Unix sockets in volumes that only its clients mount (Core's socket: the API; the search socket: SearxNG's relay), runs on a network that no other service joins, puts routing rules in place that refuse private, shared, link-local, multicast and reserved destinations (the operator's listed networks the only exceptions, never one that holds its own address) and checks them before it serves, then holds no root and no capability, runs read-only, and receives only its own settings and no credential. |
| INV-GWY-04 | EgressTunnel | Bounds per owner, per Run and in all (tunnels at once, tunnels per minute, bytes each way, lifetime, idle time) are checked before a tunnel opens and while it lasts; a tunnel beyond one is refused or cut with a fixed reason; the operator can set only other positive bounds; each tunnel is recorded once with its plane, purpose, owner pseudonym, Run, host name, address class, port, outcome, bytes and duration, and never with a path, query, header or body. |
| INV-GWY-05 | EgressTunnel | The search socket forwards only `CONNECT` to port 443 of a name on the operator's search host list, which the plane resolves itself with principle VI (every answer public) and pins; SearxNG has no other way out. |
| INV-GWY-06 | NetworkPlacement | In every compose file and generator that the repository ships (found by the suite itself), the web reader's browser joins only an internal network whose only other member is Core's API, and SearxNG only another such network, with a relay in its namespace as its only way out, no state in the platform's stores and its secret read from the deployment's settings. |

## The context `platform`

| Id | Kind | Rule |
|---|---|---|
| INV-ARC-04 | architecture | The outbound planes (the coding egress proxy, the git proxy, the agent egress plane) share one core package and import nothing from one another; the shared core imports no plane; each plane's third-party imports are `h11` alone. |

## Restated

| Id | Context | Change |
|---|---|---|
| PI-06 | tooling | adds: in gateway mode, each request of a web read leaves through the agent egress plane (INV-GWY-01), and the browser shares a network only with Core's API (INV-GWY-06). |
| INV-TOL-04 | tooling | adds: the agent egress plane checks an MCP destination's pinned address again (INV-GWY-02). |
| INV-TOL-05 | tooling | adds: the pinned connection is a tunnel of the agent egress plane in gateway mode; the lookup, the Host and the TLS name are unchanged. |
| INV-AUT-18 | authority | adds: a shipped service's settings hold no secret key; the key comes from the deployment's settings under the name that the service reads. |
| INV-COD-14, INV-COD-15, INV-COD-19, INV-COD-20 | coding | rules unchanged; code locations follow the move into the shared core. |

## Planned proofs (`tests/invariants/test_outbound_gateway.py`)

- **01**: the MCP transport, the web egress and the favicon resolver, given a pinned address, open
  their connection through a plane double on a temporary Unix socket, with the right purpose,
  origin, owner pseudonym and Run, and TLS starts with the origin's name; with no socket, each
  fails with today's error and no direct connection is attempted (a listening TCP port on the
  pinned address sees nothing); with the unsafe setting, each connects directly and the log has
  the start line and one line per connection; the closed-list scan finds every client constructor
  of Core and fails for a module off the list (a scratch module in a copy of the tree); no shipped
  file sets the unsafe setting.
- **02**: over the real plane with a fake upstream: a private, loopback, link-local or metadata
  address is `not_permitted` for every purpose; a name in the target is `bad_request`; a public
  address passes for `web`; `mcp` over `http` to a public address is refused; an operator origin's
  address inside its networks passes for that origin only; the bytes that the upstream receives are
  exactly the client's.
- **03**: the plane's start refuses a bad setting and a listed network that holds its own address;
  its sockets' modes and owners; after start, no capability and `no_new_privs`; on a real kernel
  (as `test_egress_rules.py`), the rules refuse a private destination and pass a public one and a
  listed network; the compose check of the plane's block (network alone, volumes, read-only,
  settings only its own, no `env_file`).
- **04**: the 33rd tunnel of one owner refused while another owner's opens; a Run's 17th refused; a
  tunnel past its bytes or lifetime cut; a zero or negative bound refused at start; the record's
  fields exactly; a canary path, header and body never in the captured output.
- **05**: over the search socket: a listed name resolving to public addresses passes; a name with
  one private answer refused; an unlisted name, port 80 and a non-`CONNECT` method refused.
- **06** and **INV-AUT-18**: the compose checks of [network-placement.md](network-placement.md),
  section 5, over `every_compose_document`; the settings files have the proxy, no Redis and no key.
- **ARC-04**: an import check over the three planes' packages and the shared core.

## Required mutants (examples)

Connect directly when the socket is missing; drop the backend from the favicon resolver's client;
accept a name in the tunnel head; skip the address check for `favicon`; accept `http` for a public
MCP origin; take an operator network for any origin; send a byte of the plane's own after `200`;
serve before the rules are checked; keep `CAP_NET_ADMIN` after start; count bounds per plane only
(not per owner); write the request's path into the record; accept a zero bound; resolve a search
name without the public check; accept port 80 on the search socket; put the browser back on
`my_custom_network` in one compose file; keep SearxNG's Redis; import `egress` from `gitproxy`.

## Proposed gaps

| Id | Severity | Invariants | What it is (closed by the build) |
|---|---|---|---|
| PG-03 | medium | INV-GWY-01, 02, 03 | Core's tenant- and model-directed connections have one wall: Core's in-process policy. A mistake in it, or a client that skips it, reaches the platform's own services from Core's container (research E1, E8, E12). |
| PG-04 | medium | INV-GWY-06, PI-06 | The web reader's browser shares the platform's network with its stores and has a route to the internet; only its own settings keep a page's requests in Core's hands (research E3, E8). |
| PG-05 | medium | INV-GWY-05, 06 | SearxNG shares the platform's network, reaches the internet directly and keeps its cache in the platform's Redis (research E6, E8). |
| PG-06 | low | INV-GWY-04 | Outside coding sessions, no bound per owner or per Run limits what a tenant's tools fetch through the platform, and no record names the connections (research E9, E12). |
| PG-07 | low | INV-ARC-04 | The git proxy imports the egress proxy's modules for its wall, privileges, destinations and private networks, so a change to one plane can change another (research E10). |
| PG-08 | low | INV-AUT-18 | SearxNG's secret key is fixed in the shipped settings, and the generated key is passed under a name that SearxNG does not read (research E7, O8). |
