# Research: Outbound gateway

**Date**: 2026-12-20 | **Base**: `775cad8` (the head of the pull request of spec 016's phases 2c and 3,
which holds the git proxy; the rest is also on `dev` at `8014be0`) | **Spec**: [spec.md](spec.md)

This file holds what the design rests on: the facts about the platform as it is, the facts from
outside, the decisions with the alternatives that were weighed, what is left to the maintainer, and
the risks. Code facts were read at `775cad8`; each comes with a command that reproduces it from the
repository root (line numbers are not given because they move). Outside facts were read on
2026-12-20; each names its source.

## 1. The question

1. Ordinary agent Runs reach MCP servers, web pages and favicons from Core's API directly, guarded
   only by Core's in-process policy, and the browser and the metasearch service sit on the
   platform's shared network. What closes that gap, in the way that the coding sessions' proxies
   already close it for code that a model wrote?
2. Should the three outbound paths (the coding egress proxy, the git proxy, Core's own MCP and web
   traffic) become one common outbound agent gateway module, like Amazon Bedrock AgentCore
   Gateway? If not one process, what should they share?
3. How does the change reach deployments that run compose files of their own, the governed
   deployment tool included, without a silent loss of web reads and MCP calls?

## 2. What exists (verified at `775cad8`)

In the commands, set `C=apps/core/src/api/entities_api` and `P=packages/platform` first.

- **E1** Principle VI's policy is one module, `services/outbound_network_policy.py`: `origin`,
  `public_address`, `resolve_addresses`, `resolve_public_destination`, `resolve_mcp_destination`
  (HTTPS unless the operator's `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` lists the exact origin with its
  networks), `resolve_operator_destination` and `operator_address`. Each resolver refuses a name
  when any answer is not permitted and pins one checked address, IPv4 first. Its callers are the
  MCP transport, the web egress, the web reader, the favicon resolver and the coding egress proxy.
  `git grep -n '^def \|^async def ' -- $C/services/outbound_network_policy.py`;
  `git grep -l outbound_network_policy -- $C`.
- **E2** The MCP transport pins one address per registration context (one lookup), keeps the
  original Host and TLS name, refuses a cross-origin request and opens its connection from Core.
  The client that uses it carries the owner's bearer token in its headers.
  `git grep -n 'class McpOutboundTransport\|resolve_mcp_destination\|sni_hostname' -- $C/orchestration/mcp_outbound_transport.py`;
  `git grep -n 'McpOutboundTransport(\|def _remote_client_context' -- $C/services/mcp_registration_service.py`.
- **E3** The web reader renders a page in a remote browser over CDP and fetches every request of
  the page in Core (`context.route`), through `PinnedWebEgress`: http and https, one pinned
  address per origin for the whole read, redirects followed in Core, at most 400 requests, 10 MiB
  per response, 50 MiB per read and 20 seconds per request. The browser is pointed at a proxy that
  does not exist, so a request that escapes the interception fails in the browser.
  `git grep -n 'connect_over_cdp\|context\.route(\|UNREACHABLE_PROXY =' -- $C/services/web_reader.py`;
  `git grep -n '^MAX_\|_SECONDS = ' -- $C/services/web_egress.py`.
- **E4** The SERP search reads `html.duckduckgo.com` through the same reader, so it passes the same
  policy.
  `git grep -n 'def perform_serp_search\|html\.duckduckgo\.com' -- $C/services/web_reader.py`.
- **E5** The favicon resolver resolves the host itself, requires every answer public and connects
  to the pinned address with the name as TLS name, from Core.
  `git grep -n 'def _resolve_public\|def _fetch_icon\|sni_hostname' -- $C/services/favicon_resolver.py`.
- **E6** Core calls SearxNG at `http://searxng:8080`; SearxNG reaches its engines itself. The shipped
  settings keep Yahoo, Bing images and YouTube enabled and the other engines of their list
  disabled, turn the image proxy off and point SearxNG's cache at the platform's Redis (database 1).
  `git grep -n 'searxng:8080' -- $C`;
  `grep -n 'disabled: false\|image_proxy\|url: redis' $P/docker/searxng/settings.yml`.
- **E7** The shipped SearxNG settings hold a fixed `server.secret_key`, and the compose files pass
  the generated key as `SEARXNG_SECRET_KEY`, a name that SearxNG does not read (O8), so the fixed
  key is the one in use. Core reads only SearxNG's JSON results, with the image proxy and the
  limiter off, so the key guards nothing that Core relies on.
  `grep -c 'secret_key:' $P/docker/searxng/settings.yml`;
  `git grep -n 'SEARXNG_SECRET' -- $P/docker-compose.yml apps/core/.env.example`.
- **E8** In the shipped compose files, `browser` and `searxng` join `my_custom_network`, the
  platform's shared bridge network, which the database, Redis, the vector store, the file share,
  the API, the router, the web server and the workers also join. That network has a route to the
  internet. Only `sandbox_network`
  (sandbox and API) is internal with an isolated gateway; the coding proxies' networks have one
  member each.
  `grep -n -A3 '^networks:' $P/docker-compose.yml`;
  `python3 -c "import yaml;d=yaml.safe_load(open('$P/docker-compose.yml'));print({s:v.get('networks') for s,v in d['services'].items()})"`.
- **E9** The coding egress proxy (`egress/`) serves only on Unix sockets, joins a network of its
  own, puts routing rules that refuse private, shared, link-local, multicast and reserved
  destinations in its namespace before it serves (`wall.py`), checks them, gives up root and every
  capability, runs read-only with only its own settings, bounds each session and writes one record
  line per request (`coding_egress_request`) without path, query, header or body.
  `git grep -n 'REFUSED_NETWORKS\|def install\|def verify\|def drop_privileges' -- $C/egress/wall.py`;
  `git grep -n '"event": "coding_egress_request"' -- $C/egress/proxy.py`.
- **E10** The git proxy (`gitproxy/`) imports the egress proxy's modules for its wall and privileges,
  its destinations and TLS context, and its private networks.
  `git grep -n '^from src.api.entities_api.egress' -- $C/gitproxy`.
- **E11** The egress proxy's destinations call Core's policy module (E1), so principle VI is already
  one implementation across Core and the coding proxies.
  `git grep -n 'resolve_public_destination\|resolve_operator_destination' -- $C/egress/proxy.py`.
- **E12** The modules of Core that open outbound clients, by destination: tenant- or model-chosen
  (the MCP transport and registration service, the web egress, the favicon resolver); a fixed
  service of the stack (the sandbox and its drain, the coding tool and workspaces, SearxNG, the
  browser over CDP, the vector store, the ingestion query service, Core's own API for delegations,
  Firecrawl clients at `localhost:3002`, which no compose file runs); an endpoint the operator
  configured (the model providers, the managed billing service, the git host's API).
  `git grep -l -E 'httpx2?\.(Async)?Client\(|requests\.(get|post|put|delete|request|Session)\(|aiohttp\.ClientSession\(|connect_over_cdp' -- apps/core/src`.
- **E13** A model call goes only to an endpoint that the operator registered or configured
  (`INV-AUT-05`); neither a request nor a Run names it.
  `grep -n -A8 'id: INV-AUT-05$' tests/invariants/invariants.yaml`.
- **E14** An MCP discovery that fails answers 502 with a fixed prefix and the exception's class
  name; a web read that the policy refuses raises `OutboundPolicyError` and the model reads a fixed
  text.
  `git grep -n 'discovery failed' -- $C/services/mcp_registration_service.py`;
  `git grep -n 'except OutboundPolicyError' -- $C/services/web_reader.py`.
- **E15** The governed deployment tool pins, recreates and health-checks three services
  (`sandbox`, `api`, `router`), requires exactly one image pin of each in the base compose file,
  and refuses any change of the effective configuration beyond those pins. A second service that
  runs the API's image (the coding proxies do, in the shipped files) would make its pin check
  fail.
  `grep -n "SERVICES = \|exactly one image pin\|beyond approved image pins" tools/deploy/core-production.py`.
- **E16** The suite finds every compose file and every generator of one by itself
  (`every_compose_document`), and the checks of `INV-SBX-11`, `INV-COD-04` and `INV-COD-14` use it.
  `git grep -n 'def every_compose_document' -- tests/invariants`.
- **E17** Core's pinned HTTP clients are `httpx` 0.27.2 (web egress, favicons) and `httpx2` 2.13.1
  (MCP), over `httpcore` 1.0.9 and `httpcore2` 2.13.1. Both connection pools take a network backend
  (`network_backend=`), whose `connect_tcp` returns the stream on which TLS then starts (O9).
  `grep -n '^httpx\|^httpcore\|^httpx2\|^httpcore2' apps/core/api_reqs_hashed.txt`.
- **E18** The coding proxies run Core's API image with their own entry points
  (`python -m src.api.entities_api.egress`, `... .gitproxy`), as root only to put their rules in
  place, then as `nobody` with no capability.
  `grep -n 'entrypoint: \["python", "-m", "src.api.entities_api.\(egress\|gitproxy\)"\]' $P/docker-compose.yml`.

## 3. Outside facts (read 2026-12-20)

- **O1** Amazon Bedrock AgentCore Gateway is "a single, secure access point" through which an agent
  reaches tools, other agents and models. Its targets are of three kinds: MCP (with tool
  aggregation, semantic search and three-legged OAuth), HTTP passthrough (any HTTP endpoint, A2A
  agents, external MCP servers) and inference (model routing). Inbound authentication is a JWT,
  IAM or none; outbound credentials come from AgentCore Identity's credential providers; requests
  can pass interceptors and Cedar policies; a gateway can reach targets in a VPC and trust a
  private CA for them
  ([gateway concepts](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-core-concepts.html),
  [HTTP passthrough targets](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-http-passthrough.html),
  [release notes](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/release-notes.html)).
- **O2** AgentCore's configurable rate limits fail open on transient errors (release notes, August
  2026).
- **O3** Strands Box on AgentCore Runtime (preview, announced at re:Invent 2026) confines an agent
  with namespaces and seccomp inside a per-session microVM. Box's egress proxy decides every request
  (host, method, path, an MCP tool call) by its policy; each allowed request is sent to the
  destination's HTTP passthrough target on a per-runtime gateway, which adds the credential from
  AgentCore Identity or signs with its IAM role. The runtime can sit in a VPC with no internet
  route, and a DNS firewall is advised. The gateway has targets only for allowed destinations;
  Box alone enforces the per-request rules
  ([AWS Machine Learning blog, Strands Box on AgentCore Runtime](https://aws.amazon.com/blogs/machine-learning/deploy-ai-agents-with-layered-policy-governed-isolation-using-strands-box-on-amazon-bedrock-agentcore-runtime/)).
- **O4** Claude Code's cloud sessions use three separate paths: a dedicated GitHub proxy that swaps
  in a scoped credential and restricts pushes; a security proxy for all other HTTP and HTTPS
  traffic, with an allow-list, rate limits and network secrets that it adds per listed host; and
  MCP connectors reached through Anthropic's own servers
  ([cloud environments](https://code.claude.com/docs/en/cloud-environments)).
- **O5** agentgateway (a Linux Foundation project, Apache-2.0, written in Rust) is one data plane
  for MCP, A2A, LLM, HTTP and gRPC traffic, with policies written in CEL
  ([agentgateway/agentgateway](https://github.com/agentgateway/agentgateway)).
- **O6** Docker's MCP Gateway runs MCP servers in containers and adds secrets and interceptors at
  the tool call; its documentation, as read, names no allow-list of destinations per connection
  ([docker/mcp-gateway](https://github.com/docker/mcp-gateway)).
- **O7** The Compose specification's `network_mode: "service:{name}"` gives a container the network
  namespace of the named service only
  ([compose-spec, services](https://github.com/compose-spec/compose-spec/blob/main/spec.md)).
- **O8** SearxNG reads its secret from `SEARXNG_SECRET`, its limiter is off by default, its Redis and
  Valkey URLs are off by default (`false`), and `outgoing.proxies` sends engine requests through
  HTTP proxies (for example `all://: [http://proxy:8080]`)
  ([searx/settings_defaults.py](https://github.com/searxng/searxng/blob/master/searx/settings_defaults.py),
  [outgoing settings](https://github.com/searxng/searxng/blob/master/docs/admin/settings/settings_outgoing.rst)).
- **O9** httpcore's `AsyncNetworkBackend` has `connect_tcp(host, port, ...)` and
  `connect_unix_socket(path, ...)`, and the stream it returns has `start_tls(...)`; a connection
  pool uses the backend it is given for every connection (`httpcore/_backends/base.py` and
  `_async/connection_pool.py` of httpcore 1.0.9 and httpcore2 2.13.1, from their wheels on PyPI).

## 4. Decisions

- **D1 One core, separate planes (the answer to question 2).** The three paths share one package
  (the wall and privilege drop, the destination helpers over principle VI's module, the operator's
  private networks, Unix socket listeners and their volumes, bounds, the record line, settings that
  fail closed) and keep a data plane each: its own process, container, network, volumes, settings,
  switch and credentials. Why not one process: the planes differ in what they hold (the git proxy
  holds live tokens; the egress proxy holds the CA key that it terminates TLS with; the agent
  plane holds nothing), in whom they serve (a sandbox that may be hostile; Core's own code) and in
  what they parse (TLS-terminated HTTP; git's protocol; nothing but a tunnel's head). One process
  would put the tokens beside the parser of a hostile sandbox's traffic, would let one plane's
  failure or load starve the others, and would turn three switches into one. What AgentCore
  centralises is the control plane and a front door for tools (O1); its data paths stay split by
  target, its sandbox's policy runs inside the microVM, and its credentials stay in Identity (O3).
  Claude Code splits its paths the same way (O4).
- **D2 Core keeps resolving and pinning; the agent plane checks the pinned address again.** Core's
  policy (E1) and its pinning (`INV-TOL-05`, `PI-06`) do not change. Core sends the plane the
  address that it pinned, the port, the purpose and the origin; the plane checks the address for
  that purpose and origin and connects to it. The plane never resolves a name for Core, so two
  lookups cannot disagree and a name cannot be laundered between them.
- **D3 Tunnels only, no TLS termination, no credential.** Core's connections are opened as
  tunnels (an HTTP `CONNECT` head, then bytes both ways), plain `http://` included. TLS stays
  Core's from end to end, so an MCP bearer token never leaves Core's TLS session and the plane
  parses nothing but the head. The coding egress proxy terminates TLS because its client is
  untrusted and its rules are per request; Core is the platform's own code, and its rules per
  request (redirects, budgets) are already in it.
- **D4 Unix sockets in volumes that only the clients mount.** As the coding proxies do (E9): the
  plane joins no network of the platform, and its own rules would refuse answers to a private
  client address anyway. Core's socket is in a volume that only the API and the plane mount;
  SearxNG's in a volume that only the plane and SearxNG's relay mount.
- **D5 The seam in Core is the HTTP clients' network backend.** A backend whose `connect_tcp`
  opens the plane's socket, sends the tunnel's head and returns the stream once the plane answers
  (E17, O9). The MCP transport, the web egress and the favicon resolver keep their pinning, TLS
  name, Host header, redirects and limits; only the connection is made differently. The backend
  carries the purpose, the origin, the owner's pseudonym and the Run, so the plane can check,
  bound and record without reading the tunnel.
- **D6 Fail closed; direct only by a named unsafe setting.** Gateway mode is what the code does
  when nothing is set. Without the plane, a call fails as an unreachable destination fails today
  (E14). `AGENT_EGRESS_UNSAFE_DIRECT=true` makes Core connect directly, as before this change; no
  shipped or generated configuration contains it, and Core says so in the log when it starts and
  for each connection. This follows the sandbox's rule for a runtime that does not separate
  tenants (principle IX). The maintainer may choose otherwise (M1).
- **D7 The operator's private MCP origins.** The plane reads the same
  `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` that Core reads, lets an MCP tunnel of that exact origin
  through to an address inside that origin's networks only, and opens its rules for those networks
  alone (as the coding egress proxy does for its private origins). It refuses to start when a
  listed network contains its own address. The shipped files attach the plane to no other network;
  an operator whose MCP server runs on a compose network of their own attaches the plane to that
  network in their override. A server on the platform's shared network should move to a network of
  its own first (R3).
- **D8 The browser joins an internal network with the API only, and no other.** It needs no network
  of its own: Core fetches every request of a page (E3). The in-browser controls of `PI-06` stay; the
  network becomes a second wall behind them.
- **D9 SearxNG joins an internal network with the API only, and reaches its engines through a relay
  and the plane.** A relay runs in SearxNG's network namespace (O7), listens on `127.0.0.1:3128`,
  which SearxNG's `outgoing.proxies` names (O8), and passes each connection to the plane's search
  socket byte for byte; it decides nothing. The plane accepts `CONNECT` to port 443 of a host on
  the operator's search host list, resolves it itself with principle VI (every answer public) and
  pins it. SearxNG keeps no cache in the platform's Redis, which it can no longer reach (M3), and
  reads its secret from `SEARXNG_SECRET` (E7, O8); the fixed key leaves the shipped settings. The
  alternative of a TCP listener of the plane on SearxNG's network was weighed: it needs no relay,
  but the plane would join a second network and its rules would need an exception for that
  network's addresses, which compose would then have to fix.
- **D10 The planes are Project David's code; no third-party gateway.** agentgateway (O5), Envoy or
  Squid could tunnel and allow-list, and Docker's MCP gateway (O6) fronts MCP servers, but each
  would hold a second implementation of principle VI outside the invariant suite and its kill list,
  in another configuration language, as another binary to pin and patch, built for a role (an
  inbound front door for agents) that Core's API already plays. The coding proxies' parts are
  already proven here (E9).
- **D11 Bounds and the record.** Proposed defaults, which the operator may replace with other
  positive bounds only: per owner 32 tunnels at once and 600 per minute; per Run 16 at once; 1,024
  at once in all; for `web` and `favicon` tunnels 64 MiB in, 4 MiB out, 120 seconds of life and
  30 idle; for `mcp` tunnels 256 MiB in, 64 MiB out, an hour of life and 300 seconds idle (the MCP
  client's own read timeout); for the search socket 64 at once and 600 per minute in all, 16 MiB
  in, 1 MiB out, 60 seconds of life and 30 idle. One record line per tunnel,
  `agent_egress_tunnel`: plane, purpose, owner pseudonym (`-` for search), Run (`-` when none),
  host name, address class (`public` or `operator`), port, outcome, bytes each way, seconds; never
  a path, query, header or body. Measurement may change the defaults (M4, section 10).
- **D12 The shared core is a package of its own, `outbound/`.** It receives what more than one plane
  uses: the wall and privilege drop, the destination helpers and the upstream TLS context, the
  operator's private networks, the socket listener and its volume handling, bounds counters, the
  record line, and settings that read positive integers and absolute paths. Principle VI's module
  stays where it is (Core calls it too). Each plane keeps its own rules, protocol and settings. The
  move changes no behaviour; the kill list, whose paths follow the move, is its proof.
- **D13 A new context, `gateway`.** Its aggregates are `EgressPlane`, `EgressTunnel` and
  `NetworkPlacement` (data-model.md). The context `tooling` keeps MCP registrations and origins,
  and its rules about them are restated, not moved; the rule that the planes import only the shared
  core is architecture (`INV-ARC-04`, context `platform`).
- **D14 A MINOR amendment of principle VI.** It adds a requirement (the plane, the placement of the
  browser and SearxNG) and weakens nothing; the unsafe setting is an exception to the new
  requirement only. The words are in [plan.md](plan.md).
- **D15 The governed deployment tool learns every service that runs a Core image.** It pins,
  recreates and health-checks the plane with the API (E15), refuses a base compose file in which a
  Core image's pin is missing or ambiguous, and stays as strict about every other change.
- **D16 Refusals keep today's classes.** A plane refusal of an address raises `OutboundPolicyError`
  with the fixed text that Core's policy gives today; an unreachable plane or upstream fails as a
  connection error does today; a bound is the one new text ("The outbound gateway's limits were
  reached."), in the same class. Every route keeps its status (E14).
- **D17 What stays outside the plane.** The destinations that the operator configured (model
  providers, the billing service, the git host's API, the stack's own services) are reached as
  today (`INV-AUT-05`); a closed API that has no route to the internet is a later step (spec,
  User Story 6).
- **D18 One build pull request, after the coding agent's open one.** The move of D12 changes the git
  proxy's imports, which are only in that pull request, so the build starts once it has merged, or
  joins it if the maintainer prefers (M2).

## 5. Relation to each bounded context

- `gateway` (new): the planes, the tunnels and the placement of the browser and SearxNG.
- `tooling`: `INV-TOL-04` (an MCP destination is also checked by the plane) and `INV-TOL-05` (the
  pinned connection is a tunnel of the plane) are restated; `PI-06` (a web read's requests leave
  only through the plane; the browser shares a network only with the API) is restated.
- `coding`: no rule changes; the code locations of `INV-COD-14`, `15`, `19` and `20` move to the
  shared core where their code moves.
- `authority`: `INV-AUT-05` is unchanged; `INV-AUT-18` is restated (a shipped service's settings
  hold no secret, E7); a webhook sender, if one is ever added (`INV-AUT-19`), joins the closed list
  as a plane client.
- `platform`: `INV-ARC-04` (the planes and the shared core).
- `sandbox`: unchanged; the sandbox's network and its proxies' sockets stay as they are.
- `distribution`: the self-host stack's compose files change with the others (spec 011).
- `identity`, `runs`: the record names the owner's pseudonym and the Run; no new data.
- `sdk`: unchanged.

## 6. Assumptions made (no sign-off was waited for)

- The words "common outbound agent gateway module" were read as a question about structure (one
  module, one process or one product) and answered for all three (D1).
- The gap was read as the connections of Core whose destination a tenant or a model chooses
  (principle VI's scope) and the services that render or parse what they bring back; the
  operator's own destinations stay outside (D17).
- The build waits for the coding agent's open pull request (D18).

## 7. Left to the maintainer

- **M1** Gateway mode on by default, failing closed when the plane is missing, with the named unsafe
  setting for direct connections (proposed, D6). Alternative: direct by default for one release,
  with a warning at start, and gateway mode in the shipped files only.
- **M2** One build pull request, whose first commit moves the shared core (proposed, D18), or two:
  the agent plane and the placement first, the move after.
- **M3** SearxNG without a cache (proposed: its limiter is off and Core is its only client), or a
  Valkey of its own on its internal network.
- **M4** The bounds' defaults of D11, confirmed or changed after the measurements of section 10.
- **M5** The search host list: exact names, shipped with the hosts of the engines that the shipped
  settings enable (proposed), or any public host at port 443 with no list.
- **M6** The later steps (a closed API; an MCP-aware plane for untrusted clients) stay design only
  until a client needs them (proposed).
- **M7** Ports of web reads: any port, as today (proposed, no change), or the plane refuses a list
  of ports that no web page needs (mail, for example).

## 8. Risks

- **R1 The browser needs a network that the design removes.** The pinned browserless image might
  try to reach the outside at start. Mitigation: the real-image job starts it on the internal
  network and renders a page (SC-003); the in-browser dead proxy already refuses such requests today.
- **R2 SearxNG without Redis, or with changed engine hosts.** Mitigation: the real-image job runs a
  query through the plane; the record names every refused host; the operator extends the list.
- **R3 Private MCP servers on a compose network.** A deployment that runs an MCP server as a service
  on the platform's shared network loses it until the operator moves it to a network of its own
  and attaches the plane there (D7). The migration plan says so, and the plane's record shows the
  refusals.
- **R4 Latency.** Each connection gains a socket hop and a tunnel's head; a web read opens one
  tunnel per origin, as it opens one pinned connection per origin today. Measured before release
  (SC-005).
- **R5 The plane is a single point of failure for web reads and MCP calls.** Mitigation: it restarts
  by itself, the deployment tool checks its health, and failing closed makes an outage visible
  instead of silently unguarded.
- **R6 The plane trusts Core's head.** Only the API mounts Core's socket, so only Core can name an
  owner or a Run. A compromised API process could still connect directly, because the API keeps its
  route to the internet for the operator's destinations; the plane defends against a mistake in
  Core's code, not against Core's compromise. The closed API (User Story 6) would.
- **R7 The deployment tool is on the production path.** Its change is part of this design's review,
  is tested offline, and keeps every other refusal.
- **R8 The relay's namespace.** The relay joins SearxNG's namespace when it is created; if SearxNG is
  recreated alone, the relay must be recreated too. Compose does that with `depends_on`; the
  migration plan's checks include a query through the plane after any change of SearxNG.

## 9. Alternatives considered

- **One process for the three planes.** Rejected (D1): one blast radius for tokens, the CA key and a
  hostile client's traffic; one failure for all three; one switch.
- **One plane per destination type for Core (an MCP plane, a web plane).** Rejected for now: the same
  client (Core), the same policy and the same credentials (none); a purpose in the tunnel's head
  gives separate bounds and records without a second process.
- **Keep Core's in-process policy as the only wall.** Rejected: a bug in it, or a new client that
  skips it, reaches the platform's stores; no bounds or record per owner; the browser and SearxNG
  stay on the shared network.
- **Firewall rules in the API's own container.** Rejected: the API must reach the stack's private
  services, and rules in one namespace cannot tell Core's tenant-directed connections from its own.
- **The plane resolves names for Core.** Rejected (D2): two lookups can disagree, and Core's pinning
  rules would no longer describe what reaches the network. Used for SearxNG, which sends names.
- **A third-party gateway as a plane.** Rejected (D10).
- **An MCP-aware plane now, injecting credentials.** Deferred: Core already holds the owner's
  credential (`INV-AUT-17`); injection matters only for an untrusted client (spec, User Story 6).
- **Internal networks only, no plane.** An API with no route to the internet is the closed API, a
  later step: the operator's own destinations would need a plane of their own first.

## 10. Measurements (planned, before release)

- A web read of the same ten public pages and an MCP discovery and tool call against the same
  server, with and without the plane: median and 95th percentile of the whole call (SC-005).
- The plane's memory at rest and with 64 tunnels open; its CPU with 64 tunnels moving data.
- The time from a stopped plane to the first failed call and to the first logged warning.
