# Feature Specification: Outbound gateway (one core, separate planes)

**Feature Branch**: `017-outbound-gateway`

**Created**: 2026-12-20

**Status**: Implemented. Proposed on 2026-12-20 and approved by the maintainer the same day as
proposed, with the decisions M1 to M7 of [research.md](research.md), section 7, as proposed. One
pull request carries the design and the build: the shared core (`outbound/`), the agent egress
plane and SearxNG's relay (`agentegress/`), Core's tunnels for its MCP calls, web reads and
favicons, the browser's and SearxNG's own networks in every compose file and generator that the
repository ships, the governed deployment of every service of the API's image, and the proofs.
The rules that [contracts/proposed-invariants.md](contracts/proposed-invariants.md) proposed are
catalogued with their tests and required mutants (principle VIII), and the gaps that it proposed
(`PG-03` to `PG-08`) are `GAP-59` to `GAP-64`, all closed. What the build changed from the design,
and why, is in [research.md](research.md), section 11; the measurements are in section 10. Rechecked
on 2026-12-26 against `dev` at e0e16e4: what a caller reads when a bound refuses a tunnel, and what
the record says of refusals over a bound, did not keep FR-012 and FR-015 ([tasks.md](tasks.md),
Phase 2); both are closed (GAP-197, 2026-12-26, and GAP-231, 2026-12-27).

**Input**: Two questions. First, fill the gap that ordinary agent Runs leave: their outbound
connections (MCP servers, web reads, favicons) leave Core directly, guarded only by Core's
in-process policy, and the services that render or parse outside content (the web reader's
browser, the metasearch service) sit on the platform's shared network. Second, should the three
outbound paths that exist (the coding sessions' egress proxy, the coding sessions' git proxy and
Core's own MCP and web traffic) become one common outbound agent gateway module, like Amazon
Bedrock AgentCore Gateway?

**Answer, in short** (the reasons are in [research.md](research.md), sections 4 and 9): one module
and one set of rules, not one process. The three paths share one core (principle VI's policy, the
second wall, the privilege drop, the socket listeners, bounds, the record line and settings that
fail closed), and each path keeps a data plane of its own, in its own container, on its own
network, holding only its own credentials: the coding egress proxy (TLS-terminating, downloads
only, an untrusted client), the git proxy (holds live tokens, checks pushes) and a new agent
egress plane for Core's own tenant- and model-directed connections (tunnels only, no credential,
no TLS termination). Credential custody and client trust differ between them, so one process would
put the git proxy's tokens beside the parser of a sandbox's traffic. Tool authority stays in Core
(principle XI): the planes enforce the network, never which tool a Run may call. This is also how
the two systems that were compared split the work: AgentCore keeps its sandbox's per-request
policy (Strands Box), its credential vault (Identity) and its tool front door (Gateway) apart, and
Claude Code's cloud sessions use a dedicated GitHub proxy beside a separate security proxy, with
MCP reached through its own servers.

What exists, verified on the head of the pull request that carries spec 016's phases 2c and 3
(`775cad8`, which holds the git proxy; everything else is also on `dev` at `8014be0`), each fact
with its source and a command that reproduces it in [research.md](research.md), section 2:

- Core's outbound policy (principle VI) is one module. The MCP transport, the web reader's
  egress, the favicon resolver and the coding egress proxy call it: each resolves a name itself,
  refuses it when any answer is not public (or, for an origin that the operator listed, outside
  that origin's networks) and pins the checked address.
- Core's MCP calls, web reads (every request of a page, fetched by Core for the browser) and
  favicon fetches open their connections from Core's API container, which sits on the platform's
  shared network beside the database, Redis, the vector store and the file share. Nothing outside
  Core's own code refuses a private destination for them, and nothing bounds or records them per
  owner.
- The web reader's browser (a browserless Chromium) and the metasearch service (SearxNG) join
  the same shared network. The browser has a route to the internet that only its own
  configuration keeps it from using. SearxNG reaches its search engines directly and keeps its
  cache in the platform's Redis.
- The coding egress proxy and the git proxy already have what the gap lacks: Unix sockets only,
  a network of their own, a second wall of routing rules in their own namespace, no privilege
  once they serve, bounds and a record line. The git proxy imports the egress proxy's modules for
  its wall, its destinations and its private origins, so the shared core exists, but inside one of
  the planes.
- SearxNG's shipped settings fix its secret key, and the compose files pass the generated key
  under a name that SearxNG does not read.

This context specifies the agent egress plane, the placement of the browser and SearxNG, the
shared core of the three planes and the rules that bind them, and records two later steps as
design only (a closed API, and an MCP-aware plane for untrusted clients). Its rules are
`INV-GWY-01` to `INV-GWY-06` for the new context `gateway` and `INV-ARC-04` for `platform`, with
restatements of `PI-06`, `INV-TOL-04`, `INV-TOL-05` and `INV-AUT-18`, and the code locations of
`INV-COD-14`, `INV-COD-15`, `INV-COD-19` and `INV-COD-20` moved to the shared core. The gaps that
the design found were proposed as `PG-03` to `PG-08` (continuing spec 016's `PG-01` and `PG-02`)
and are catalogued as `GAP-59` to `GAP-64`, each closed by the build.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A tenant's or a model's connection leaves only through the agent egress plane, which refuses private destinations on its own (Priority: P1)

A Run reads a web page, fetches a favicon or calls an owner's MCP server. Core checks the
destination as it does today, then opens the connection as a tunnel through the agent egress
plane, which checks the pinned address again and forwards bytes only to it. The plane runs on a
network of its own; in its own namespace, routing rules refuse private, shared, link-local,
multicast and reserved destinations whatever its code does. A bug in Core's policy, or a new
client in Core that forgets it, therefore reaches no internal service.

**Why this priority**: this is the gap. Core's policy is the only wall for connections whose
destination a tenant or a model chooses, and Core's container sits on the network of the
platform's stores.

**Independent Test**: offline, the MCP transport, the web egress and the favicon
resolver connect only through a plane double, which sees the pinned address, the purpose and the
origin; a scan of Core's modules finds every outbound client and fails on one that is not on the
closed list or that opens a tunnel-worthy connection without the plane's backend; on a real kernel
(as `test_egress_rules.py` does for the coding proxy), the plane's rules refuse a private address
and pass a public one; a plane that is missing makes each call fail with the text it gives today
for an unreachable destination.

**Acceptance Scenarios**:

1. **Given** gateway mode (every shipped configuration), **When** a Run reads a public page whose
   scripts request ten other origins, **Then** each request is checked and pinned by Core and
   reaches its origin through one tunnel of the plane per origin, and the plane records each
   tunnel once, with its host name and no path.
2. **Given** a page that redirects to a name that resolves to a private address, **When** Core's
   policy refuses it, **Then** no tunnel is asked for, as today; **and when** a test removes
   Core's check (a required mutant), **Then** the plane refuses the tunnel with `not_permitted`,
   and on a real kernel its rules refuse the connection too.
3. **Given** an MCP registration of a public HTTPS server, **When** the Run calls one of its tools,
   **Then** the bearer token stays inside Core's TLS session through the tunnel; the plane sees
   the address, the port and the origin, never a header or a body.
4. **Given** an origin that the operator listed with private networks in
   `PROJECT_DAVID_MCP_PRIVATE_ORIGINS`, **When** a registration of that exact origin is called,
   **Then** the plane forwards to an address inside those networks only, its rules let exactly
   those networks through, and a tunnel to the same address for any other origin or purpose is
   refused.
5. **Given** the plane is stopped or its socket is missing, **When** a Run reads a page or calls an
   MCP tool, **Then** the call fails as an unreachable destination fails today, Core never
   connects directly, and the log says once per minute that the plane cannot be reached.
6. **Given** an operator who sets `AGENT_EGRESS_UNSAFE_DIRECT=true`, **When** Core starts,
   **Then** it connects directly as before this change, says so in the log when it starts and for
   each connection, and no shipped or generated configuration contains that setting.

---

### User Story 2 - The services that render or parse outside content reach nothing of the platform but Core's API (Priority: P1)

The browser that renders web pages and the metasearch service each join an internal network that
only Core's API also joins. The browser has no network beyond it at all: every request of a page
is already fetched by Core. SearxNG reaches its engines only through the agent egress plane, by a
relay in its own network namespace that decides nothing, to the search hosts that the operator
listed, at public addresses. SearxNG keeps no state in the platform's Redis.

**Why this priority**: a browser runs hostile pages, and SearxNG parses hostile HTML from many
sites; today either one, once compromised, reaches the platform's database, Redis (which the
shipped configuration runs without a password), vector store and file share.

**Independent Test**: a suite check finds every compose file and generator by itself
(`every_compose_document`) and fails when one that defines the browser or SearxNG joins it to any
network other than its own, when that network is not internal, when another service than the API
joins it, or when SearxNG has no relay, still names the platform's Redis or lacks the outgoing
proxy; the real-image job starts the stack and shows that the browser renders a page while it
cannot open a connection of its own, and that SearxNG answers a query through the plane.

**Acceptance Scenarios**:

1. **Given** the shipped compose files, **When** the stack starts, **Then** `browser` is a member
   of `web_render_network` only and `searxng` of `search_network` only, both internal, each shared
   with `api` alone.
2. **Given** a page whose script opens a WebSocket, a WebRTC peer or a request to an internal name,
   **When** the browser renders it, **Then** nothing leaves the browser's container: its network has
   no route out, as well as the in-browser controls of `PI-06`.
3. **Given** SearxNG asks for a host that is not on the search host list, or for any port but 443,
   **When** its relay passes the request to the plane, **Then** the plane refuses it and records the
   refusal with the host name.
4. **Given** the shipped settings, **When** SearxNG starts, **Then** it reads its secret key from
   `SEARXNG_SECRET`, which the deployment generates, and no shipped file holds one.

---

### User Story 3 - An operator upgrades with the gateway on, or knows exactly why not (Priority: P1)

The compose files and the generator that the repository ships add the plane, its networks and
volumes and the relay, and move the browser and SearxNG. A deployment that runs a compose file of
its own gets a migration plan: the exact change, read-only checks that show the arrangement in
place where the stack serves, the rollback, and the credential to rotate. The governed deployment
tool pins and recreates every service that runs a Core image, the plane included.

**Why this priority**: the gateway is on by default, so a deployment that upgrades Core without the
plane would lose web reads and MCP calls; the plan and the tool must make that impossible to miss.

**Independent Test**: the suite's compose check (User Story 2) also requires, in every
shipped file, the plane's service, its network that no other service joins, its two volumes each
mounted only by its client, and the API's mount; a test of the deployment tool shows that it pins
and recreates the plane with the API's image and refuses a compose file in which the plane's pin
is missing or differs; the migration plan's checks are commands that read only.

**Acceptance Scenarios**:

1. **Given** the shipped compose files, **When** `docker compose config` is read, **Then** the plane
   runs the API's image with its own entry point, as root only to put its rules in place and then as
   an unprivileged user with no capability, read-only, with only its own settings.
2. **Given** a deployment whose compose file has no plane, **When** it upgrades Core, **Then** web
   reads and MCP calls fail closed with today's texts for an unreachable destination, the log names
   the cause (`agent egress plane unreachable`) from the first connection that fails, at most once a
   minute, and nothing else of Core changes. At start Core checks that its clients can take the
   plane's backend, not that the socket exists.
3. **Given** the governed deployment tool, **When** it deploys a version, **Then** it replaces the pin
   of every service that runs a Core image, recreates the plane with the API, and checks the plane's
   health with the others.

---

### User Story 4 - A tenant cannot use the platform as a relay at scale, and each connection is on record (Priority: P2)

Every tunnel of the agent egress plane counts against bounds per owner, per Run and in all:
tunnels at once, tunnels per minute, bytes each way, idle time and lifetime. A tunnel beyond a
bound is refused, or cut, with a fixed reason. Each tunnel is recorded once: the plane, the
purpose, the owner's pseudonym, the Run, the host name, the class of the address, the port, the
outcome, the bytes and the duration; never a path, a query, a header or a body.

**Why this priority**: today only Core's per-read limits bound a web read, nothing bounds an MCP
server's traffic per owner, and no record names the destinations of a tenant's tools; the coding
egress proxy already has both for sessions.

**Independent Test**: over the plane with a fake upstream, the owner's 33rd tunnel at
once is refused while another owner's passes; a tunnel past its byte bound is cut; an operator's
setting of zero or a negative bound is refused at start; the record line has exactly the listed
fields, and a canary path, header and body never appear in the captured logs.

**Acceptance Scenarios**:

1. **Given** one owner holds the most tunnels allowed at once, **When** their Run opens another,
   **Then** it is refused with `bound`, the web read or MCP call reports the fixed text for a bound,
   and another owner's tunnel opens (INV-GWY-04; GAP-197, closed 2026-12-26).
2. **Given** an MCP server that streams without end, **When** the tunnel passes its byte bound or
   its lifetime, **Then** the plane cuts it, records `cut`, and Core's MCP client sees a closed
   connection, as for a server that hung up.

---

### User Story 5 - The three planes share one core and import nothing from one another (Priority: P2)

The coding egress proxy, the git proxy and the agent egress plane import the second wall, the
privilege drop, the destination helpers, the operator's private networks, the listeners, bounds,
the record line and settings from one shared package, and nothing from one another. Each keeps its
own entry point, container, network, volumes, settings, switch and credentials. A change to the
shared core is proved against all three; a change to one plane cannot change another.

**Why this priority**: the shared code exists today but lives inside the egress proxy, which the
git proxy imports; a third plane would make that worse.

**Independent Test**: an architecture check reads each plane's imports and fails when a
plane imports another plane or the shared core imports a plane; the move is mechanical and the
kill list, run before and after it, kills the same mutants (their paths follow the move).

**Acceptance Scenarios**:

1. **Given** the shared package, **When** the import check runs, **Then** `egress`, `gitproxy` and
   the agent plane import only the shared package, the outbound policy and their own modules.
2. **Given** the move, **When** the invariant suite and the kill list run, **Then** every proof and
   every required mutant of `INV-COD-14`, `15`, `19` and `20` passes at its new path, with no rule
   changed.

---

### User Story 6 - Later: a closed API, and an MCP-aware plane for untrusted clients (Priority: P3, design only)

Recorded so that this design leaves room, not planned. A closed API has no route to the internet
at all: model providers, the billing service and the git host's API are reached through an
operator plane that lets only the destinations that the operator configured through. An MCP-aware
plane would let a client that the platform does not trust (a coding session, an external agent)
call an owner's MCP tools without ever holding their credential, with the plane injecting it, as
AgentCore's gateway and Claude Code's GitHub proxy do for their targets. A design of the closed
API, not built: [closed-api-design.md](closed-api-design.md).

**Why this priority**: neither has a client that needs it today. A closed API needs the network of
Core's API, the router and the web server to be laid out again; an MCP-aware plane is needed only
once an untrusted client calls MCP tools.

### Edge Cases

- A web read's sub-request goes to an origin whose name has both a public and a private answer:
  Core's policy refuses it before any tunnel (unchanged), and the plane never resolves names for
  Core, so it cannot pick a different answer.
- The plane restarts during a read: open tunnels close; each request of the read fails as a closed
  connection does today, and the next read opens new tunnels.
- An MCP server on a compose network of the operator's own: the plane reaches it only when the
  operator attaches the plane to that network in their own override and lists the origin with
  that network; the shipped files attach it to none (research D7, R3).
- An operator lists a network in `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` that holds the platform's
  own services: the plane's routing rules let that network through, and its check admits an
  address there only for a tunnel of that exact origin; the plan warns against such a list, and
  the plane refuses to start when a listed network contains its own address (research D7).
- A deployment that chose Brave Search ([009](../009-tool-integration/spec.md), FR-021): Core's API asks Brave's one
  host itself, as it asks the providers of models. The deployment named the host, and neither a tenant nor a model
  can change it, so the search does not pass the plane and stands in no record of it; where Brave gives no answer,
  SearxNG is asked through the plane as before. FR-002's closed list names the module.
- SearxNG's engines change (an engine added in its settings): its hosts are refused until the
  operator adds them to `AGENT_EGRESS_SEARCH_HOSTS`; the record names each refused host.
- A burst of refusals over a bound: one record line a second carries `count`; the lines of the
  burst's other refusals are not written (FR-015).
- IPv6: the plane refuses what Core's policy refuses; its real-kernel proof uses IPv4 tables (as
  the coding proxy's does), and the build adds an IPv6 check where the runner supports it.
- A plain `http://` page: it is tunnelled like any other connection; the plane forwards bytes to
  the pinned address and port and parses nothing.
- Direct mode set on one API replica and not another: each replica logs its own mode; the
  record of the plane shows only the gateway's tunnels.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: In gateway mode, every connection of Core whose destination a tenant or a model can
  influence (MCP calls and discovery, web reads with their redirects and the page's own requests,
  favicons) MUST be opened as a tunnel through the
  agent egress plane's socket, to
  the address that Core's policy pinned, after Core's policy, which is unchanged (`INV-GWY-01`).
- **FR-002**: The modules of Core that open outbound clients MUST be a closed list, each entry
  naming its destination class (the plane; a fixed service of the stack; an endpoint the operator
  configured); a module outside the list that opens a client MUST fail the suite (`INV-GWY-01`).
- **FR-003**: When the plane cannot be reached, a call that needs it MUST fail as an unreachable
  destination fails today, with the same status and text, and MUST NOT fall back to a direct
  connection (`INV-GWY-01`).
- **FR-004**: Direct mode MUST exist only under `AGENT_EGRESS_UNSAFE_DIRECT=true`, which no
  shipped or generated configuration contains, and Core MUST say so in the log when it starts and
  for each connection (`INV-GWY-01`).
- **FR-005**: The plane MUST forward a tunnel only to the address and port that Core sent, after
  checking the address again for the tunnel's purpose (web and favicon: a public address; MCP: a
  public address over HTTPS, or an address inside the networks that the operator listed for that
  exact origin; always at the origin's port), MUST NOT resolve a name for Core, and MUST add nothing to a tunnel and read nothing in
  it (`INV-GWY-02`).
- **FR-006**: The plane MUST serve only on Unix sockets in volumes that only its clients mount,
  MUST run on a network that no other service joins, MUST put its own routing rules in place and
  check them before it serves, with the operator's listed networks as the only exceptions, MUST
  then hold no root and no capability, MUST run read-only with only its own settings, and MUST
  hold no credential (`INV-GWY-03`).
- **FR-007**: The plane MUST apply bounds per owner, per Run and in all (tunnels at once, tunnels
  per minute, bytes each way, idle time, lifetime), refuse or cut with a fixed reason, accept from
  the operator only other positive bounds, and record each tunnel once without a path, query,
  header or body (`INV-GWY-04`).
- **FR-008**: The plane's search socket MUST forward SearxNG's tunnels only to port 443 of host
  names on the operator's search host list, each resolved by the plane with every answer public
  and the checked address pinned (`INV-GWY-05`).
- **FR-009**: The browser and SearxNG MUST each join only an internal network that only Core's API
  also joins; the browser MUST have no other network; SearxNG MUST reach the internet only through
  the relay in its namespace and the plane's search socket, MUST keep no state in the platform's
  stores, and MUST read its secret from the deployment's settings; every compose file and generator
  that the repository ships MUST have this arrangement, and a suite check MUST find those files by
  itself (`INV-GWY-06`, `INV-AUT-18` restated).
- **FR-010**: The three planes MUST import the shared core and nothing from one another, and the
  shared core MUST import no plane (`INV-ARC-04`).
- **FR-011**: The governed deployment tool MUST pin, recreate and health-check every service that
  runs a Core image, the plane included, and MUST refuse a base compose file in which one of those
  pins is missing or ambiguous.
- **FR-012**: Refusals of the plane MUST reach callers as the classes that Core's policy raises
  today, so that every route keeps its status and every model-facing text stays fixed; a bound
  is the only new text. The plane's client raises `OutboundBoundReached`, a kind of
  `OutboundPolicyError`, and a web read and an MCP call each give the model one fixed text for it
  (INV-GWY-04; GAP-197, closed 2026-12-26).
- **FR-013**: The migration plan MUST give a deployment that runs a compose file of its own the
  exact change, the read-only checks, the rollback and the credential to rotate (constitution,
  development workflow).
- **FR-014**: Ordinary chat, the coding proxies' behaviour, every route's status codes and the SDK
  MUST be unchanged; only the network path of the listed connections changes.
- **FR-015** (from dev at e0e16e4): Refusals over a bound MUST be written at most once a second with
  the number that the line stands for (`INV-GWY-04`), and a line MUST NOT count one owner's refusals
  under another owner's name, nor MUST the count of the last refusals of a burst be lost
  (GAP-231, closed 2026-12-27).

### Key Entities *(include if feature involves data)*

- **EgressPlane**: one data plane of the outbound gateway (the coding egress proxy, the git proxy,
  the agent egress plane): its sockets, its network, its rules, its privileges, its settings,
  its bounds and its credentials, if any.
- **EgressTunnel**: one connection that the agent egress plane forwards for one purpose (`mcp`,
  `web`, `favicon` from Core; `search` from SearxNG): its address, port, origin, owner pseudonym,
  Run, bounds, outcome and record.
- **NetworkPlacement**: where a service that renders or parses outside content sits: its
  networks, their members, and the only way out it has.

No table, column, route or Run status is added (data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With Core's policy check removed by a mutant, a web read, a favicon fetch and an MCP
  call to a private address are still refused, by the plane, offline and on a real kernel.
- **SC-002**: The scan finds every module of Core that opens an outbound client; no module outside
  the closed list opens one, and a new one fails the suite.
- **SC-003**: In every shipped compose file and generator, the browser and SearxNG share a network
  only with Core's API, and the real-image job shows that the browser renders a page while it
  cannot connect anywhere itself.
- **SC-004**: Every web read, MCP call and SearxNG engine request in the real-image job appears
  once in the plane's record, with no path, query, header or body.
- **SC-005**: The cost of the tunnel is measured before release: the median and 95th percentile of
  a web read and of an MCP call, with and without the plane, over the same pages and server, and
  the plane's memory at rest and under 64 tunnels (research, section 10).
- **SC-006**: The invariant suite (fast subset and kill list), Core's unit tests and the SDK's tests
  pass; every route keeps its status codes; the portal's call sites are unchanged.

## Assumptions

- The browser needs no network of its own beyond Core's control connection: every request of a
  page is already fetched by Core (`PI-06`). The real-image job of the build confirms it for the
  pinned browser image (research R1).
- SearxNG works with no Redis when its limiter is off and Core is its only client (the shipped
  settings leave the limiter off). Confirmed by the build (research R2).
- SearxNG's outgoing proxy setting sends every engine request as an HTTP CONNECT through one proxy
  URL. Confirmed by the build against the pinned SearxNG image (research O8).
- Docker Engine 28.0 or later, as the sandbox's network already requires (`gateway_mode`
  isolated).
- The model providers, the billing service, the git host's API, a search provider that the deployment chose, AWS's
  sign-in service (where owners may connect their own AWS accounts: [009](../009-tool-integration/spec.md), FR-022) and
  the stack's own services are destinations that the operator configured; they stay outside the plane in this design
  (`INV-AUT-05`), and a closed API is a later step (User Story 6).

## Out of scope

- A gateway that decides which tools a Run may call: authority stays in Core (principle XI, which
  adds no second authorisation system).
- TLS termination for Core's connections: Core is the platform's own code and keeps its TLS end
  to end; only the coding egress proxy terminates TLS, for an untrusted client.
- Credential injection for Core's MCP calls: Core already holds the owner's credential
  (`INV-AUT-17`); injection is part of the later MCP-aware plane.
- Inbound authentication of agents, MCP aggregation, semantic tool search and model routing, which
  AgentCore's gateway also offers: Core's API, its MCP client and its route registry already
  hold those roles.
- A third-party gateway (agentgateway, Envoy, Squid, Docker's MCP gateway) as a plane: rejected in
  research D10.
