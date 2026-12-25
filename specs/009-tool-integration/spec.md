# Feature Specification: Tool integration and outbound network

**Feature Branch**: `009-tool-integration`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Tool integration bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Tool integration is the anti-corruption layer between tenants, models and the network. It owns
the outbound network policy (which addresses and origins the platform may reach), tenants' MCP
server registrations, and the pinned connections the platform opens to them; Run execution
([005](../005-run-execution/spec.md)) drives model-directed web reads through it. Its rules are
the invariants `INV-TOL-01` to `INV-TOL-07` and the process invariant `PI-06` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_tooling.py`, and INV-TOL-06 and INV-TOL-07 in `test_coding_outside.py`. Where the code
does not keep a rule, the rule still stands and the shortfall is a registered gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Models cannot make the platform fetch internal addresses (Priority: P1)

During a run, a model reads web pages that a prompt or another page pointed it to. The platform
fetches them only from public destinations, under the same policy as MCP traffic, whatever the
URL or the DNS answer says.

**Why this priority**: server-side request forgery reaches cloud instance metadata, the vector
database and internal services of every tenant (GAP-04 was critical; closed 2026-12-11).

**Independent Test**: `cd tests/invariants && python -m pytest test_tooling.py -k
"web_read or public_page"`.

**Acceptance Scenarios**:

1. **Given** a model-directed read of the cloud metadata address, a loopback service, a private
   address, a name that resolves inward or a public page that redirects inward, **When** the web
   reader runs, **Then** it is refused and no request reaches an internal address (PI-06;
   GAP-04, closed).
2. **Given** a public page, **When** it is read, **Then** every request of the read goes to the
   address that was checked for its origin, with the original Host and TLS name, even if DNS
   answers differently later, and the browser fetches nothing itself (PI-06).
3. **Given** a public page whose own requests (XHR, frames, scripts, redirects, WebSockets, or
   requests the browser makes without interception) aim at internal addresses, **When** it is
   read, **Then** none of them reaches an internal address and the model sees none of their
   content (PI-06).

---

### User Story 2 - Only public, unambiguous destinations are reachable (Priority: P1)

The outbound policy decides what is public and what an origin is. Only ordinary global unicast
addresses are public, and an origin is a plain http or https host with a valid port and nothing
that could be read two ways.

**Why this priority**: every outbound path depends on these two definitions; a hole in either is
a hole in every path.

**Independent Test**: `cd tests/invariants && python -m pytest test_tooling.py -k "unicast or
ambiguous"`.

**Acceptance Scenarios**:

1. **Given** private, shared, loopback, link-local, multicast, reserved, IPv4-mapped, tunnelled
   or cloud wire-server addresses, **When** they are checked, **Then** none is public
   (INV-TOL-01).
2. **Given** an endpoint with credentials, a percent-encoded or control character in the host,
   an unsupported scheme or an invalid port, **When** it is parsed as an origin, **Then** it is
   rejected (INV-TOL-02).

---

### User Story 3 - My MCP servers are mine and reached safely (Priority: P1)

A tenant registers MCP servers for their assistants. Registrations are owner-scoped, keyed by
their canonical URL, must use HTTPS to public addresses unless an operator allow-lists the exact
origin, and every connection is pinned to the address it resolved once. A Run that calls such a server keeps
one session with it, which ends with the Run.

**Why this priority**: a registration is a URL the platform will connect to with the tenant's
credentials; a rebinding or a laundered DNS answer turns it into an internal request. And a session that
outlives its Run holds a connection for nobody and its owner's account as active, which kept accounts from
being erased (GAP-120 was medium; closed 2026-12-23).

**Independent Test**: `cd tests/invariants && python -m pytest test_tooling.py -k mcp`, and for the sessions
`python -m pytest test_coding_outside.py -k "session or goodbye or time_is_up"`.

**Acceptance Scenarios**:

1. **Given** two spellings of one endpoint (case, default port, fragment), **When** the same
   owner registers both, **Then** they are one registration; another port, path or owner makes
   another registration, and the same endpoint with other authentication conflicts
   (INV-TOL-02).
2. **Given** A's registration, **When** B reads, changes or deletes it, **Then** B is refused
   (INV-TOL-03).
3. **Given** a plain-HTTP public endpoint, or a DNS answer with any non-public address among
   public ones, **When** it is registered or connected, **Then** it is refused unless the
   operator allow-list names its exact origin and networks (INV-TOL-04).
4. **Given** an open MCP session, **When** a request goes to another origin or would resolve DNS
   again, **Then** it is blocked; the original Host and SNI are kept on the pinned address
   (INV-TOL-05).
5. **Given** a Run that called a tool of an MCP server, **When** the Run has completed, failed or been
   cancelled, or its client went away in the middle of it, **Then** its session with the server has ended,
   within 30 seconds also where the server does not answer the goodbye, no Run waited for that, and the
   owner's account can be erased (INV-TOL-07; GAP-120, closed).
6. **Given** a Run that waits for a tool of its caller's, **When** its answer comes within an hour, **Then** the
   Run goes on in the session that it had; an hour without a call ends the session, and a call that comes
   later opens a new one (INV-TOL-07).

---

### User Story 4 - What a Run looks up is not in the operator's log, and no key is (Priority: P2)

A Run searches the web and reads pages for its user. What it searched for and which pages it opened stand in
the user's thread, and the log of the deployment does not repeat them. Nor does it hold the key that an owner
put into the address of an MCP server.

**Why this priority**: a search says what its user works on, and a key opens the server to whoever has it.
The log has other readers than the thread, and an account's erasure does not reach it (GAP-118 was medium;
closed 2026-12-23).

**Independent Test**: `cd tests/invariants && python -m pytest test_coding_outside.py -k "log_line or log_names or log_holds"`.

**Acceptance Scenarios**:

1. **Given** any Run, a coding one or not, **When** it searches the web, opens a page, reads on in it or looks
   something up on it, and when one of these fails, **Then** no log line of Core holds the words or the
   address, and the lines still say which Run used which tool (INV-TOL-06; GAP-118, closed).
2. **Given** an MCP server with a key in the path or the query of its address, **When** its tools are looked up or
   called, and when that fails, **Then** each line of Core that names the server holds its origin, such as
   `https://tracker.example`, and nothing behind it, the lines of the libraries and a failure's stack trace
   included (INV-TOL-06; GAP-118, closed).
3. **Given** a deep research Run, **When** one of its workers calls a tool, writes a note down or hands its report
   back, **Then** Core's log says that it did and how long the text is, and holds nothing of the text
   (INV-TOL-06; GAP-118, closed).

### Edge Cases

- DNS rebinding: a name that resolves public at registration and private later is defeated by
  resolving once per connection and pinning the address (M-TOL-10 re-resolves and is killed).
- Mixed DNS answers: one public address must not launder private ones (M-TOL-07).
- Operator exceptions: `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` allow-lists exact private origins and
  their networks; nothing else bypasses the policy.
- The favicon resolver and the MCP transport already used the policy; the web reader did not
  (GAP-04, closed 2026-12-11). It now fetches every request of a read through
  `web_egress.py`, follows redirects itself (Playwright would let the browser follow them
  without interception), and gives the browser context a dead proxy so that anything that
  escapes interception fails. WebRTC sends UDP from the browser itself, around the proxy and
  the routes, so the page gets no WebRTC either: an init script removes its constructors and
  refuses `window.open`, and a window that a link or a form opens is given no document.
- A page's script can write what its requests return into the document the model reads, so
  every request of the page, not only the first navigation, has to pass the policy.
- Core connects directly where a deployment has switched the outbound gateway off. It then writes one line for
  each connection that leaves, as the gateway does: the purpose and the host, never a path or a query
  ([017](../017-outbound-gateway/spec.md)). INV-TOL-06 keeps that record: it says that a page of a site was
  opened and not which.
- A session with an MCP server is a task of its own in the worker that runs the Run. A call that arrives just as
  its hour is over is still served; one that arrives while it says goodbye gets a new session.
- A Run whose state cannot be read at its end keeps its sessions until their hour is over: ending the session
  of a Run that only waits for its caller would lose what the server keeps for it.
- Real network traffic, the headless browser and DNS are replaced by stand-ins in the suite.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (public addresses): Only ordinary global unicast addresses MUST count as public.
  Invariant: INV-TOL-01.
- **FR-002** (origins and identity): An outbound origin MUST be unambiguous, and an MCP
  registration's identity MUST be its canonical URL. Invariant: INV-TOL-02.
- **FR-003** (registration scope): MCP registrations MUST be owner-scoped. Invariant: INV-TOL-03.
- **FR-004** (permitted destinations): An MCP destination MUST use HTTPS and resolve only to
  public addresses, unless an operator allow-list names its exact origin and networks.
  Invariant: INV-TOL-04.
- **FR-005** (pinned connections): An MCP connection MUST be pinned to one authorised origin and
  one resolved address for its lifetime. Invariant: INV-TOL-05.
- **FR-006** (web reads): Every request of a model-directed web read, its redirects and the
  page's own requests included, MUST pass the outbound policy, go to the address checked for
  its origin, and MUST NOT reach internal, loopback or metadata addresses. Invariant: PI-06
  (enforced since GAP-04 was closed).
- **FR-007** (the log): No log line of Core MUST say what a Run searched the web for, which page it opened or
  what it looked for there, nor what a research worker noted and handed back, and of the address of an MCP
  server a line MUST hold the origin at most, a library's own lines included. Invariant: INV-TOL-06 (since
  2026-12-23, when GAP-118 was closed).
- **FR-008** (sessions with MCP servers): The session that a Run opened with an MCP server MUST end with the Run,
  however the Run ended, and MUST hold up neither the Run nor the erasure of its account. A Run that waits for
  its caller MUST keep it, for an hour without a call at most. Invariant: INV-TOL-07 (since 2026-12-23, when
  GAP-120 was closed).

### Key Entities *(include if feature involves data)*

- **McpServerRegistration** (aggregate root): owner, name, URL, normalised URL and identity key,
  transport, authentication and credential, timeout, enabled flag.
- **OutboundOrigin** (value object): scheme, lower-cased host, port.
- **McpConnection** (session): one authorised origin and one pinned address, of one Run, with which it ends.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 8 invariants of this context (7 aggregate, 1 process) are proved by at least
  one test (7 test functions at baseline, 10 since GAP-04 was closed, 24 since INV-TOL-06 and INV-TOL-07, with
  the 6 of the outbound gateway); checked by `test_registry.py`.
- **SC-002**: All required tooling mutants are killed (10 at baseline, 22 since GAP-04 was
  closed, 50 since INV-TOL-06 and INV-TOL-07); checked by `python mutation/run_kill_list.py --context tooling`.
- **SC-003**: After remediation, GAP-04 (critical) is closed and detected by its strict expected
  failure turning into an unexpected pass, and the web reader has its own required mutants.
  Met on 2026-12-11 (M-TOL-11 to M-TOL-22).
- **SC-004**: Every outbound path that a tenant or a model can influence goes through
  `outbound_network_policy` (constitution principle VI).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. Remediation was planned for the
  legacy `projectdavid-core` repository (AGENTS.md forbade edits under `apps/` until the
  cutover); at the maintainer's request the critical fix (GAP-04) landed in `apps/core` here, on
  2026-12-11, because Core fixes and releases now happen in this repository.
- The operator allow-list is trusted configuration; tenants cannot change it.
- Search providers and other outbound integrations that take no tenant- or model-chosen URL are
  out of scope.
- The code interpreter is not an outbound fetch of the platform: code that a model wrote has no
  network of its own under an isolating runtime, so it is governed by principle IX and the
  execution sandbox ([013](../013-execution-sandbox/spec.md)), not by the outbound policy of this
  context. Since constitution v3.0.0 (2026-12-19) the requests that a coding session makes through
  the platform's egress proxy ([016](../016-coding-agent/contracts/egress-and-abuse.md)) are
  outbound fetches of the platform: the proxy resolves each listed host name with this context's
  `resolve_public_destination`, forwards only when every address is public and pins the checked
  address for the session (INV-COD-15, in the context `coding`). Since constitution v5.0.0 (the
  same day) it also offers the operator's allow-list of private origins (016 T058): a host that
  Core marked as one of them, and that the proxy's own setting lists, is resolved with this
  context's `resolve_operator_destination`, every address inside the networks that the operator
  listed for that exact origin; the checks it shares with MCP's operator networks (link-local, the
  wire server, multicast, unspecified, scoped and IPv4-in-IPv6 forms) are one function,
  `operator_address`, so MCP's behaviour is unchanged. A name that does
  not resolve raises `DestinationUnresolved`, a kind of the policy's error, so that the proxy tells
  the guest that the host cannot be reached instead of refused (016 research E47); every other
  caller still treats it as a refusal. Since constitution v4.0.0 (the same day) the git proxy of
  coding sessions ([016](../016-coding-agent/contracts/git-push.md)) is a caller too: it reaches
  only the operator's git host (github.com and its API) over HTTPS, resolves it through the egress
  proxy's use of `resolve_public_destination`, forwards only when every address is public, pins the
  checked address for the session and follows no redirect (INV-COD-20, in the context `coding`).
  Since 016 T072 (the same day, with no amendment) the operator's git host may also be a GHE.com
  subdomain or a GitHub Enterprise Server; for a server on the operator's network the git proxy
  resolves its name with `resolve_operator_destination`, every address inside the networks that the
  operator listed for that exact origin (`CODING_GIT_GITHUB_NETWORKS`), and its own rules let
  through exactly those networks; without them every address must be public, as before
  (INV-COD-26, in the context `coding`). Since constitution v6.0.0 (2026-12-20) the egress proxy
  may also add the credential that the session's owner stored for the exact host of a tunnel
  (016 T047): it does so after the outbound policy has passed, so the policy's answer never
  depends on a credential and no function of this context changes (INV-COD-30, in the context
  `coding`).
- The agent harness ([014](../014-agent-harness/spec.md)) changes no tool rule: the opt-in gate of
  platform tools, the authorised consumer tools and the MCP tools are the same in Agent Mode and in
  ordinary chat (INV-HRN-07), and a tool call that was open when its worker was lost is never sent
  again, to an MCP server or anywhere else (INV-HRN-09).
- The registry of routed tools, the platform gate and the consumer and MCP gate are specified and
  proved in [015](../015-execution-authority/spec.md) (INV-AUT-01, INV-AUT-02, INV-AUT-09). The
  gate compares all twelve names that the dispatcher routes (it compared seven until GAP-31
  closed), and a function that the model names and its Assistant did not declare gets a refusal in
  fixed words and creates no Action. The outbound policy and the MCP registration of this context
  are consumed unchanged. The destination of a model call, the other outbound path that a tenant
  could influence, is the platform's choice (INV-AUT-05, GAP-33), so SC-004 holds for it too.
  The web reader's cache keys carry the tenant (the engine takes it from the owner of the Run, the
  HTTP tools from the owner of the key), so two tenants no longer share a cached page
  (INV-AUT-16, GAP-40). A user that an Assistant is shared with can use its MCP tools and never
  reads the credential behind them: the executor acts as the owner of the registration
  (INV-AUT-17). A call of `delegate_engineer_task`, whose feature was backed out, is answered in
  fixed words (INV-AUT-22, GAP-42), and a tenant cannot give a function the name of a scratchpad
  or delegation tool (INV-AUT-13, GAP-41).
- A Run that declares the coding tool uses the same web tools and MCP tools under the same gate and policy
  since 016 T141 to T145 (2026-12-23), and goes further in three ways, whose rules are in the context
  `coding`: each call is shown, asked about and recorded like the Run's commands (INV-COD-50), what comes
  back reaches the model marked as others' words (INV-COD-49), and a page is opened only at an address that
  the Run's owner, a search or a page that was read named (INV-COD-51). That last rule comes before the
  outbound policy and takes nothing from it. Other Runs behave as before, apart from the log (INV-TOL-06) and
  the end of their sessions with MCP servers (INV-TOL-07).
