# Implementation Plan: Tool integration and outbound network

**Branch**: `009-tool-integration` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/009-tool-integration/spec.md`

## Summary

Specify the Tool integration bounded context as it exists on `dev` and make its rules
executable: 5 aggregate invariants on OutboundOrigin, McpServerRegistration and McpConnection
and the process invariant PI-06 (policy-gated web reads), proved by 7 test functions and guarded
by 10 required mutants. At baseline the MCP side was enforced and model-directed web reads
bypassed the policy (GAP-04, critical), which became the first remediation task for the legacy
`projectdavid-core` repository. The shared method is recorded in [001 research](../001-platform-baseline/research.md).

Convergence, 2026-12-11: at the maintainer's request GAP-04 was fixed in `apps/core` here. Core now fetches
every request of a web read itself (`web_egress.py`) under the policy, and the browser context
has no network of its own, no WebRTC and no second page: a smoke test on the browserless image
showed WebRTC's UDP bypassing the proxy and the routes, so an init script removes it and every
request of a window the page opens is refused. PI-06 is enforced,
proved by 10 test functions in all and guarded by 12 new required mutants (22 in the context).

Convergence, 2026-12-23: the web tools had written what a Run searched for and which pages it opened into
Core's log, and the MCP client's HTTP library the whole address of a server with each request to it (GAP-118,
medium). INV-TOL-06 is new: `utilities/content_free_log.py` holds back what the libraries write while a search
or a page is fetched and cuts the address of an MCP server down to its origin (`name_origins`, a filter on the
loggers of the two libraries and of Core's MCP client), and Core's own lines name the Run, the tool and numbers,
also where they had held the notes and the whole report of a research worker (`mixins/delegation_mixin.py`).

The same day, when the whole platform had run and its connections were counted: a Run's session with an MCP
server had outlived the Run, unless that failed or was cancelled during a call (GAP-120, medium). INV-TOL-07 is
new. The engine ends a Run's sessions in the last step of its work, once the Run stands in the store as ended,
in the part that also runs to its end when the client has gone (INV-HRN-08, GAP-121). A session ends by itself after an
hour without a call, is cut off where it has not ended after 30 seconds, and is forgotten once it has ended, so that a
later call opens a new one. Not taken: closing the session after each answer of the engine, because a Run that
waits for its caller would lose what the server keeps for it; and leaving such sessions out of the count that an
erasure waits for, because a server could then still be asked in the name of an erased account.

Reverse engineering, 2026-12-26 (from dev at e0e16e4): three changes had landed without this spec. The
platform tool invocation ledger and its billing bridge (33ce675) add a table, an admin route and calls to
the operator's billing service around `file_search`; the retrieval work of 3b7c271 adds fixed web read
codes, neutral tool descriptions and budgets for a research tree; and the MCP registration's life was never
written down. The spec, this plan and the data model now describe them, and
[tasks.md](tasks.md), Phase 13, holds what the convergence found unkept. All of it is closed since 2026-12-27
(GAP-181, GAP-190 to GAP-196, GAP-199, GAP-230; INV-TOL-08 to INV-TOL-16).

A second search provider, 2026-12-29 (T035): a deployment can have Brave Search answer its Runs' searches, behind
the interface that the metasearch client had, within a number of requests a month (INV-TOL-17). It was built
against Brave's documentation and has not been run against Brave itself.

An owner's AWS account, 2026-12-30 (User Story 7, FR-022; T037 to T040), at the maintainer's request: AWS's MCP
server reads an owner's account when the request is signed for it. What was decided, and what not:

| Question | Decision | Why not the other way |
|---|---|---|
| How an owner opens the account | A role that they make, with their user id as the external ID; Core takes it when it needs it | Keys of a user last until somebody deletes them, and Core would have to keep them. AWS's sign-in in the browser serves only the applications on a list of [AWS's own](https://docs.aws.amazon.com/signin/latest/userguide/aws-mcp-server.html). |
| What a model may do there | Read, enforced by the session's own policy whatever the role allows | The server's tools run any call of AWS's interface. Trusting each owner to make a narrow role leaves one mistake between a model and their account. |
| Where the role is kept | In a Credential of the registration, whose authentication type stays `none` | Another type in the shared schema would break every client that reads the list of servers, and a new table needs a migration. |
| Whom owners trust | The identity that the operator names, once AWS confirmed that Core runs with it | A mistyped one would have owners open their accounts to a stranger. |
| When the role is read | For every session, so again within ten minutes | Once per connection would leave a role that was taken back in use until the Run ends. |
| A role without a condition on the external ID, or with one that others fit | Refused, after asking for it as two others | Every tenant who learns its name could use it ([the confused deputy](https://docs.aws.amazon.com/IAM/latest/UserGuide/confused-deputy.html)). |

The form of the signature was tried against AWS's real server, with the example key of AWS's documentation: it
answered that the credentials are invalid, and for another service name that the scope is wrong. A whole call
with a real account has not been made yet.

What the protocol asks of a call, 2026-12-30 (FR-023; T041): a trial with GitHub's own MCP server, built from its
source, showed that it refused every call of a tool that names a repository (GAP-256). Since its version of
2026-07-28 MCP has a call repeat in headers the arguments that the tool's schema marks, so that a proxy in front of
a server can read them ([GitHub's notes](https://github.com/github/github-mcp-server/blob/main/docs/streamable-http.md)).
The MCP SDK does this by itself, with the marks of a listing on the same connection; Core lists when an owner
attaches tools and never in a Run. INV-TOL-20 is new: before the first call of a tool the client reads the server's
list until it has it. Not taken: keeping the marks with the attached tool, because they are the server's to change
and the SDK takes them from nowhere else; and listing on every connection, because an older server needs nothing of
it. For a server with one page it costs no request more: the SDK asks for the list after a call anyway, to check the
result against the tool's schema.

What a failing server costs, 2026-12-31 (FR-008; T051 to T053): the parts of the day before were read by another model
with a fresh context, and played against servers that fail. A connection that broke during a call had cancelled the whole
Run (GAP-270, high), in the released Core too. The MCP SDK ends the calls of such a connection by cancelling the task that
made them, and says what broke only once the connection is left; Core had taken every cancellation for its own. The
session's task now remembers what broke, and answers its calls with that when it has ended. A 404 to a request that names
its session means, by the protocol, that the server no longer knows it: the session ends too, and the next call opens a new
one. Not taken: repeating the call that failed, because nobody knows whether the server carried it out. Of an owner's AWS
account it changed how a role is replaced (in its place, so that an open connection finds the new one), what is asked
before a role is kept (two strange external IDs), and what happens while AWS's sign-in service is away (the last session
is used, and only connections with a role wait).

Signing in to a server that acts for a person, 2027-01-01 (User Story 8, FR-024; T056 to T060), a story of the project
board. Google's three servers were asked what they say without an account: each opens a connection and lists its tools to
anybody, and refuses a call; each names `https://accounts.google.com` as its service and describes the rights of each
tool; the service names itself in its answer, and registers no client. What was decided, and what not:

| Question | Decision | Why not the other way |
|---|---|---|
| Whose code makes the sign-in | Core's own, with the MCP SDK's parts for finding a service and reading its answers | The SDK's own client waits for the browser inside one connection of one process, and compares a service's name so strictly that it refuses Google's. |
| Where the sign-in is kept | In a Credential of the registration, whose authentication type stays `none` | As for the AWS role: no client that reads the list of servers breaks, and no migration is needed. |
| Who may use the operator's client | The servers that the operator listed with it | Whoever registers a server that names Google could have a token made that opens an owner's mail. |
| Who renews a token | One call in all processes, with a lease in the Credential | Some services end the sign-in when the same token is used to renew twice. A lock in Redis would be a second truth about the same row. |
| What a service's silence means | The sign-in stays, the call is told | An outage of a minute would sign every owner out. |
| Whether signing out ends the sign-in at the service | Yes, unless the same owner has another with the same client | Google ends all that an account allowed to a client with any one of them. |
| Which of Google's two addresses for each server | `/mcp/v1self` | At `/mcp/v1` an agent is offered tools that always ask the person first (to send a mail, to share a file), and Core has no way to ask: each call of them would be refused. Passing such a question on, and letting the Run wait for the answer, is a feature of its own. |
| Client ID metadata documents (an address as the client's id) | Not taken | None of the servers of this story offers them, and they need a public page of the deployment's. |

It was proved against stand-ins that say of themselves what Google's servers and service said on that day, and never
signed in to a real account: that needs a client of the operator's, and a person.

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: `outbound_network_policy.py` (`public_address`, `origin`,
`resolve_mcp_destination`), `mcp_registration_service.py`, `orchestration/mcp_outbound_transport.py`
(an HTTP transport that pins the resolved address), `orchestration/mcp_run_session_manager.py` (one task per
owner, Run and server that holds the session), `web_reader.py` (`UniversalWebReader`, a
headless browser over CDP), `web_egress.py` (`PinnedWebEgress`, the read's only network path,
with `resolve_public_destination`), `favicon_resolver.py`; router `mcp_router.py`; schemas
`mcp_schemas.py`.
From dev at e0e16e4 also `tool_invocation_service.py`, `clients/platform_tool_billing_bridge.py`,
`routers/tool_invocations_router.py`, `mixins/file_search_mixin.py`, `mixins/web_search_mixin.py`,
`cache/web_cache.py` and `native_execution_service.research_control`; since 2026-12-29 `brave_search.py`; since
2026-12-30 `aws_account_access.py`, with `boto3` and `botocore`, which the API image has for the file storage; since
2027-01-01 `mcp_sign_in.py`, with the MCP SDK's parts for finding a sign-in service and reading its answers

**Storage**: MySQL tables `mcp_server_registrations` (unique per owner and identity key) and
`credentials` for MCP authentication; the policy itself is stateless, configured by
`PROJECT_DAVID_MCP_PRIVATE_ORIGINS`. From dev at e0e16e4: the table `tool_invocation_attempts`, the
tenant's page cache in Redis and the research events of the execution ledger. Settings:
`PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED`, `_BRIDGE_URL`, `_BRIDGE_SECRET_FILE`, `_ALLOW_DEV_HTTP`,
`PROJECTDAVID_SEC_CONTACT`, `SEARXNG_URL`, `SEARXNG_TIMEOUT`, `BROWSER_WS_ENDPOINT`,
`WEB_FAVICONS_ENABLED`, `WEB_BROWSER_SESSIONS_PER_OWNER`, `MCP_MAX_RESPONSE_BYTES`,
`MCP_MAX_TOOL_LIST_BYTES`, `WEB_SEARCH_PROVIDER`, `BRAVE_SEARCH_API_KEY`, `BRAVE_SEARCH_MONTHLY_LIMIT`,
`MCP_AWS_PRINCIPAL_ARN` (and AWS's own `AWS_REGION` for the sign-in service), `MCP_SIGN_IN_CLIENTS_FILE`

**Testing**: pytest (`tests/invariants/test_tooling.py`) with stand-ins for DNS, the network and
the browser (context and page route interception, WebSocket routing, the context's own
network), strict xfail for GAP-04 until it was closed, the required kill list
(`python mutation/run_kill_list.py --context tooling`); `test_aws_account.py` with stand-ins for AWS's sign-in
service and its MCP server that check what AWS checks: who may take a role, and every signature

**Target Platform**: the Core API container and the run worker that executes tools

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds; its then 22 mutants in well under a
minute on 4 cores (2026-12-11)

**Constraints**: the baseline made no edit under `apps/` or `packages/`; convergence tasks
change `apps/core` only where the maintainer approves (T007, 2026-12-11); strictly offline: no test opens
a real socket or resolves a real name

**Scale/Scope**: 4 aggregates (one a value object, one a session, one the record of a metered call), 24
invariants (23 aggregate, 1 process), 16 gaps (all closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0 at the baseline; rechecked on 2026-12-26 against v8.0.0 for the parts added from dev at e0e16e4, and on
2026-12-30 against v8.4.0 and on 2027-01-01 against v8.7.0.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-TOL-03 enforced; an AWS role is kept only when it is its owner's alone (INV-TOL-18); a sign-in is begun, completed and ended by its owner alone (INV-TOL-21) |
| II Erasure fenced and durable | Passes | erasure deletes the account's registrations and credentials and refuses to remove another tenant's registration ([002](../002-identity-access/spec.md)); a session with an MCP server counts as active work of its account and ends with its Run, so it holds up no erasure (INV-TOL-07). A billing hold takes the erasure fence (INV-TOL-08, GAP-196 closed) and is closed only on proof that its call cannot go on (INV-TOL-09); the ledger of tool calls holds ids of billed use and is kept |
| III Aggregates own their invariants | Passes | identity and destination rules live in the registration service and the policy; a session with a server ends its own calls and never the Run (INV-TOL-07; GAP-270, high, closed 2026-12-31) |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | credentialed endpoints are rejected (INV-TOL-02); MCP secrets live in encrypted credentials ([007](../007-inference-accounting/spec.md)); the log names a server by its origin, whatever its owner put behind it (INV-TOL-06); the key of the search provider goes to its host alone (INV-TOL-17); an owner's AWS account is opened with a role that they can take back, to read, minutes at a time, and no key of it is kept (INV-TOL-18, INV-TOL-19); an owner's account behind a server is opened by signing in there, for the rights that they allowed and until they sign out, and its tokens stand in no answer and no line (INV-TOL-21 to INV-TOL-23) |
| VI Outbound access policy-gated | Passes | MCP traffic, favicons and, since GAP-04 (critical) was closed on 2026-12-11, every request of a web read pass the policy; a search goes to a host that the deployment named, never to an address built from a model's words (INV-TOL-15); AWS's sign-in service is the operator's destination, and AWS's MCP server passes the policy as every other |
| VII One published language | Passes | a call of an MCP server's tool carries what the server's version of the protocol asks (INV-TOL-20; GAP-256 closed) |
| VIII Invariants are executable | Passes | 24 of 24 invariants proved, 243 required mutants; the research budgets of FR-020 are proved mainly by Core unit tests |
| X Agent execution is explicit, bounded and durable | Passes | a research tree's retrieval is budgeted (FR-020); the reading of one page, one page search and one MCP result are bounded (INV-TOL-10, INV-TOL-11) |
| XI Authority | Passes | the gate is [015](../015-execution-authority/spec.md); the billing decision is the operator's service, never the model's |
| XII What a caller sizes has a bound | Passes | an owner's browser sessions, a page, a page search, an MCP answer and a list of tools (INV-TOL-10, INV-TOL-11); what searches may cost a deployment in a month (INV-TOL-17) |

The baseline may fail principle VI here because it describes existing behaviour; the failure is
a gap with a task in [tasks.md](tasks.md).

## Project Structure

### Documentation (this feature)

```text
specs/009-tool-integration/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # the policy, registrations, pinned connections, web reads
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── services/outbound_network_policy.py      # public_address, origin, resolve_public_destination, resolve_mcp_destination
├── services/mcp_registration_service.py     # _normalize_url, _identity_key, _owned_registration
├── services/web_reader.py                   # UniversalWebReader (GAP-04, closed)
├── services/web_egress.py                   # PinnedWebEgress: the web read's only network path
├── utilities/content_free_log.py            # INV-TOL-06: the libraries' lines held back or cut to an origin, a failure named by its class (T020)
├── services/favicon_resolver.py             # already policy-gated
├── orchestration/mcp_outbound_transport.py  # pinned MCP sessions
├── orchestration/mcp_remote_client.py       # the MCP SDK's client on such a session; INV-TOL-20: a tool's look-up before its first call (T041)
├── orchestration/mcp_run_session_manager.py # INV-TOL-07: a Run's sessions with MCP servers, which end with it (T021) and do not end it (T051)
├── orchestration/mixins/consumer_tool_handlers_mixin.py  # _end_mcp_run_sessions, called by engine/orchestrator_core.py (T021)
├── routers/mcp_router.py
├── services/brave_search.py                 # INV-TOL-17: the second search provider and its month's limit (T035)
├── services/aws_account_access.py           # INV-TOL-18, INV-TOL-19: an owner's AWS role, its check and its signature (T037, T038, T052)
├── services/mcp_sign_in.py                  # INV-TOL-21 to INV-TOL-23: finding a service, signing in, renewing, ending (T056 to T058)
├── services/tool_invocation_service.py      # from dev at e0e16e4: the ledger of metered tool calls
├── services/tool_invocation_lifecycle.py    # INV-TOL-08: each step of a metered call ends in one outcome
├── daemons/reconcile_tool_invocations.py    # INV-TOL-09: unconfirmed outcomes are asked again
├── clients/platform_tool_billing_bridge.py  # the operator's billing service
├── routers/tool_invocations_router.py       # GET /v1/tool-invocations/{attempt_id}, administrators
├── orchestration/mixins/file_search_mixin.py  # admission, outcome, settlement
├── orchestration/mixins/web_search_mixin.py   # scroll and search rules, evidence
└── services/native_execution_service.py       # research_control: the research tree's budgets
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py   # McpServerRegistration
packages/sdk/src/projectdavid/clients/mcp_client.py  # the client of the routes; the sign-in's since T056
tests/invariants/test_tooling.py             # the proofs (new)
tests/invariants/test_coding_outside.py      # T020, T021, T051 (INV-TOL-06, INV-TOL-07), over the platform's real web tools and MCP client
tests/invariants/test_aws_account.py         # T037, T038, T052 (INV-TOL-18, INV-TOL-19), over Core's routes and its real MCP client
tests/invariants/test_mcp_sign_in.py         # T056 to T058 (INV-TOL-21 to INV-TOL-23), over the same, with stand-ins of sign-in services
tests/invariants/test_mysql_meetings.py      # T057: two calls that renew, and a renewal that meets its owner, on a real MySQL
tests/invariants/mutation/kill_list.yaml     # M-TOL-01 to M-TOL-10 (new), M-TOL-11 to M-TOL-22 (convergence)
tests/invariants/mutation/kill_list_outside.yaml  # M-TOL06-01 to -16, M-TOL07-01 to -18 (T020, T021, T051, T054)
tests/invariants/mutation/kill_list_knowledge_tools.yaml  # M-TOL08 to M-TOL12 and M-TOL16 to M-TOL20
tests/invariants/mutation/kill_list_mcp_sign_in.yaml  # M-TOL21 to M-TOL23 (T056 to T058); M-TOL22-01 is in kill_list_mysql.yaml
apps/core/tests/unit/test_web_egress.py      # Core unit tests for PinnedWebEgress (T007)
apps/core/tests/unit/test_web_reader_egress.py   # Core unit tests for the reader's routing (T007)
apps/core/src/api/entities_api/cache/web_cache.py  # page cache key web_session:v3: (T007), v4: per tenant since 015
apps/core/api_unhashed_reqs.txt              # playwright>=1.48.0 (T007)
```

T007 also changed three things outside the touch-points above, each needed by the fix:

- Core's own unit tests for the egress and the reader's routing run in Core's CI with the rest
  of `apps/core/tests`, so the guard is checked where Core is built and released, not only by
  the invariant suite, which CI runs since 001 task T042 (the fast part on every change, the
  kill list nightly). They kill all twelve M-TOL mutants of the web reader (M-TOL-11 to
  M-TOL-22) as well.
- The page cache key moved from `web_session:v2:` to `web_session:v3:`. Pages read before the
  fix may hold internal content, and the reader serves cached pages without fetching; the new
  prefix means none of them is served again (they expire within `REDIS_WEB_TTL_SECONDS`).
- `api_unhashed_reqs.txt` now asks for `playwright>=1.48.0`, the first release with
  `route_web_socket`, which the reader uses to close WebSockets. The API image already installs
  the latest Playwright.

T013 added the init script to `web_reader.py` (`UDP_BROWSER_APIS`, `BROWSER_HARDENING_SCRIPT`)
and the refusal of other pages' requests (`_refuse_other_pages`), Core unit tests that run the
script under the Node binary that Playwright's driver ships (no browser needed), and a UDP and
popup model in the stand-in browser of `tests/invariants/test_tooling.py`.
It changed nothing else outside the touch-points above.

**Structure Decision**: the suite reads production code and never edits it; the context's tests
and mutants live in the shared suite under `tests/invariants/`. Fixes are made by convergence
tasks in the production code itself.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking). The rows marked "Partly" above are work
of [tasks.md](tasks.md), Phase 13, not accepted deviations.
