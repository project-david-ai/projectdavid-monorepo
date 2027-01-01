# Feature Specification: Tool integration and outbound network

**Feature Branch**: `009-tool-integration`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature). Extended on
2026-12-26 from `dev` at e0e16e4: the platform tool invocation ledger and its billing hooks, the
outcomes and limits of a web read, the retrieval budgets of a research tree and the life of an MCP
registration. What the code did not keep then is closed since ([tasks.md](tasks.md), Phase 13). Extended on
2026-12-29 with a second search provider (FR-021), compared with `dev` at 4607329a on 2026-12-30, and extended
the same day with an owner's own AWS account behind AWS's MCP server (User Story 7, FR-022) and with what a
server's version of the protocol asks of a call (FR-023), on 2026-12-31 with what a Run does when a server
fails (FR-008), and on 2027-01-01 with the way into a person's own account behind an MCP server, such as Google's
for Gmail, Drive and Calendar (User Story 8, FR-024).

**Input**: The Tool integration bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Tool integration is the anti-corruption layer between tenants, models and the network. It owns
the outbound network policy (which addresses and origins the platform may reach), tenants' MCP
server registrations, and the pinned connections the platform opens to them; Run execution
([005](../005-run-execution/spec.md)) drives model-directed web reads through it. Its rules are
the invariants `INV-TOL-01` to `INV-TOL-23` and the process invariant `PI-06` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_tooling.py`, INV-TOL-06 and INV-TOL-07 in `test_coding_outside.py`, INV-TOL-18 and
INV-TOL-19 in `test_aws_account.py`, and INV-TOL-21 to INV-TOL-23 in `test_mcp_sign_in.py`. Where the code does not
keep a rule, the rule still stands and the shortfall is a registered gap.

Three parts were added after the baseline without a specification and are described here from the code
(from dev at e0e16e4): where the operator charges for platform tools, Core admits, records and reports
each `file_search` call ([User Story 5](#user-story-5---a-platform-tool-call-is-admitted-recorded-and-charged-once-priority-p1));
a web read answers each failure with a fixed code, and the retrieval of a research tree is budgeted
([User Story 6](#user-story-6---the-web-reader-says-what-happened-and-research-stays-within-its-budgets-priority-p2)).
Since 2026-12-26 the ledger's rules are invariants (INV-TOL-08 and INV-TOL-09, proved in
`test_tooling.py`), and so are the bounds on what is kept of a page (INV-TOL-10) and on what an MCP server
sends (INV-TOL-11); the web read's outcomes and the research budgets are proved by Core's own unit tests,
and no invariant of the catalogue covers them yet.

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
`python -m pytest test_coding_outside.py test_tooling.py -k "session or goodbye or time_is_up or fails_its_calls"`.

**Acceptance Scenarios**:

1. **Given** two spellings of one endpoint (case, default port, fragment), **When** the same
   owner registers both, **Then** they are one registration; another port, path or owner makes
   another registration, and the same endpoint with another authentication type conflicts
   (INV-TOL-02). With the same type the existing registration is returned as it is: another
   token is taken only by the credential route.
2. **Given** A's registration, **When** B reads, changes or deletes it, **Then** B is refused
   (INV-TOL-03).
3. **Given** a plain-HTTP public endpoint, or a DNS answer with any non-public address among
   public ones, **When** Core connects to it (to look up its tools, to attach them or to call one),
   **Then** it is refused unless the operator allow-list names its exact origin and networks
   (INV-TOL-04). Registration itself checks only the form of the URL and resolves nothing.
4. **Given** an open MCP session, **When** a request goes to another origin or would resolve DNS
   again, **Then** it is blocked; the original Host and SNI are kept on the pinned address
   (INV-TOL-05).
5. **Given** a Run that called a tool of an MCP server, **When** the Run has completed, failed or been
   cancelled, or its client went away in the middle of it, **Then** its session with the server has ended,
   within 30 seconds also where the server does not answer the goodbye, no Run that ended by itself waited for
   that, and the owner's account can be erased (INV-TOL-07; GAP-120, closed). A Run that its owner cancels waits
   for the server's answer, five seconds at most, and so does the look at a server's tools (GAP-271, closed).
6. **Given** a Run that waits for a tool of its caller's, **When** its answer comes within an hour, **Then** the
   Run goes on in the session that it had; an hour without a call ends the session, and a call that comes
   later opens a new one (INV-TOL-07).
7. **Given** a registration, **When** its owner changes it, **Then** an update takes a name, a timeout and the
   enabled flag and nothing else; a bearer token is replaced only by `PUT /v1/mcp/servers/{id}/credential`;
   deleting it removes its attachments, their tool definitions and its credential if nothing else uses it;
   and only the owner of an Assistant attaches or detaches tools (for a protected Assistant, the protected
   key's rule) (from dev at e0e16e4).
8. **Given** a server that answers a call or lists its tools with more than the platform accepts, **When**
   Core reads it, **Then** it stops at the bound, keeps none of it, and the model or the owner is told so in
   a fixed line (INV-TOL-11).
9. **Given** a disabled registration with tools on an Assistant, **When** a Run of that Assistant starts,
   **Then** its model is not offered those tools and the Run ends as any other (INV-TOL-12).
10. **Given** a server that speaks MCP 2026-07-28 or later and whose tool marks an argument, as GitHub's marks the
    repository's owner, **When** a Run calls the tool, **Then** the call repeats that argument in its header and
    the server answers it (INV-TOL-20; GAP-256, closed).
11. **Given** a Run in a session with a server, **When** the server refuses a call, does not answer it in time, goes
    away in the middle of it or was started again and no longer knows the session, **Then** the model reads what
    went wrong, the Run goes on, and its next call of that server opens a new session (INV-TOL-07; GAP-270,
    closed).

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

---

### User Story 5 - A platform tool call is admitted, recorded and charged once (Priority: P1)

*From dev at e0e16e4.* An operator can charge for platform tools through a service of its own. Core
holds no price and no balance: it records each `file_search` call in a ledger of its own, asks the
operator's billing service for admission before it retrieves anything, records the outcome and then
asks the service to settle the hold or to release it. With the switch off, which is the default,
nothing of this happens.

**Why this priority**: it is money. A hold that is never released takes from what a tenant can spend,
and a retrieval without an admission is work that nobody pays for.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_platform_tool_billing.py`.

**Acceptance Scenarios**:

1. **Given** the transport is off, **When** a Run calls `file_search`, **Then** it searches as before, with
   no ledger row and no request to a billing service.
2. **Given** the transport is on and the service admits, **When** at least one store answers, also with no
   hit, **Then** the attempt is recorded as completed and billable before Core asks to settle it; **When**
   every store fails, **Then** it is recorded as failed and not billable and Core asks to release it.
3. **Given** the service refuses for want of credit (402), **Then** nothing is retrieved, the model is told
   that the credit is not enough, and the attempt is recorded as failed and not billable.
4. **Given** the service cannot be reached, answers anything but 200 or answers a malformed body, **Then**
   nothing is retrieved, the model is told that billing authorisation failed, and Core asks to release what
   may have been held.
5. **Given** an administrator, **When** they ask for `GET /v1/tool-invocations/{attempt_id}`, **Then** they
   get the record; any other key gets 403.
6. **Given** a call whose client goes away, whose deadline passes or whose process stops, **When** the hold
   was asked for, **Then** the attempt reaches one outcome and the hold is settled or released (INV-TOL-08,
   INV-TOL-09; GAP-190 and GAP-191, closed 2026-12-26).

---

### User Story 6 - The web reader says what happened, and research stays within its budgets (Priority: P2)

*From dev at e0e16e4.* A model that reads a page learns why a read failed, in words that the platform
wrote, so that it looks elsewhere instead of repeating itself. In a research tree (the supervisor of a Deep
Research Run and its workers) the platform bounds the retrieval itself and accepts as evidence only what
was read and stored.

**Why this priority**: a failing page that a model retries, and a research tree that never stops, spend the
tenant's money and the platform's shared browser and search service.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_web_acquisition.py
tests/unit/test_retrieval_discipline.py tests/unit/test_research_restoration.py`.

**Acceptance Scenarios**:

1. **Given** a page that answers with a challenge, 401, 403, 451, 404, 410, 429, 408, 504 or another error
   status, an error document under status 200, too little text, a time-out or a failed render, **When** it
   is read, **Then** the model gets the fixed code of that case and no word of the remote page.
2. **Given** a `sec.gov` address and no contact of the operator (`PROJECTDAVID_SEC_CONTACT`), **When** it is
   read, **Then** no request is sent and the model is told that the source needs that contact.
3. **Given** a research worker that has searched three times since its last read, **When** it searches
   again, **Then** the search is refused and it is told to read a page first; a second search that it is
   refused closes its retrieval.
4. **Given** a research tree past a budget (FR-020), **When** it asks for another tool, **Then** the tool is
   refused with the reason; once the tree's deadline, its call budget or a Run's retrieval is closed, that
   Run goes on to its report.
5. **Given** a research Run, **When** it scrolls past the first page of an address that it has not
   searched, **Then** the scroll is refused.
6. **Given** a page whose scripts build a document of 20 MB, **When** it is read, **Then** the document is
   cut before it is converted, it is converted off the event loop, and what is kept of it ends in a line
   that says that it was cut.

---

### User Story 7 - My agents can look into my own AWS account, and only look (Priority: P2)

*2026-12-30, at the maintainer's request.* AWS runs an MCP server. Its documentation tools answer anybody; its
other tools act in an AWS account, with the rights of whoever signed the request. A tenant who registered that
server opens their own account to it with a role that they make there. Their agents then read that account
through the server: what runs in it, how it is set up and what it logs.

**Why this priority**: an agent that writes or repairs what runs on AWS has to see what is there. AWS advises a
role with an [external ID](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_common-scenarios_third-party.html)
for a service outside the account, and against keys that last. What can go wrong is serious: another tenant's
agent that reads the account, or a model that changes something in it.

**Independent Test**: `cd tests/invariants && python -m pytest test_aws_account.py`.

**Acceptance Scenarios**:

1. **Given** a deployment whose operator named the AWS identity that Core runs with, **When** the owner of a
   registration of `https://aws-mcp.<region>.api.aws/mcp` asks for its `aws-role`, **Then** they get that
   identity, their external ID and the trust policy that their role needs. Where the operator named none, or
   AWS says that Core runs as somebody else, they are told that this deployment connects no AWS accounts; where
   AWS cannot be asked at that moment, they are told that instead (INV-TOL-18).
2. **Given** a role with that trust policy in the owner's account, **When** they put its ARN there, **Then**
   Core keeps it, encrypted, once AWS has let Core take it with the owner's external ID and has refused it for
   two others: a longer one, and one that is made like the owner's. Another tenant's role, a role that asks for no
   external ID or for a pattern that others fit too, one that does not exist and a name that is not a role's are
   refused, each with a code and a fixed text (INV-TOL-18).
3. **Given** a registration with a role, **When** its tools are looked up, attached or called, **Then** every
   request to the server is signed with a session of the role, which can only read, whatever the role allows
   (INV-TOL-19).
4. **Given** an open connection, **When** the owner takes the role back, replaces it or deletes the
   registration, **Then** the role is gone from the store, and within ten minutes the connection stops using it: it
   goes on with the role that took its place, or the model reads that the role was taken back (INV-TOL-18,
   INV-TOL-19).
5. **Given** a role that was deleted in AWS, or a sign-in service of AWS's that does not answer, **When** the
   tools are looked up or called, **Then** no request is sent to the server, and the owner or the model reads
   which of the two it was, without the account or the role. A connection whose session has not ended goes on with
   it while the sign-in service does not answer, until a minute before its end, and its calls do not wait for
   that service longer than a second. Of a registration without a role the owner and the model read that one has to
   be connected, and not that somebody has to sign in (INV-TOL-19).

---

### User Story 8 - My agents can use my Gmail, Drive and Calendar, within what I allowed (Priority: P2)

*2027-01-01, a story of the project board ("Validate and extend MCP support for Gmail, Google Drive and Google
Calendar").* Google runs an MCP server for each of the three, and many services run one. They act for a person: the
person signs in at the service in a browser and allows what may be done, and the server wants the token that the service
gives for it. The platform knew servers that ask nobody, servers with a token that the owner copies in, and AWS's. To a
server of this kind an agent could be attached, because it lists its tools to anybody, and every call then failed.

**Why this priority**: mail, files and dates are what a person wants an agent to work with first. What can go wrong is
serious: an agent, another tenant or another server in an account that is not theirs to open; and what goes wrong is
often silent: a token lasts an hour, and the next Run finds the door shut without a word why.

**Independent Test**: `cd tests/invariants && python -m pytest test_mcp_sign_in.py`.

**Acceptance Scenarios**:

1. **Given** a registration without a token of a server that wants a sign-in, **When** its owner asks for the sign-in
   and names the page to come back to, **Then** Core finds the service that the server names and answers an address for
   the browser, which asks for the rights that the owner chose and for no more (INV-TOL-21).
2. **Given** an owner who came back from that address, **When** their page hands in what the browser brought,
   **Then** Core changes it into tokens, keeps them encrypted for that registration, and says which rights were allowed.
   Handed in twice, after ten minutes, by somebody else, or from another service than the one that was asked, it is worth
   nothing, and nothing is spent (INV-TOL-21).
3. **Given** a service at which the operator made a client, **When** a server that the operator did not list names that
   service, **Then** no owner can sign in to it with that client, whatever they ask for (INV-TOL-21).
4. **Given** a service that registers clients by itself, or an owner who brings one, **When** they sign in, **Then** the
   operator has nothing to do (INV-TOL-21).
5. **Given** a signed-in owner, **When** their agents call the server's tools, also in several Runs and processes at
   once, **Then** each request carries a token that is good; the next one is made once, a minute before the last one ends
   or as soon as the server refuses it. A Run that was going on when they signed in goes on with it (INV-TOL-22).
6. **Given** a service that cannot be asked, or an operator's file that is gone, **When** a token is over, **Then** the
   call is answered with that, and the owner stays signed in (INV-TOL-22).
7. **Given** a server that wants a sign-in, one whose sign-in its service has ended, one that refuses a token, a right
   that the owner did not allow, or a server that acts only once a person has approved it, **When** the tools are looked up
   or called, **Then** the owner and the model read which of these it was, and what to do (INV-TOL-22).
8. **Given** a signed-in owner, **When** they sign out, sign in again, delete the registration or delete their account,
   **Then** the sign-in is gone here at once, also for a Run that is going on, and ends at the service too, unless another
   sign-in of theirs would end with it, or Core cannot tell; who signs out is told whether the service ended it. So it is
   with one that Core could not keep (INV-TOL-22, INV-TOL-23).

---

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
- A page's scripts can grow its document far beyond what was fetched. The conversion to text, the search
  in the cached text and the read of an MCP result run in the one process that serves every tenant, so each
  has a bound and none runs on the event loop (INV-TOL-10, INV-TOL-11; GAP-192 to GAP-194 closed).
- An owner who disables a registration that an Assistant uses: the Assistant's Runs go on without its tools
  (INV-TOL-12; GAP-195 closed).
- A deployment that chose Brave Search and whose key was revoked, whose plan is spent or whose counter cannot
  be reached: the metasearch service answers each search, and the log says why without the words (FR-021).
- A scroll or a page search outside research has no search-first rule; three scrolls of one address are
  the limit within one call of the engine (the counts are kept in memory).
- Only `file_search` is metered. The HTTP search route of a vector store is a different path and is not.
- A role that trusts the deployment without asking for the external ID could be used by every tenant who learns
  its name. Core finds that out by asking for the role as somebody else first, and does not keep it. A trust
  policy that its owner loosens later is not looked at again.
- AWS takes some seconds to know a new role everywhere, so the first `PUT` after it was made can be refused.
- "Only read" is AWS's own policy `ReadOnlyAccess`, which reads what is stored too, such as the objects in S3.
  An owner who wants less gives the role a narrower policy: a session never has more than both allow.
- Who may use an Assistant that is shared with them uses its MCP tools as its owner's (INV-AUT-17), so also the
  owner's AWS role.
- A server that lists its tools to anybody and wants a sign-in for a call, as Google's do, can be attached before its
  owner has signed in: each call is answered with what the owner has to do.
- Google answers a call without a token with the status 401 and, in its body, a result. The status counts, not the body.
- Google's servers ask the person, through the client, before a mail is sent, a file is shared or an event is deleted
  (MCP's elicitation). Core tells every server that it cannot ask, because a Run has nobody at hand: the server refuses
  the call, nothing is done, and the model reads that the person has to do it. Google has a second address for each
  server, `/mcp/v1self`, without the tools that always ask; the operator's guide and the examples name that one.
- One person with two accounts here who signs in to both with one Google account: Google ends both sign-ins when one of
  them signs out, and the other account learns it from the next call. Core looks for other sign-ins of one owner only,
  because one tenant's acts must not show what another has.
- What an owner allowed can be less than what was asked for: the answer names what it is, and a tool that needs more is
  answered with that.
- A registration of AWS's server without a role is asked as any other server without a token: its documentation
  tools answer, and the others refuse.
- Core does not refuse a role of the deployment's own account, since a person who runs the platform for
  themselves may have only the one. The shipped AWS policy for Core's own identity does
  ([019](../019-workload-identity/spec.md), FR-004).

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
  (enforced since GAP-04 was closed). A web search MUST go to the deployment's metasearch service,
  or to Brave Search's API where the deployment chose it (FR-021), which takes the words as a
  parameter; Core MUST build no search engine's address from a model's words (INV-TOL-15).
- **FR-007** (the log): No log line of Core MUST say what a Run searched the web for, which page it opened or
  what it looked for there, nor what a research worker noted and handed back, and of the address of an MCP
  server a line MUST hold the origin at most, a library's own lines included. Invariant: INV-TOL-06 (since
  2026-12-23, when GAP-118 was closed).
- **FR-008** (sessions with MCP servers): The session that a Run opened with an MCP server MUST end with the Run,
  however the Run ended, and MUST hold up neither the Run nor the erasure of its account. A Run that waits for
  its caller MUST keep it, for an hour without a call at most. A connection that breaks, or a session that its
  server no longer knows, MUST fail the calls that it has and not the Run: the model MUST be told what went wrong,
  and a call that comes from then on MUST open a new session. Whoever leaves a session MUST NOT wait longer than five
  seconds for the server's answer to the goodbye. Invariant: INV-TOL-07 (since 2026-12-23, when GAP-120 was
  closed; what a failing server costs since 2026-12-31, when GAP-270 and GAP-271 were closed).
- **FR-009** (billing is the operator's and off by default, from dev at e0e16e4): Core MUST meter a
  platform tool only when `PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED=true`. The billing service's URL MUST
  be HTTPS (HTTP only with `PLATFORM_TOOL_BILLING_ALLOW_DEV_HTTP=true`), its secret a file of 64 hex
  characters that differs from the other bridges' secrets; a request follows no redirect, takes no proxy
  from the environment, times out (5 seconds to connect, 15 for a read or a write) and is not repeated
  within the call. Core MUST hold no price and no balance. These settings, the `sec.gov` contact and the
  web search's wait are listed in every example environment file (INV-TOL-16).
- **FR-010** (admission first): With billing on, Core MUST record a pending attempt and obtain the
  service's admission before it retrieves anything, and any failure of either MUST stop the retrieval. A
  402 MUST be told apart from every other failure.
- **FR-011** (one outcome): Every attempt MUST reach exactly one of completed and billable, failed and
  not billable, or cancelled, however its call ends, and MUST be recorded before Core asks the service to
  settle or release; it is billable exactly when at least one store answered. A recorded outcome MUST NOT
  change. Invariant: INV-TOL-08 (since 2026-12-26, when GAP-190 and GAP-181 were closed): a cancel, a
  deadline or a closed stream ends the attempt `cancelled` and releases it, after the admission has been
  answered; a process that dies leaves it to the reconciliation (FR-012).
- **FR-012** (the hold ends): A settlement or release that the service did not acknowledge MUST be asked
  again until it does. An attempt MUST be closed in a worker's place only on proof that its work cannot
  continue, never on its age alone (constitution II). Invariant: INV-TOL-09 (since 2026-12-26, when
  GAP-191 was closed). The program `daemons/reconcile_tool_invocations.py` does it: it closes a pending
  attempt whose Run or Action has ended or is gone, as failed and not billable, and asks again for every
  unconfirmed outcome, at once the first time and then after 1, 2, 4 ... minutes, at most 6 hours. The
  API container runs it beside the API (`--serve`, a pass every 30 seconds).
- **FR-013** (erasure): A quarantined account MUST NOT get a new hold, checked in the transaction that
  records the attempt (constitution II). Invariant: INV-TOL-08 (since 2026-12-26, when GAP-196 was closed).
- **FR-014** (the evidence): `GET /v1/tool-invocations/{attempt_id}` MUST return the record to an
  administrator only (403 for any other key, 422 for a malformed id, 404 for an unknown one). The record
  MUST hold ids, counts, the price version and times, and no query and no content.
- **FR-015** (web outcomes): A web read that fails MUST answer with one of the platform's fixed codes
  (`WEB_ACCESS_CHALLENGE`, `WEB_ACCESS_DENIED`, `WEB_NOT_FOUND`, `WEB_RATE_LIMITED`, `WEB_TIMEOUT`,
  `WEB_HTTP_FAILURE`, `WEB_ERROR_DOCUMENT`, `WEB_EMPTY_CONTENT`, `WEB_FETCH_FAILURE`,
  `WEB_RENDER_TIMEOUT`, `WEB_RENDER_FAILURE`, `WEB_CLIENT_IDENTITY_REQUIRED`, `WEB_BUSY`) or, where the outbound
  policy refuses the address, with its refusal; no text of a remote error page. The operator's contact for
  `sec.gov` MUST be sent to `sec.gov` hosts and to no other (INV-TOL-13).
- **FR-016** (bounded reading): Converting, storing and searching a page MUST be bounded in size and in
  time, so that no Run holds up the process that serves every tenant, and the reader's browser sessions
  MUST NOT all be one tenant's. The document is cut at 4,000,000 characters, in the browser and again in
  Core, converted on threads that are not the event loop's, and at most 1,000,000 characters of it are
  kept; lists and quotes are followed 8 deep, and the page's title, description and declared addresses
  are cut. A page search takes at most 400 characters and 32 words and runs off the event loop too.
  One owner holds at most 4 browser sessions of a Core process (`WEB_BROWSER_SESSIONS_PER_OWNER`);
  further reads of theirs wait up to 60 seconds and then fail with `WEB_BUSY`. Invariant: INV-TOL-10.
- **FR-017** (bounded MCP results): What a tenant's MCP server sends, a tool's result and a list of
  tools, MUST be bounded before it is held in memory, stored or given to a model. Each response is bounded
  at 4 MiB while it is read (`MCP_MAX_RESPONSE_BYTES`) and is asked for uncompressed, a compressed one is
  not read, and the tools of all pages are bounded at 4 MiB together (`MCP_MAX_TOOL_LIST_BYTES`);
  discovery also stops after 100 pages and at a repeated cursor. A call past the bound answers the model
  with a fixed line and stores nothing of the response. Invariant: INV-TOL-11. A list of tools that cannot
  be used, such as one with duplicate or empty names, MUST be answered as the server's fault (502 with a
  fixed text) on look-up and on attach (INV-TOL-14).
- **FR-018** (a registration's life): An update MUST take only a name, a timeout and the enabled flag; a
  bearer token MUST be replaced only by its own route (409 for another authentication type or a shared
  credential); deletion MUST remove the attachments, their tool definitions and the credential that
  nothing else uses; attaching and detaching MUST need the Assistant's owner and the registration's; and an
  update of an Assistant's tools MUST keep the definitions that a registration manages (409 for a change
  to one).
- **FR-019** (a disabled registration): Disabling a registration MUST NOT leave a Run of an Assistant
  that uses it without an outcome. Its tools are left out of what a model is offered and no executor
  is bound for them, so the Run goes on without the server, and a call that names one of them is
  refused. Invariant: INV-TOL-12 (since 2026-12-26, when GAP-195 was closed).
- **FR-020** (research budgets, from dev at e0e16e4): In a research tree the platform MUST refuse a tool
  past any of: 300 seconds since the current attempt of the tree's first Run began (with a hard stop 210
  seconds later for the supervisor and 90 for a worker), 80 admitted tool calls in the tree, three failed
  reads in a row of one Run, five delegations, the same call with the same arguments a fourth time, and a
  read of an address that already failed; and a search by a worker after three searches without a read.
  Evidence MUST be counted only after the tool's message was stored and its Action completed, and the
  execution ledger MUST hold only digests and facts, never an address or a text.
- **FR-021** (a second search provider, 2026-12-29): A deployment MUST be able to answer the web
  searches of its Runs from Brave Search instead of its metasearch service, by setting
  `WEB_SEARCH_PROVIDER=brave` and a key; the results MUST come in the same shape for text, images and
  videos. The metasearch service stays the default, and MUST answer where the choice is unknown,
  the key is missing, the month's limit is spent or Brave gives no answer. The key MUST go to
  Brave's host alone, on no redirect and into no log. The deployment MUST bound the requests of a
  calendar month (`BRAVE_SEARCH_MONTHLY_LIMIT`, 1,000 by default): only a request that is sent is
  counted, and one that cannot be counted is not sent. The administrator's route
  `/v1/tools/web/serp` stays the metasearch service's. Invariant: INV-TOL-17.
- **FR-022** (an owner's AWS account, 2026-12-30): Where the operator named the AWS identity that Core runs with
  (`MCP_AWS_PRINCIPAL_ARN`, empty by default) and AWS confirmed it, the owner of a registration of AWS's MCP
  server (`https://aws-mcp.<region>.api.aws/mcp`) MUST be able to see, set and take back a role of their own AWS
  account for it: `GET`, `PUT` and `DELETE /v1/mcp/servers/{id}/aws-role`. Core MUST keep the role's name,
  encrypted, and no key of the account; it MUST keep only a role that AWS gives it for the owner's external ID
  and refuses it for one that only begins like it and for one that is made like it; it MUST take the role with no
  right but to read, for 15 minutes at a time, and sign every request of the connection with it (AWS Signature
  Version 4); and without the role it MUST send nothing and say why in one of its own texts. A role that was
  replaced or taken back MUST count from the next session on, also in a Run that is going on. Asking AWS MUST hold up
  nothing but the calls that wait for the role, and those for a second at most while their session still works. Every
  other registration MUST stay as it is. Invariants: INV-TOL-18, INV-TOL-19.
- **FR-023** (what the protocol asks of a call, 2026-12-30): Core MUST call a tool as the version of MCP asks that
  the server speaks. From 2026-07-28 on that means the headers `Mcp-Param-*`, which repeat the arguments that the
  tool's schema marks (`x-mcp-header`); so on such a connection Core MUST read the server's list until it has the
  tool, once and before its first call. That reading MUST end after 100 pages, at the size that a list may have
  (`MCP_MAX_TOOL_LIST_BYTES`, counted as it is read) and with the registration's time limit for all pages together. A
  tool that was not found MUST be called all the same, so that the server answers for it, and a server of an older
  version MUST NOT be asked for anything before the call. Invariant: INV-TOL-20.
- **FR-024** (signing in to a server, 2027-01-01): The owner of a registration without a token, AWS's server apart, MUST
  be able to sign in to it with a browser, to see whether they are signed in and with which rights, and to sign out:
  `GET`, `POST` and `DELETE /v1/mcp/servers/{id}/sign-in` and `POST /v1/mcp/sign-in/complete`. It MUST be done as MCP
  asks for it: the service is found through the server's own description (RFC 9728) and the service's (RFC 8414, OpenID
  Connect), the code is bound to a verifier (RFC 7636), the token to the server (RFC 8707) and the answer to the service
  (RFC 9207). Every address on that way is a stranger's word, and MUST be asked under the outbound policy, without a
  redirect, at most 10 seconds and 256 KiB for each answer and 20 seconds to find the service. The client MUST be the
  owner's own, the one that the operator made for this server (`MCP_SIGN_IN_CLIENTS_FILE`, none by default;
  `GET /v1/mcp/sign-in` lists the servers), or one that Core registers (RFC 7591), in this order. Core MUST keep the
  sign-in in the encrypted Credential of the registration, and MUST NOT keep an operator's secret there. A token MUST be
  renewed a minute before its end, by one call at a time in all processes together, and once more where the server
  refuses it; a sign-in MUST end at the service (RFC 7009) as it ends here, as far as the service offers it and no other
  of the owner's ends with it. Every reason for which there is no token, and that a server wants a person's approval
  before it acts, MUST reach the model in a fixed text, and the first the owner too. Core offers a server no way to ask
  the person. Invariants: INV-TOL-21, INV-TOL-22, INV-TOL-23.

### Key Entities *(include if feature involves data)*

- **McpServerRegistration** (aggregate root): owner, name, URL, normalised URL and identity key,
  transport, authentication and credential (a token, the owner's AWS role for AWS's own server, or their sign-in),
  timeout,
  enabled flag.
- **OutboundOrigin** (value object): scheme, lower-cased host, port.
- **McpConnection** (session): one authorised origin and one pinned address, of one Run, with which it ends.
- **ToolInvocationAttempt** (aggregate, from dev at e0e16e4): one metered call of a platform tool, bound
  to one Action, with its owner, its Run, the price version that admitted it, its store counts and its one
  outcome.
- **ResearchBudget** (value object, from dev at e0e16e4): what a research tree has spent, counted from the
  execution ledger's events of the tree's first Run.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 24 invariants of this context (23 aggregate, 1 process) are proved by at least one test
  (107 test functions); checked by `test_registry.py`.
- **SC-002**: All 243 required tooling mutants are killed; checked by
  `python mutation/run_kill_list.py --context tooling`, and with `--mysql` for M-TOL22-01.
- **SC-003**: After remediation, GAP-04 (critical) is closed and detected by its strict expected
  failure turning into an unexpected pass, and the web reader has its own required mutants.
  Met on 2026-12-11 (M-TOL-11 to M-TOL-22).
- **SC-004**: Every outbound path that a tenant or a model can influence goes through
  `outbound_network_policy` (constitution principle VI).
- **SC-005** (from dev at e0e16e4): With billing on, the billing matrix, the refusal for want of credit,
  the administrator-only read and the default-off behaviour pass in Core's unit tests, and no attempt
  stays pending longer than the reconciliation interval once its Run or Action has ended (the second part met
  since 2026-12-26: INV-TOL-08, INV-TOL-09).
- **SC-006**: No single page read, page search or MCP result can hold the event loop of the API for longer
  than a stated bound (met since 2026-12-26: INV-TOL-10, INV-TOL-11).
- **SC-007** (2026-12-30): An owner who has a role in their AWS account connects it with one request, and no
  request of theirs changes anything in the account (INV-TOL-19).
- **SC-008** (2027-01-01): An owner signs in once and their agents go on working with the server for as long as its
  service allows it, without another step; and no refusal of a server that wants a sign-in reaches the owner or the model
  as the name of an exception (INV-TOL-22).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. Remediation was planned for the
  legacy `projectdavid-core` repository (AGENTS.md forbade edits under `apps/` until the
  cutover); at the maintainer's request the critical fix (GAP-04) landed in `apps/core` here, on
  2026-12-11, because Core fixes and releases now happen in this repository.
- The operator allow-list is trusted configuration; tenants cannot change it.
- The billing service that meters platform tools is the operator's. It owns prices, balances and holds;
  Core only reports what happened (from dev at e0e16e4).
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
