# Data model: Tool integration and outbound network

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`mcp_schemas.py`) and
Core's `outbound_network_policy.py`, `mcp_registration_service.py`,
`orchestration/mcp_outbound_transport.py` and `web_reader.py`. Invariant ids refer to
[contracts/invariants.md](contracts/invariants.md). Extended on 2026-12-26 from `dev` at e0e16e4 with
`tool_invocation_service.py`, `clients/platform_tool_billing_bridge.py`, `mixins/file_search_mixin.py`,
`mixins/web_search_mixin.py` and `native_execution_service.research_control`, on 2026-12-29 with
`brave_search.py`, on 2026-12-30 with `aws_account_access.py`, and on 2027-01-01 with `mcp_sign_in.py`.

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
| `url`, `normalized_url` | the canonical URL (both columns hold it; what was typed is not kept) | case, default port and fragment do not create a new endpoint (INV-TOL-02) |
| `identity_key` | SHA-256 of transport and normalised URL | unique with `owner_id` (`uq_mcp_registration_owner_identity`): registration is idempotent; another authentication type on the same endpoint conflicts |
| `transport`, `auth_type`, `credential_id`, `timeout_seconds`, `enabled` | how to connect | the secret lives in an encrypted Credential; `streamable_http` only; a timeout above 0 and at most 300 seconds (30 by default) |
| `name`, timestamps | description | |

Destination rule (`resolve_mcp_destination`, INV-TOL-04): HTTPS only for public endpoints; every
address in the DNS answer must be public, unless `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` names the
exact origin and the networks it may resolve to.

**AssistantMcpTool** rows (owned by the Assistant aggregate,
[004](../004-agent-configuration/data-model.md)) point back to the registration that manages
them. Each holds the remote name, a canonical id and the name the model sees (`server__tool`, at most 64
characters, hashed where two would collide). The registration's life (from dev at e0e16e4):

| Act | Rule |
|---|---|
| register (`POST /v1/mcp/servers`) | one per owner and identity key; the form of the URL only, no network; the same authentication type returns the existing row, another type conflicts |
| look up tools (`GET .../tools`, one page a call), attach (every page) | Core connects under the destination rule; 502 names a failure by its class; attaching reads at most 100 pages and refuses a repeated cursor |
| update (`PATCH`) | name, timeout, enabled only; a disabled one cannot be looked up or attached, and a Run of an Assistant that uses it goes on without its tools (INV-TOL-12) |
| replace the token (`PUT .../credential`) | bearer only, 409 otherwise and where the credential is shared |
| connect an AWS account (`GET`, `PUT`, `DELETE .../aws-role`) | AWS's own server without a token only, 409 otherwise; the next section |
| sign in (`GET`, `POST`, `DELETE .../sign-in`, `POST /v1/mcp/sign-in/complete`) | a registration without a token, AWS's server apart, 409 otherwise; the section after the next |
| delete | attachments, their tool definitions and the unreferenced credential go with it; a sign-in ends at its service too |

### The AWS role of a registration (FR-022, INV-TOL-18, INV-TOL-19)

A registration of `https://aws-mcp.<region>.api.aws/mcp` has the authentication type `none`, as before: the
server answers its documentation tools to anybody. With a role its `credential_id` names an encrypted Credential
of the kind `aws_role`, whose content is the role's ARN and nothing else. No table and no column is new, and
clients that know nothing of the role read the registration as before.

`GET` answers `role_arn` (null without one) and `available`; where the deployment connects AWS accounts, also what
an owner needs to make a role: `principal_arn` (the identity to trust), `external_id` (the owner's user id),
`trust_policy` (the whole document) and `policy_arn` (`ReadOnlyAccess`, which the role itself needs too, or a
narrower one). `PUT` takes `role_arn`. A refusal carries one of these codes and a fixed text:

| Code | Status | Meaning |
|---|---|---|
| `not_aws` | 409 | another server, or a registration with a token |
| `off` | 409 | the operator named no identity, or not the one that Core runs with |
| `not_a_role` | 422 | not the ARN of a role |
| `refused` | 422 | AWS did not give the role: it is gone, or does not trust this deployment with this external ID |
| `open` | 422 | AWS gave the role for another external ID too: one that only begins like the owner's, or one that is made like it |
| `gone` | 409 | the role was taken back in between, or its stored name cannot be read |
| `unavailable` | 503 | AWS's sign-in service did not answer, or answered something else |

A `RoleSession` is what a connection holds of it: the temporary credentials that AWS gave (`AssumeRole`, 900
seconds, the external ID, and `ReadOnlyAccess` as the session's own policy) and when they end. It lives in the
memory of that connection alone, is replaced five minutes before its end after the role was read from the store
again, and signs each request: the host, the content type, the time, the token and the body, for the service
`aws-mcp` in the region that the address names. A role that is replaced takes the place of the former in the same
Credential, so an open connection finds it there. Where AWS does not answer, the session is used until a minute before
its end. AWS is asked on four threads of their own, so a slow answer holds up connections with a role and nothing else.

## ToolInvocationAttempt (table `tool_invocation_attempts`, from dev at e0e16e4)

One metered call of a platform tool (only `file_search` today). Created by migration `a7c9e2f14b83`, whose
downgrade refuses while the table holds rows; `7c49b44fd8b6` adds what the reconciliation keeps. It is described as a SQLAlchemy `Table` in
`services/tool_invocation_service.py` and is not part of the ORM package.

| Field | Meaning |
|---|---|
| `attempt_id` (primary key) | 32 hex characters made by Core for the call |
| `owner_user_id`, `run_id`, `thread_id`, `assistant_id`, `action_id` (unique), `tool_call_id` | whose call it was |
| `tool_name` | `file_search` |
| `price_version` | the version that the billing service admitted it under, null before admission |
| `stores_requested`, `stores_succeeded`, `stores_failed`, `result_count` | what happened; never a query or a result |
| `terminal_status`, `billing_outcome` | `pending`/`pending`, then exactly one of `completed`/`billable`, `failed`/`non_billable_failure`, `cancelled`/`cancelled` (check constraint) |
| `started_at_us`, `finished_at_us` | microseconds |
| `asked_at_us`, `confirm_asks`, `confirmed_at_us` | Core's own bookkeeping, not part of the record that the route returns: when the service was last asked to settle or release, how often, and when it confirmed (or held nothing) |

```text
pending ──(≥1 store answered)──> completed/billable ──> settle
   │──(every store failed, admission failed, hard failure)──> failed/non_billable_failure ──> release
   │──(402 at admission)──> failed/non_billable_failure (nothing held)
   └──(cancelled during retrieval)──> cancelled/cancelled ──> release
```

Writes are short transactions of their own; `finalize` locks the row, is idempotent for the same outcome
and refuses another. The row is written only for an owner who is not being erased (INV-TOL-08). Every step
of a call (the row, the admission, the outcome with its settle or release) runs in a task of its own
(`services/tool_invocation_lifecycle.py`), so a cancel or a closed stream ends the attempt `cancelled` and
releases it after the admission has been answered. `daemons/reconcile_tool_invocations.py` closes a
pending row only when its Run or Action has ended or is gone, never by age, and asks again for every
finished row without `confirmed_at_us` (INV-TOL-09). Account erasure does not remove these rows: they are the evidence
of billed use and hold ids only; how long they are kept is the operator's.

**The bridge to the billing service** (`/internal/platform-tools/v1/`): `admit` (user, attempt, tool,
Run, Action) answers the price version and the amount it holds; `settle` answers the amount charged;
`reject` answers `released`. Core checks each answer's exact fields and never computes an amount.

### The sign-in of a registration (FR-024, INV-TOL-21 to INV-TOL-23)

A registration of a server that wants a sign-in has the authentication type `none`, as before: many such servers list
their tools to anybody. With a sign-in its `credential_id` names an encrypted Credential of the kind `mcp_sign_in`. No
table and no column is new.

| Field of the `SignIn` | Meaning |
|---|---|
| `server`, `resource` | the registration's address, and the name that the token is made for: the server's own |
| `issuer`, `token`, `revoke` | the service, where it makes tokens and where it ends them (none where it does not) |
| `client_id`, `method`, `platform`, `client_secret` | by which client Core asks and how it proves itself. Of the operator's client (`platform`) the secret is not kept but read from the operator's file at each use |
| `scope` | what the owner allowed |
| `access_token`, `refresh_token`, `ends` | the tokens, and when the first one ends, where the service said so |
| `renewing` | until when one call has this sign-in to renew |
| `ended` | its service ended it: the tokens are gone, and the owner is asked to sign in again |

It is read through the registration for every request, so the sign-in that stands there counts, whenever the connection was
opened. Where there is none the request goes without one, as anybody's; where it has ended nothing is sent.

It is written in one way only: under the lock of its row, and only where it still is what the writer read. So of several
processes that find a token over, one takes it to renew (`renewing`, 30 seconds ahead) and the others use what there is or
look again; what the owner did meanwhile stays, and the renewal that finds it gone or replaced is not used.

Between `POST .../sign-in` and `POST /v1/mcp/sign-in/complete` the start waits in Redis, encrypted, for 600 seconds, under
the digest of its `state`: whose it is, for which registration, the verifier, the page to come back to, and the sign-in
without its tokens. It is read and deleted in one step.

A refusal carries one of these codes and a fixed text; a model reads the same texts:

| Code | Status | Meaning |
|---|---|---|
| `not_offered` | 409 | the server names no service |
| `unusable` | 409 | what the service says of itself is missing, contradicts itself or lacks PKCE |
| `no_client` | 409 | the service knows no client of this deployment: the owner needs one of their own |
| `has_access` | 409 | the registration has a token, or is one of AWS's server |
| `needed`, `ended` | 409 | the owner has to sign in, or to sign in again |
| `scope` | 409 | the owner did not allow what was tried |
| `scopes`, `redirect` | 422 | the operator's client may not ask for that, or come back there |
| `state` | 400 | the start is not known, was used, is over or belongs to somebody else |
| `refused` | 400 | the service refused the code |
| `unavailable` | 503 | the service, or the server, could not be asked |

### McpConnection (session)

One authorised origin, one DNS resolution, one pinned address for the session's lifetime; the
original Host header and TLS SNI are kept; a request to any other origin is blocked
(INV-TOL-05).

Core and the server agree on a version of MCP when the connection opens. Where it is 2026-07-28 or later, the
connection remembers which tools it has listed, and reads the server's list until it has a tool before the first
call of it: that is how the call can repeat in its headers the arguments that the tool's schema marks (INV-TOL-20).

`McpRunSessionManager` keeps one for each owner, Run and server, as a task of the worker's event loop. The Run's
first call to the server opens it. It counts as active work of the owner's account, for which an erasure waits; in
a coding Run the task of the Run counts, with all that it holds ([016](../016-coding-agent/spec.md)). It ends with
the Run (INV-TOL-07):

| What happens | What becomes of the session |
|---|---|
| the Run has ended: completed, failed, cancelled, expired | the engine ends it in the last step of its work, also when the client has gone |
| the engine stops and the Run waits for its caller | it stays |
| it cannot be opened, or the connection breaks | it ends at once, and its calls are answered with what broke it; a later call opens a new one |
| the server answers 404 to the session (MCP: it no longer knows it) | the same |
| the Run is cancelled during a call | it ends at once, and its calls with it |
| the server answers a call with a failure | it stays |
| no call came for an hour (`IDLE_SECONDS`) | it ends by itself; a call that is queued at that moment is served first |
| the server does not answer the goodbye | that request is given up after five seconds (`mcp_outbound_transport.py::GOODBYE_SECONDS`), and whatever else keeps the session is cut off after 30 (`mcp_run_session_manager.py::GOODBYE_SECONDS`); a Run that ends by itself does not wait for either |

Once it has ended, nothing of it is kept.

What the server sends is bounded while the transport reads it (INV-TOL-11): each response at
`MCP_MAX_RESPONSE_BYTES` (4 MiB), asked for uncompressed, and the tools of a discovery at
`MCP_MAX_TOOL_LIST_BYTES` (4 MiB) across its pages. A server that answers with events has each event
bounded at 1 MiB by the HTTP library as well. A call past a bound is answered with a fixed line.

A disabled registration takes its tools from later Runs: the Assistant configuration that a Run reads
leaves them out, and no executor is bound for them (INV-TOL-12).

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

## Outcomes and limits of a web read (from dev at e0e16e4)

A `WebRead` is one read of one page. The document that the page holds is serialised by a script that
runs before the page's own and hands back at most 4,000,000 characters (`MAX_DOCUMENT_CHARS`); Core
cuts it there again, converts it on a thread of its own pool and keeps at most 1,000,000 characters of
Markdown (`MAX_PAGE_CHARS`), with lists and quotes followed 8 deep. A title is cut at 500 characters, a
description at 2,000, and an image or icon address of more than 2,048 is left out. A page past a bound
ends in a line that says that it was cut (INV-TOL-10).

A failed read is one of the fixed codes of FR-015, never the remote page. A title that says "not found",
"access denied" or "just a moment" under status 200 is an error document; fewer than 50 characters are
empty content. A `sec.gov` host is read only with the operator's contact in the `User-Agent`
(`PROJECTDAVID_SEC_CONTACT`). The text is cached in chunks of 4,000 characters per tenant
(`web_session:v4:`, [015](../015-execution-authority/data-model.md)); a page search returns at most 15
snippets; three scrolls of one address are allowed within one call of the engine. A search takes at
most 400 characters and 32 words and scans off the event loop, 100,000 characters at a time. The browser of the shipped compose files takes 10 sessions for the whole deployment; one owner
holds at most `WEB_BROWSER_SESSIONS_PER_OWNER` (4) of them in one Core process, further reads of
theirs wait up to 60 seconds and then answer `WEB_BUSY`.

## Web search (FR-021, INV-TOL-15, INV-TOL-17)

`web_search_client` gives a search to the provider that the deployment chose. Both give the same record of a
result: title, address, words of the page, engine, score, and for images and videos the picture's address.

| Setting | Meaning |
|---|---|
| `WEB_SEARCH_PROVIDER` | `searxng` (the metasearch service of the stack, the default) or `brave`; any other word is reported in the log and means `searxng` |
| `BRAVE_SEARCH_API_KEY` | goes in one header to `https://api.search.brave.com`, never to another host and never into the log; without it the metasearch service answers |
| `BRAVE_SEARCH_MONTHLY_LIMIT` | the most requests to Brave in a calendar month (UTC), 1,000 by default; 0 sends none |

The count of a month is one key in Redis (`web_search:brave:<year>-<month>`, kept 62 days), raised before a request
is sent and lowered again when the request is not allowed. A request that cannot be counted is not sent. A search
that Brave does not answer is asked of the metasearch service in the same call. Nothing of a search is stored by
Core beyond what the Run's thread holds.

## ResearchBudget (from dev at e0e16e4)

Counted from the execution ledger's events of the current attempt of a research tree's first Run, under a
lock of that Run: `research_tool_admitted` (the digest of the tool and its arguments),
`research_retrieval` (success or failed, by the digest of the address), `research_search_blocked`,
`research_excerpt` (the message that holds the text, and a digest of address and text) and
`research_synthesis`. The limits are those of FR-020. A quarantined account is refused; a terminal Run
or tree ends the call as cancelled. The evidence that a report may use is read back from the stored
messages, checked against the digest, at most 6,000 characters a source and 24,000 in all.

## The log of a search or a web read (INV-TOL-06)

What a Run searched for and read is in its thread. Core's log has none of it:

| Line | What it says |
|---|---|
| Core's own (`web_search_mixin.py`, `brave_search.py`, `web_reader.py`, `native_execution_service.py`) | the Run, the tool, counts, whether the page came from the cache, and a failure by its class |
| Core's own on a research worker (`delegation_mixin.py`) | the worker, the tool that it calls, that it noted something or handed its report back, and how long that was |
| `httpx`, which writes the whole address of every request | nothing while such a request runs (`content_free`), and what it always wrote for the platform's other requests |
| `httpx2` and the MCP client, which write the whole address of a server, and Core's own lines on a call to it (`mcp_tool_executor.py`) | the server's origin in the place of each address, in the message and in a stack trace (`name_origins`): an owner can have put a key behind it |
| the record of the connections that leave, the outbound gateway's or Core's own where it connects directly ([017](../017-outbound-gateway/spec.md)) | as before: a purpose and a host, never a path or a query |
| the routes with which an administrator tries these tools (`/v1/tools/web/*`), which belong to no Run | as before: the administrator who asked, and the address or the words |

A coding Run's call to an MCP server is kept out of the log in the same way, the lines of the MCP client with
it, which can quote an answer that it cannot read (INV-COD-10 of [016](../016-coding-agent/spec.md)).

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Agent configuration ([004](../004-agent-configuration/spec.md)) | Downstream: MCP registrations manage assistants' MCP tools |
| Run execution ([005](../005-run-execution/spec.md)) | Customer: runs call MCP tools and the web reader |
| Inference accounting and credentials ([007](../007-inference-accounting/spec.md)) | Shares the Credential aggregate for MCP authentication and an owner's AWS role |
| Workload identity ([019](../019-workload-identity/spec.md)) | Gives Core the identity that owners' roles trust, and the right to ask for them |
| AWS's sign-in service (STS) | Outside the platform: gives Core a session with an owner's role |
| Execution ledger ([006](../006-execution-ledger/spec.md)) | Holds the events that research budgets are counted from |
| The operator's billing service | Outside the platform: prices, balances and holds of metered tools |
