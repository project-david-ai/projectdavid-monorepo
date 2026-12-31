# Research: Outbound gateway

**Date**: 2026-12-20 | **Base**: `775cad8` (the head of the pull request of spec 016's phases 2c and 3,
which holds the git proxy; the rest is also on `dev` at `8014be0`) | **Spec**: [spec.md](spec.md)

This file holds what the design rests on: the facts about the platform as it is, the facts from
outside, the decisions with the alternatives that were weighed, what was left to the maintainer, and
the risks; then the measurements of the build (section 10), what the build changed from the
design (section 11) and which code decides and which enforces (section 12). Code facts were read
at `775cad8`, those of section 12 at the head of the branch; each comes with a command that
reproduces it from the repository root (line numbers are not given because they move). Outside
facts were read on 2026-12-20; each names its source.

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
- **E4** (the SERP read of `html.duckduckgo.com`) had no caller and was removed on 2026-12-27
  (009 T031).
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
  service of the stack (the sandbox, its drain and the relay of a computer shell's viewers, the coding tool and workspaces, SearxNG, the
  browser over CDP, the vector store, the ingestion query service, Core's own API for delegations,
  Firecrawl clients at `localhost:3002`, which no compose file runs); an endpoint the operator
  configured (the model providers, the managed billing service, the platform tools' billing service,
  the git host's API and, since 2026-12-30, AWS's sign-in service where owners may connect their own
  AWS accounts: [009](../009-tool-integration/spec.md), FR-022).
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
  holds live tokens; the egress proxy holds the CA key that it terminates TLS with and, since
  spec 016 T047, the owners' network credentials of its live sessions, in memory; the agent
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

The maintainer approved the design on 2026-12-20 as proposed, so each item below took its proposed
answer and was built so. M4 keeps the bounds of D11: the measurements of section 10 give no reason
to change them.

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

- **One process for the three planes.** Rejected (D1): one blast radius for tokens, the CA key, the owners' network credentials
  and a hostile client's traffic; one failure for all three; one switch.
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

## 10. Measurements (on the build machine, 2026-12-20)

Planned: a web read of the same ten pages and an MCP discovery and tool call against the same
server, with and without the plane (the median and 95th percentile of the whole call, SC-005); the
plane's memory at rest and with 64 tunnels open, and its CPU with 64 tunnels moving data; the time
from a stopped plane to the first failed call and the first logged warning.

How: the dev compose file's plane, run as the real-engine probe runs it (the sandbox image's stand-in
with Core's source), Core's own clients in a container of the API service (`PinnedWebEgress` with a
new connection for each read, as the web reader opens one; `McpOutboundTransport` and
`RemoteMcpClient` with a new session for each discovery or call), the probe's MCP server (the MCP
SDK's own, on the plane's network for the plane and on the API's network for direct connections),
and ten pages of 4 to 192 KiB served from a public address on the host. Docker Engine 29.9 inside a
gVisor-sandboxed build machine with a few cores and no internet: the numbers are the plane's own
cost, without the internet's, and are to be taken again on a release host with public pages before
a release that turns the plane on (SC-005).

| Whole call, milliseconds (median / 95th percentile) | Direct | Through the plane |
|---|---|---|
| A web read (10 pages, 20 rounds) | 8.0 / 15.9 | 8.3 / 19.5 |
| An MCP discovery (a session and its list of tools; 20) | 6.2 / 9.3 | 7.6 / 9.3 |
| An MCP tool call (a session and one call; 20) | 9.1 / 10.2 | 8.7 / 9.6 |
| One more request on an open connection (59) | 0.7 / 1.0 | 1.5 / 2.0 |

- A tunnel costs a Unix socket hop and its head: about 6 ms more for a connection's first request
  on this machine (5.3 ms directly, 11.1 ms through the plane, the connection included) and under
  1 ms for each later request on it. An MCP session keeps one tunnel for all its requests.
- The plane's resident memory: 21.4 MB at rest, 22.6 MB with 64 tunnels open (about 20 KB a
  tunnel), 25.3 MB at its peak with 64 tunnels moving 8 MiB each (512 MiB in 0.66 s, about
  800 MB/s, for 0.67 s of the plane's one thread: about 1.3 CPU-seconds a gigabyte).
- A stopped plane: the next web read fails with Core's connection error 14 ms after it starts, and
  Core logs `agent egress plane unreachable` with that first failure, then at most once a minute.
- What the measurements found: the plane's connections to a destination kept Nagle's algorithm on
  (asyncio turns it off only on a socket made with `IPPROTO_TCP`), so the second write of a request
  (its body after its head) waited for the destination's delayed acknowledgement, up to 40 ms. Before
  the fix, against a test server that also kept Nagle's algorithm on, an MCP discovery took 99.7 ms
  through the plane and 51.9 ms directly. The plane now sets `TCP_NODELAY` on every connection to a
  destination (a unit test proves it), and the table above is after the fix.

## 11. As built

The build follows the design; where it differs, the difference and its reason are here.

- **Approval.** The maintainer approved the design on 2026-12-20 as proposed (M1 to M7 as proposed);
  one pull request carries the design and the build, after the pull request of spec 016's phases
  2c and 3, onto whose head it was built.
- **The shared core** (`outbound/`) holds `wall.py`, `destinations.py`, `private.py`, `hosts.py`
  (exact host names and host lists, which the coding egress proxy, the agent plane's search host
  list and Core's git routes use), `record.py` (what a record line may show of a host or a method)
  and `tunnel.py` (the agent plane's head and answers, the one format that Core and the plane both
  read). The planned `listeners.py`, `bounds.py` and `settings.py` were not built: each plane keeps
  its own listeners, counters and settings readers, because their sockets (one per session, or two
  fixed ones), their counters (per session, or per owner and per Run) and their settings differ, and
  moving the coding proxies' code would have changed their proven paths for no gain. `INV-ARC-04`
  holds either way: no plane imports another, and the shared core imports no plane.
- **The search socket** is part of `agentegress/plane.py` rather than a `search.py` of its own; its
  rules are `INV-GWY-05`'s.
- **Core's side** (`services/agent_egress_client.py`) gives the `httpx` and `httpx2` pools a network
  backend through the pool's `_network_backend`, the seam of the pinned `httpcore` and `httpcore2`
  (research E17); a transport whose pool cannot take it is refused, and the suite checks every
  client on the closed list. `RemoteMcpClient` now requires the caller's client: given none, the MCP
  SDK would open one of its own, around the plane. A Run id that is not of the head's form is sent
  as its SHA-256, so the head never carries a caller's text.
- **Forwarding.** A side that ends passes its end on (half-close); when the other side then stays
  idle, the plane closes the tunnel as `forwarded`, not `cut`, because the exchange was over.
- **The wall's own addresses.** On a real engine, the plane did not start when the operator's MCP
  server sat beside it on one network: the check after the rules probed the neighbours of the
  server's `/32`, and one of them was the plane's own address, which the kernel's local table reaches
  before any rule. The check now passes over the namespace's own addresses and nothing else
  (`INV-GWY-03`, a proof and three required mutants, and the real-kernel test); the plane still
  refuses to start when a listed network holds one of its own addresses.
- **SearxNG's secret.** The deployment's environment file keeps `SEARXNG_SECRET_KEY`, the name that
  the generator and the examples already used, and the compose files pass it to SearxNG as
  `SEARXNG_SECRET`, the name SearxNG reads, refusing to start without it
  (`${SEARXNG_SECRET_KEY:?...}`). The design's placement contract named `SEARXNG_SECRET` in the
  environment file itself (network-placement.md, section 5, rule 4). The three shipped copies of
  SearxNG's settings are now identical: Core's copy took the platform's engines.
- **The deployment tool** moves with the API every service of the base compose file that runs the
  API's image (the coding proxies and the plane): it pins, recreates, health-checks (the plane's
  socket must be a socket) and rolls them back together, and refuses a compose file in which their
  image references differ from the API's. Before, it required exactly one line with the API's
  image, so a compose file with the coding proxies (three such lines) could not be deployed by it.
- **The real-engine probe** (`apps/core/tests/sandbox_isolation/agent_egress_network.py`, the image
  job of the sandbox-isolation workflow) starts the compose file's plane, relay, SearxNG and browser
  with Core's own clients in a container of the API service. It shows Core's MCP client listing an
  operator's server's tools through the plane, the web egress reading a public page, the web reader
  rendering that page in the browser's own image (the page's script runs) while the browser's
  container has no route out (R1: the browser needs no network of its own), SearxNG answering
  through its relay with its engines on the plane's record (R2, O8), the plane's own refusals, and no
  path, query or header value in the plane's or the relay's log. Five of its checks need the
  internet (the plane resolving a public name, the web read, the render, the plane opening the
  engines' hosts for SearxNG through the relay, and the plane's record of the page read): they run
  only in CI, and every other check passed on the build machine. The first CI run got a 502 from
  the plane for each of the three engine hosts while every check around it passed, and the plane's
  code, unchanged, opened all three on its first try in the next run. The engines' check now gives
  a 502 or a 504 up to five tries, as the proxies' probes do for a public name, and when it still
  fails it prints the plane's record of those tunnels, the container's settings and what the
  plane's own user finds in its container for each name (the answers of Docker's resolver and of
  the public ones, the lookups, the connections, and the plane's own resolution and connection),
  so that a failure of this kind says where it stopped.
- **The launcher's stacks.** The launcher's reconciliation was run with the previous release's
  compose file as an unmanaged runtime's own copy and this one's as the packaged file: its overlay
  adds the plane, the relay, the three networks, the two volumes, SearxNG's `SEARXNG_SECRET` and
  the API's wait for the plane, and nothing else (016 E45: no mount, network or image of an
  existing service). Such a stack keeps its API image and its direct connections until its
  operator moves the API to an image with gateway mode and follows the migration plan (plan.md); a
  managed runtime copies the shipped files again at every start and gets the whole arrangement.
- **Not built**, as planned: the later steps of User Story 6 (T024, T025). The measurements on a
  release host (section 10) are for the release, not for this pull request.

## 12. Which code decides and which enforces

The maintainer asked, after the build, which process runs each function of `outbound/`, whether it
decides who may do what or enforces a decision, and where a service decides. Read at the head of
this branch. To reproduce: `grep -rnE "entities_api\.outbound|outbound_network_policy import"
apps/core/src/api --include=*.py` lists every import of the shared core and of Core's policy module
by file (add `-A8` for the names of a long import). A file runs in the process of its package,
except the two that the answer names.

Three words. **Decides** (a policy decision point) is code that needs an owner, a Run, a tenant, the
operator's settings or a grant to answer who may do what. **Enforces** (a policy enforcement point)
applies a decision that it was handed, or a rule that is the same for everyone, to a connection: the
wall, a pinning, a limit, the record, the tunnel. **Format** is what both sides read (a list, the
parser of a setting, a head); it answers nothing alone. In the table, *API* is Core's API, *plane*
the agent egress plane, *egress* the coding egress proxy and *git* the git proxy.

**The answer: nothing in `outbound/` decides.** Of its 19 rows, 12 enforce and 7 are format. The
code that decides is Core's: `egress/policy.py` (who gets network, and to which hosts),
`services/coding_git.py` (who gets git, for which repository and branch, with which token) and
`services/outbound_network_policy.py` with the clients that call it (the web egress, the MCP
transport and the favicon resolver: which origin and address a model's or a tenant's connection may
reach, and which owner and Run its head names). Two files do not sit where they run:
`egress/policy.py` is in the egress proxy's package but runs in Core's API (the proxy takes only
`switch_from_env` and `EgressConfigError` from it), and `gitproxy/host.py` is read by Core's API and
by the git proxy.

| Function | Runs in | Kind | What it does |
|---|---|---|---|
| `public_destination`, `Unresolved` | plane (SearxNG's socket), egress, git | enforces | Resolves the name itself, requires every address to be public and pins one; a lookup that fails is `Unresolved` (no address was found, so none was refused). |
| `private_destination` | egress, git | enforces | The same, inside the networks that the operator listed for one origin. |
| `upstream_context` | egress, git | enforces | TLS to the upstream against the public roots; with the operator's CA too, for its private origins only. |
| `exact_name` | API, plane, egress | format | The syntax of one host name. The API checks declared hosts, the hosts of a declaration's credentials, a repository's host and the host of a credential that an owner stores; the plane its search hosts at start; egress each tunnel's host, the marks that Core sends and the host of each credential that Core hands it. |
| `operator_entry` | egress | format | The syntax of an entry of the list that Core sends when a session opens. |
| `parse_entries`, `HostListError` | API | format | Read the operator's host lists. |
| `HostList.of`, `.entries`, `.without` | API; egress (`of`) | format | Core composes a session's list with them; egress rebuilds the list it was given. |
| `HostList` membership (`in`) | egress; API | enforces | Egress matches each tunnel's host against the session's list. Inside Core's decision, the same test reads the deny list. |
| `parse_private_origins`, `PrivateOrigins`, `.hosts`, `PrivateOriginsError` | API (`egress/policy.py`); egress (`egress/settings.py`) | format | One setting, `CODING_EGRESS_PRIVATE_ORIGINS`, read by both processes (F4). |
| `PrivateOrigins.networks_of`, `.networks` | egress | enforces | The networks that a marked host may resolve into, and the wall's exceptions. |
| `origin_host`, `private_network` | API; git (both through `gitproxy/host.py`) | format | Read the git host's settings (`CODING_GIT_GITHUB_URL`, `CODING_GIT_GITHUB_NETWORKS`). |
| `shown_host` | plane, egress | enforces | Audit: what a record line may show of a host. |
| `shown_method` | egress, git | enforces | Audit: what a record line may show of a method. |
| `head`, `target` | API | format | Core's decision as the plane reads it: the pinned address and port, the purpose, the origin, the owner's pseudonym and the Run. Core refuses a connection with no owner before it writes a head. |
| `refusal`, `ESTABLISHED`, the other answers, `HEAD_LIMIT` | plane; the API reads `ESTABLISHED` and `HEAD_LIMIT` | enforces | The tunnel's answers and the head's limit. |
| `install`, `verify` | plane, egress, git (each at start) | enforces | The second wall: the refused networks and the operator's exceptions, proved before a connection is served. |
| `exception_networks` | plane (directly); `install` calls it for all three | enforces | Which of the operator's networks the wall may open: inside the private ranges only. |
| `drop_privileges`, `UNPRIVILEGED`, `WallError` | plane, egress, git | enforces | Root and every capability given up once the rules are in. |
| `refused`, `rule_message`, `effective_capabilities` | inside `wall.py`; `refused` also in the real-engine probes | enforces | Probe a refusal, write a rule, read the capabilities. |

Principle VI's functions (`services/outbound_network_policy.py`) are the one rule that runs on both
sides. Core calls its `resolve_*` functions to decide and pin; the plane calls `public_address` and
`operator_address` to check Core's pin again (`INV-GWY-02`); the proxies and the search socket call
the `resolve_*` functions through `destinations.py`, because they resolve names themselves.

What Core hands each plane, at this head, and nothing else:

- To egress, on Core's control socket: the attempt's key, the owner's hash, the session's host list,
  those hosts of it that Core marks as the operator's private origins and, for the hosts that the
  Run's snapshot names, the owner's network credentials (at most 8: the host, the kind and the
  value; spec 016 T047). It also sends an order to forget an owner's credential when the owner
  replaces or deletes it or begins erasure.
- To git, on the git proxy's control socket: the key, the owner's hash and a grant (the level, the
  repository, the session's branch, one token narrowed to the repository, and its expiry).
- To the plane, a head for each tunnel: the pinned address and port, the purpose, the origin, the
  owner's pseudonym and the Run.

Where a service decides, and whether it matters:

- **F1 The plane alone decides which hosts SearxNG may reach.** A tunnel from SearxNG's relay must
  name a host of `AGENT_EGRESS_SEARCH_HOSTS` (the hosts of the shipped engines by default) at port
  443; the plane resolves it and pins one address. Core is not on that path and SearxNG's traffic
  names no owner or Run, so the decision cannot be by who: it is the operator's one list. The relay
  reads nothing and decides nothing. Keep.
- **F2 The plane decides again which networks an MCP origin may reach.** After Core decided and
  pinned (D2, D7), `address_class` checks the head's address against the plane's own copy of
  `PROJECT_DAVID_MCP_PRIVATE_ORIGINS`, read once at start (contracts/agent-egress.md, 3.2). Core's
  API reads that setting from its environment file and the plane as a passed-through variable, so two
  readers hold one setting, each until its own container is recreated. A drift fails closed or
  changes nothing: a plane that holds less than Core refuses with `not_permitted`, which its record
  shows, and a plane that holds more changes nothing, because Core refused first. Keep.
- **F3 The plane's bounds are per owner and per Run, from the head.** It cannot check either (R6);
  the volume of Core's socket is the only authentication. They are quotas, not permissions: a wrong
  label spends the wrong counter and opens nothing. Keep.
- **F4 The egress proxy decides which listed hosts resolve into private networks.** Core marks the
  operator's private origins on a session's list; the proxy keeps the marks that its own
  `CODING_EGRESS_PRIVATE_ORIGINS` lists too and resolves those inside the origin's networks (T058).
  It takes two keys by design: a mark that Core made alone opens nothing. The rest of its rules are
  the same for every session: the list, downloads only, no credential from the guest, its bounds.
  Since T047 it also adds one header to a tunnel's own host, after every check: the owner's
  credential that Core handed it for that host, each entry checked again, kept in memory for the
  live session alone and dropped when Core says to forget it. It decides nothing about whose
  credential that is or which hosts carry one: Core's admission read the owner's rows for the
  hosts that the Run's snapshot names (INV-COD-29, INV-COD-30). Keep.
- **F5 The git proxy decides what a granted session may do with its repository.** From the grant
  and the bytes alone it admits that repository only; refuses a push to a fetch grant; takes a push
  only as one ref, the grant's branch, never a deletion, and only a creation or a fast-forward that
  the pack or the host's own answer proves; refuses push options, a certificate and a shallow push;
  and uses a token for an hour at most, whatever expiry it came with. Core reads a push's record
  afterwards and never sees its bytes, so this cannot move to Core. No owner enters it. Keep.
- **F6 Outside the gateway, the sandbox service caps live coding sessions per owner**
  (`CODING_SESSIONS_PER_OWNER`, 2 by default) from the owner id of Core's admission: a quota keyed
  by an identity that Core supplies, like F3. It decides nothing about network or git: it mounts the
  socket that Core named and no other.
- **F7 The egress proxy keeps one owner's kept answers apart from another's (T083).** With the
  operator's cache on (`CODING_EGRESS_CACHE_MB`, which the proxy alone reads), the proxy decides
  what to keep and to whom to give it. A key begins with the owner's hash from Core's `open`, then
  the host, the target and two headers, so an answer goes only to a session of the owner that
  fetched it, only for a request that passed the tunnel's checks, the request's rules and the
  session's bounds, and never for a host that carries the owner's credential or for a private
  origin. A wrong hash could give a session an anonymous answer that another owner had fetched;
  it could open no host, no network and no credential. It needs only the label that Core already
  sends. Keep.

**What follows.** No service decides by who, except to count and to keep one owner's kept answers
apart from another's: the plane's tunnels and the sandbox service's sessions are bounded per owner
(F3, F6), and the egress proxy's cache is keyed by owner (F7). Every other decision in a service
comes from a grant (F5), from a list or a credential that Core handed it (egress) or from the
operator's settings (F1, F2, F4). Core is the one place that grants or withholds network, git, an
origin or a credential; the services apply what it grants. One move was left alone, because it
changes the path of proven code (the kill list follows each mutant's file) and no behaviour:
`egress/policy.py` under `services/`, so that a package holds only what its process runs.
