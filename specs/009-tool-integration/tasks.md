# Tasks: Tool integration and outbound network

**Input**: Design documents from `/specs/009-tool-integration/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The baseline planned the fix for a
legacy repository, because AGENTS.md forbade edits under `apps/` until the cutover. The cutover
is done and the legacy repositories are archived: the maintainer had the critical fix (T007) made
in `apps/core` here on 2026-12-11, with its regression tests, required mutants and a closed entry
in `tests/invariants/invariants.yaml`. The later phases hold what the convergence passes found.
The same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under
the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-TOL-01 to INV-TOL-05 and PI-06 under context `tooling` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Encode GAP-04 as a strict expected failure (PI-06) with a stand-in browser that honours route interception in `tests/invariants/test_tooling.py`
- [X] T003 [P] [US2] Prove public addresses and unambiguous origins (INV-TOL-01, INV-TOL-02) in `tests/invariants/test_tooling.py`
- [X] T004 [P] [US3] Prove canonical registration identity, owner scope, permitted destinations and pinned connections (INV-TOL-02 to INV-TOL-05) in `tests/invariants/test_tooling.py`
- [X] T005 Required mutants M-TOL-01 to M-TOL-10 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 6 invariants proved by 7 test functions, 1 gap encoded, 10 of 10 mutants
killed.

## Phase 2: Convergence (remediation of registered gaps)

- [X] T007 [US1] GAP-04 (critical): route every web reader navigation and sub-request through `outbound_network_policy` with address pinning in `services/web_reader.py`, the way `mcp_outbound_transport.py` does; then add required mutants for the new guard (PI-06 has none today) [done in `apps/core`, 2026-12-11: `services/web_egress.py`, `resolve_public_destination`, M-TOL-11 to M-TOL-16] (001: T026)

**Checkpoint (2026-12-11)**: GAP-04 closed. PI-06 is enforced and proved by 3 test functions
(internal destinations refused, public pages read over pinned connections, a page's own
requests kept away from internal addresses); M-TOL-11 to M-TOL-16 reopen it and are killed.
16 of 16 tooling mutants killed. Checked once against a real Chromium over CDP as well (the
suite itself stays offline).

## Dependencies and execution order

- Phase 1 is complete; T007 is independent and comes first in the cross-context order because
  GAP-04 is critical.

## Phase 3: Convergence

- [X] T008 Update the Performance Goals in `plan.md` to the 16 required tooling mutants per plan: performance goals (partial)
- [X] T009 Narrow the Independent Test of US2 to its own tests (it also selects two US1 web-read tests since GAP-04 closed) per US2 independent test (partial)
- [X] T010 Record in `plan.md` what T007 changed beyond the named touch-points (Core unit tests `apps/core/tests/unit/test_web_egress.py` and `test_web_reader_egress.py`, the page cache key `web_session:v3:` in `cache/web_cache.py`, the `playwright>=1.48.0` floor in `api_unhashed_reqs.txt`) with the reason for each, per plan: project structure (unrequested)
- [X] T011 Review the unreferenced Firecrawl crawl clients (`platform_tools/handlers/web/web_search_handler.py`, `services/search_service.py`), which would send model-chosen URLs to a crawler without `outbound_network_policy`, and record them as a side finding in `specs/001-platform-baseline/gap-report.md` per SC-004 (unrequested; both were removed on 2026-12-30, 001: T230)

## Phase 4: Convergence

- [X] T012 Put the baseline sentences of the Summary in `plan.md` in the past tense (they say model-directed web reads bypass the policy, which they no longer do) per plan: summary (contradicts)

## Phase 5: Convergence

- [X] T013 [US1] GAP-04 follow-up: a page's WebRTC sends UDP from the browser around the dead proxy and the routes (found by a smoke test on the pinned browserless image, 2026-12-11), and no Chrome flag or CSP directive stops it, so give the browser context an init script that removes `RTCPeerConnection`, `webkitRTCPeerConnection` and `WebTransport` from every document and refuses `window.open`, and refuse every request of a page other than the reader's own (a popup opened by a link ran WebRTC on Playwright 1.48.0 before the init script reached it), with `test_a_page_cannot_send_udp_from_the_browser`, Core unit tests and required mutants M-TOL-17 to M-TOL-22, per edge cases: the web reader's browser has no network of its own (requested by the maintainer)

**Checkpoint (2026-12-11)**: PI-06 is proved by 10 test functions and guarded by 22 tooling
mutants, all killed (Core's own unit tests kill M-TOL-11 to M-TOL-22 as well). On the real
browserless image, 24 WebRTC, WebTransport and popup vectors aimed at loopback, private,
metadata and public addresses put no UDP or TCP on the wire through the production reader.

## Phase 6: A new caller of the outbound policy (spec 016, phase 2b)

- [X] T014 Record the egress proxy of coding sessions as a caller of the outbound policy: it resolves each listed host name with `resolve_public_destination`, forwards only when every address is public, pins the checked address for the session, and does not offer the operator's allow-list of private origins (016: T033, T058; INV-COD-15 in the context `coding`) [done 2026-12-19: spec.md, Assumptions; no rule of this context changes. Later the same day (016 E47): a name that does not resolve raises `DestinationUnresolved`, a kind of `OutboundPolicyError`, so the other callers are unchanged]

## Phase 7: The git proxy as a caller of the outbound policy (spec 016, phase 2c)

- [X] T015 Record the git proxy of coding sessions as a caller of the outbound policy: it reaches only the operator's git host over HTTPS, resolves it through the egress proxy's use of `resolve_public_destination`, forwards only when every address is public, pins the checked address for the session and follows no redirect; the rule is INV-COD-20 in the context `coding` (016: T066) [done 2026-12-19]

## Phase 8: The operator's private origins of coding sessions (spec 016, T058)

- [X] T016 Record the egress proxy's use of the operator's allow-list per exact origin: `resolve_operator_destination` resolves a coding session's private origin with the networks that the operator listed for it, and `operator_address` holds the checks that MCP's operator networks already made (MCP's `resolve_mcp_destination` calls it, unchanged in behaviour; its mutants M-TOL-01 to 22 and Core's unit tests of the outbound policy pass as before) (016: T058, research D79; INV-COD-15) [done 2026-12-19: spec.md; no invariant of this context changes]

## Phase 9: The operator's git host for coding sessions (spec 016, T072)

- [X] T017 Record the git proxy's use of the operator's allow-list per exact origin for a GitHub Enterprise Server on the operator's network: `resolve_operator_destination` resolves the server's name with the networks that the operator listed for it, and without them `resolve_public_destination` as before; no function of this context changes (016: T072, research D81; INV-COD-26) [done 2026-12-19: spec.md; no invariant of this context changes]

## Phase 10: The egress proxy adds an owner's credential (spec 016, T047)

- [X] T018 Record that the egress proxy of coding sessions adds the credential that the session's owner stored for a host only after the outbound policy has passed for that request: `resolve_public_destination` and `resolve_operator_destination` are called as before, with the same arguments, and a refused request, a redirect's next host and a name other than the tunnel's own never carry a credential; no function of this context changes (016: T047, research D90; INV-COD-30) [done 2026-12-20: spec.md; no invariant of this context changes]

## Phase 11: The agent egress plane as a caller of the outbound policy (spec 017)

- [X] T019 Record the agent egress plane as a caller of the outbound policy, and restate PI-06, INV-TOL-04 and INV-TOL-05: Core's MCP transport, web egress and favicon resolver keep their policy, their pinning, the Host and the TLS name, and open each connection as a tunnel of the plane, which checks the pinned address again for the tunnel's purpose with `public_address` and the operator's MCP origins (`operator_origins`, which Core and the plane each read once), and whose search socket resolves SearxNG's engine hosts with `public_destination`; the plane's own rules are INV-GWY-01, INV-GWY-02 and INV-GWY-05 in the context `gateway` (017: T008 to T011, research D2 and D16). Register and close GAP-60 (medium: the web reader's browser shared the platform's network with its stores and had a route to the internet) under PI-06 and INV-GWY-06 [done 2026-12-20: the required mutants M-TOL-23 (a web read's requests leave around the plane) and M-TOL-24 (a pinned MCP connection leaves around the plane); no route's status or text changes]

## Phase 12: what a Run looks up stays out of the log (2026-12-23)

- [X] T020 MEDIUM [US4] Keep what a Run searched the web for and which pages it opened out of Core's log, and the key that an owner put into the address of an MCP server (GAP-118; INV-TOL-06, a new invariant; 016: T145, research E87 and D124): Core's own lines name the Run, the tool and numbers, a failure is named by its class, and the lines that the HTTP library writes with a request's whole address are held back while a search or a page is fetched, by a filter that the request's own task switches on, so that the platform's other requests keep theirs; the same holds for a coding Run's call to an MCP server (INV-COD-10). For every Run and for the look-up of a server's tools, the lines of the MCP client, of its HTTP library and of Core's own caller hold the server's origin in the place of its address. The lines on a research worker, which held each of its notes and its whole report, say how long they are. Tests: `test_coding_outside.py::test_no_log_line_of_a_run_says_what_it_searched_for_or_which_page_it_opened` over a Run without the coding tool, whose calls go well or fail (a coding Run's lines are read in the tests of INV-COD-50), `::test_the_log_holds_nothing_that_a_research_worker_looked_up_or_handed_back` over the real handler of such a worker, and `::test_the_log_names_a_server_by_its_origin_and_not_a_key_in_its_address` over a server that refuses and one that sends the client elsewhere; M-TOL06-01 to M-TOL06-16 in `kill_list_outside.yaml` [done 2026-12-23: `utilities/content_free_log.py`, `orchestration/mixins/web_search_mixin.py`, `consumer_tool_handlers_mixin.py`, `delegation_mixin.py`, `orchestration/mcp_tool_executor.py`, `services/native_execution_service.py`, `web_reader.py`, `web_egress.py`] (001: T166)
- [X] T021 MEDIUM [US3] End the session that a Run opened with an MCP server when the Run ends (GAP-120; INV-TOL-07, a new invariant): the engine ends a Run's sessions in the last step of its work, in the part that runs to its end when the client has gone (INV-HRN-08, GAP-121), if the Run stands in the store as ended; a Run that waits for its caller keeps them, an hour without a call ends them, a goodbye that is not answered is cut off after 30 seconds, and a session that has ended is forgotten, so that a later call opens a new one. Tests in `test_coding_outside.py`, 5 functions of 14 cases over the platform's real MCP client and a server that counts its sessions: `test_a_session_with_a_server_ends_with_the_run_that_opened_it`, `test_a_server_that_does_not_answer_the_goodbye_holds_up_no_run`, `test_a_run_that_waits_for_its_caller_keeps_its_session_for_a_while`, `test_a_call_that_comes_as_the_time_is_up_is_still_served` and `test_a_run_ends_well_when_its_state_cannot_be_read_for_its_sessions`; M-TOL07-01 to M-TOL07-10 [done 2026-12-23: `orchestration/mcp_run_session_manager.py`, `orchestration/mixins/consumer_tool_handlers_mixin.py` (`_end_mcp_run_sessions`), `orchestration/engine/orchestrator_core.py`; three of Core's own unit tests build an engine by hand and got the new step] (001: T166)

**Checkpoint (2026-12-23)**: INV-TOL-06 and INV-TOL-07 are enforced, GAP-118 and GAP-120 closed. The tools, what
they answer and the outbound policy are unchanged. An account that a session of an earlier version still holds
can be erased once Core has been started again, which its update does. A deployment that kept older logs still
has the words of older searches, and the keys that stood in the addresses of MCP servers, in them: how long it
keeps its log is the operator's, and an owner whose key stood there gives the server a new one.

## Phase 13: Convergence (2026-12-26)

From dev at e0e16e4: the parts that landed without a specification (the tool invocation ledger and its billing
bridge, the retrieval work, the MCP registration's life) against FR-009 to FR-020. Paths are under
`apps/core/src/api/entities_api/` unless they say otherwise. "Probe" means run here against the code; "read" means
the whole path was read.

- [X] T022 HIGH [US5] Release the hold of a metered call that is cancelled during admission or whose stream is closed, per FR-011 (partial): `orchestration/mixins/file_search_mixin.py:229-322` catches only `Exception` around `create_pending` and `admit`, the retrieval's handler (:492) catches `asyncio.CancelledError` only, and a generator closed at the yield on :325 (a client that went away) passes every handler, so the row stays `pending`/`pending` and nothing asks for the release (probe: closed at that yield, cancelled during `admit` and a deadline during `admit`, each left the attempt pending with no release). Done when: every exit after `create_pending` ends the attempt (`cancelled` where nothing was retrieved) and asks for the release under a shield, `CancelledError` and `GeneratorExit` are raised again, and tests that close the generator and cancel during admission find the row `cancelled` and one release. [done 2026-12-26: GAP-190 (and GAP-181), INV-TOL-08; `services/tool_invocation_lifecycle.py`; M-TOL08-01, 02, 04, 05]
- [X] T023 HIGH [US5] Finish what a call did not, per FR-012 (missing): a settle or a release that fails is only logged or dropped (`file_search_mixin.py:447-453`; the releases at :299-305, :508-517 and :542-551), a worker that dies between admission and finalisation leaves its row `pending` for ever, and no column records that the service acknowledged (read; `services/tool_invocation_service.py` has no such field). Done when: the row records the acknowledgement (a migration), a reconciler in the manner of `daemons/reconcile_vector_storage_billing.py` asks again for every finished row without one and finishes a pending row only on proof that its call cannot continue (its Run terminal or its execution attempt over, never its age: constitution II), and tests cover a failed settle, a failed release and a dead worker. [done 2026-12-26: GAP-191, INV-TOL-09; migration 7c49b44fd8b6, `daemons/reconcile_tool_invocations.py`; M-TOL09-01 to 03. 2026-12-27: the API container's supervisord runs the program (M-TOL09-04)]
- [X] T024 HIGH [US6] Bound the conversion of a rendered page, per FR-016 (missing): `services/web_reader.py:455-458` takes `page.content()` and runs html2text on the event loop, then chunks and JSON-encodes the whole text; the egress limits bound what was fetched, not what the page's scripts build (probe: 2 MB of document took 2.5 s, 9 MB 8.9 s, 22 MB 23.9 s of the one Uvicorn worker's only event loop, during which no tenant is served). Done when: the document is cut at a stated size before it is converted, conversion and storing run off the event loop, and a test shows that a 20 MB page neither holds the loop beyond a bound nor is stored whole. [done 2026-12-26: GAP-192, INV-TOL-10; cut at 4,000,000 characters, converted off the loop, 1,000,000 kept, nesting 8; M-TOL10-01 to 06]
- [X] T025 HIGH [US3] Bound what an MCP server sends, per FR-017 (missing): `orchestration/mcp_tool_executor.py:108-138` joins every text block of a result, which is then stored whole (`Message.content` is LONGTEXT) and read back whole when the next model call's context is built, and `services/mcp_registration_service.py:850-869` keeps the tools of up to 100 pages of any size; the plane bounds an MCP tunnel only at 256 MiB in, and direct mode not at all, so one tenant's server can exhaust the memory of the process that serves every tenant (read). Done when: a response and a discovery are capped in bytes while they are read (a documented, settable limit), a result past it is a fixed error to the model and is not stored, and tests cover a large result and a large tool list. [done 2026-12-26: GAP-193, INV-TOL-11; `MCP_MAX_RESPONSE_BYTES`, `MCP_MAX_TOOL_LIST_BYTES`; M-TOL11-01 to 05]
- [X] T026 MEDIUM [US6] Bound a page search, per FR-016 (missing): `cache/web_cache.py:198-232` turns the model's words into a regular expression and scans the whole cached page on the event loop, with no limit on the query outside coding Runs (`services/coding_outside.py:57` caps theirs at 400) (probe: a 41-character query over 4 MB took 0.5 s, 401 characters 5.5 s, 4,001 characters over 0.4 MB 5.0 s). Done when: the query is limited in characters and words for every Run, the scan runs off the loop, and a test covers the limit. [done 2026-12-26: GAP-194, INV-TOL-10; 400 characters, 32 words, off the loop in segments; M-TOL10-07, 08]
- [X] T027 MEDIUM [US3] Do not let a disabled registration strand a Run, per FR-019 (contradicts): `services/mcp_registration_service.py:955-959` raises for an enabled attachment whose registration is disabled; `orchestration/engine/orchestrator_core.py:880` calls it from `_ensure_config_loaded`, which `process_conversation` awaits before any `try` (:987), so the stream ends with `STREAM_FAILED`, the Run stays `queued` (the purge of stuck Runs removes it after 24 hours only if it has no lineage) and an erasure of its account waits for it (read). Done when: the tools of a disabled registration are left out of the Run, or the Run ends `failed` with a fixed reason, and a test disables a registration and streams a Run of its Assistant. [done 2026-12-26: GAP-195, INV-TOL-12; M-TOL12-01, 02]
- [X] T028 MEDIUM [US6] Give each tenant a share of the browser, per FR-016 (missing): the shipped browser takes 10 sessions at once (`packages/platform/docker-compose.yml:100`, its packaged copy, `apps/core/docker-compose.dev.example.yml:58`), a read can hold one for 60 seconds (`services/web_reader.py:382`) and Core bounds no owner, so one tenant's Runs can keep every other tenant's reads waiting or failing (read). Done when: Core admits at most a settable number of concurrent reads per owner, below the browser's total, and a test shows a second tenant reading while the first holds its share. [done 2026-12-26: GAP-194, INV-TOL-10; `WEB_BROWSER_SESSIONS_PER_OWNER`, 4 by default, per Core process; M-TOL10-09]
- [X] T029 MEDIUM [US5] Refuse a billing hold for a quarantined account, per FR-013 and constitution II (contradicts): `file_search_mixin.py:181-199` writes the attempt and :234 asks for admission without `require_mutable_user`; the retrieval refuses (`lock_active_store`), so the hold is released again unless that release fails (read). Done when: `create_pending` locks the owner and refuses a quarantined account in its transaction, no admission is sent, and a test covers it. [done 2026-12-26: GAP-196, INV-TOL-08; M-TOL08-03]
- [X] T030 LOW [US5] Prove the administrator route of the ledger, per INV-IAM-08 (partial): `tests/invariants/test_iam.py:470-471` excuses the path parameter `attempt_id` as an inference attempt, so `GET /v1/tool-invocations/{attempt_id}` (`routers/tool_invocations_router.py:41`) is neither walked nor proved (it answers 403 to every non-administrator before it looks anything up: read). Done when: the excuse names routes and not only parameter names, and a proof shows that a non-administrator gets the same answer for a foreign and a missing attempt. [done 2026-12-27: the walk of INV-IAM-08 names the routes that it leaves out and walks this one with a real attempt; mutant M-IAM-90]
- [X] T031 LOW [US6] Remove the unused search-engine read, per the edge case of model-built addresses (unrequested): `services/web_reader.py:270-312` (`perform_serp_search` puts the raw words into a DuckDuckGo address) and `services/native_execution_service.py:1397-1401` have no caller (read). Done when: both are gone and the texts of 017 that name the SERP read (FR-001, research E4, the statement of INV-GWY-01) say so. [done 2026-12-27: INV-TOL-15]
- [X] T032 LOW [US5] Name the new settings where an operator looks, per FR-009 (partial): `PLATFORM_TOOL_BILLING_*`, `PROJECTDAVID_SEC_CONTACT` and `SEARXNG_TIMEOUT` are in no example environment file (`apps/core/.env.example`, `apps/core/env.example`, `packages/platform/projectdavid_platform/.env.example`) (read). Done when: each is listed with its default and meaning. [done 2026-12-27: INV-TOL-16]
- [X] T033 LOW [US6] Keep the operator's contact on `sec.gov`, per FR-015 (partial): `services/web_reader.py:325` puts `PROJECTDAVID_SEC_CONTACT` into the `User-Agent` for a `sec.gov` address and `services/web_egress.py:162-169` follows a redirect to another origin with every header but `Authorization`, so a `sec.gov` page that redirects elsewhere hands the operator's e-mail address to that host (read). Done when: the headers are chosen again for each hop by its host, and a test redirects a `sec.gov` address to another host and finds the default `User-Agent` there. [done 2026-12-27: GAP-199, INV-TOL-13]
- [X] T034 LOW [US3] Answer a server's malformed tool list as the server's fault, per FR-017 and FR-018 (partial): `services/mcp_registration_service.py:819` and `:886` adapt the list outside the handler that answers 502, so duplicate or empty tool names (`orchestration/mcp_tool_discovery.py:110`, `:157`) reach the owner as a 500 (read). Done when: a malformed list is a 502 with a fixed detail on look-up and on attach, with a test for duplicate names. [done 2026-12-27: GAP-230, INV-TOL-14]

## Phase 14: a second search provider (2026-12-29)

- [X] T035 MEDIUM [US6] Offer Brave Search beside the metasearch service, per FR-021: a provider
  setting with the metasearch service as the default, the same result shape for text, images and
  videos, the key kept on the server, and a monthly limit counted in Redis past which the metasearch
  service answers (INV-TOL-17; M-TOL17-01 to 09; `services/brave_search.py`, `BraveSearchClient`)
  [done 2026-12-29: not run against Brave itself, for which the deployment's key and plan are needed;
  what the plan allows to keep of results is to be checked before it is switched on]
- [X] T036 LOW Bring this spec's documents in line with what Phase 13 and T035 built: the edge cases, criteria and
  rows of the constitution table that still called closed work open, the provider's settings and its count in the
  data model, the new files in the plan [done 2026-12-30, against `dev` at 4607329a]

## Phase 15: an owner's own AWS account behind AWS's MCP server (2026-12-30, constitution v8.4.0)

At the maintainer's request (User Story 7, FR-022). What was decided is in [plan.md](plan.md).

- [X] T037 MEDIUM [US7] Keep an owner's AWS role for a registration of AWS's MCP server, and only one that AWS
  gives Core for that owner alone: the routes `GET`, `PUT` and `DELETE /v1/mcp/servers/{id}/aws-role`, the
  setting `MCP_AWS_PRINCIPAL_ARN` and AWS's word that Core runs with it, the trust policy that owners are
  given, the encrypted Credential of the kind `aws_role` (INV-TOL-18). 5 test functions of 11 cases in
  `test_aws_account.py`; 13 required mutants (M-TOL18-01 to -13) [done 2026-12-30:
  `services/aws_account_access.py`, `services/mcp_registration_service.py`, `services/credential_service.py`,
  `routers/mcp_router.py`, `app.py`]
- [X] T038 MEDIUM [US7] Sign every request of such a connection with a session of the role that can only read,
  read the role again for each session, send nothing without one, and tell the owner or the model why
  (INV-TOL-19). The look-up of tools names every reason that the platform has for refusing a response, as
  attaching did. 3 test functions of 4 cases; 11 required mutants (M-TOL19-01 to -11), one re-anchored
  (M-GWY04-17) [done 2026-12-30: `services/aws_account_access.py`,
  `orchestration/mcp_outbound_transport.py`, `orchestration/mcp_tool_executor.py`]
- [X] T039 LOW [US7] Give an operator what they need to switch it on: the setting in every example environment
  file (INV-TOL-16 restated; M-TOL16-02), the optional right in the Terraform of
  [019](../019-workload-identity/spec.md) (T021 there), and the way through it in `apps/core/MCP.md` and the
  platform's `docs/UPDATING.md` [done 2026-12-30]
- [ ] T040 MEDIUM [US7] Make one whole call with a real AWS account: a role made as `apps/core/MCP.md` says, the
  tools looked up, a documentation call, a script that reads, and a script that would change something and is
  refused. It needs a deployment with an AWS identity and an account to read; until now AWS's real server has
  only judged the form of the signature.

**Checkpoint (2026-12-30)**: INV-TOL-18 and INV-TOL-19 are enforced. Nothing changes for a deployment that names
no identity, for other servers and for registrations with a token.

## Phase 16: what the protocol asks of a call (2026-12-30, constitution v8.4.0)

- [X] T041 MEDIUM [US3] Look a tool up on the connection before its first call, per FR-023 (GAP-256, INV-TOL-20):
  a server that speaks MCP 2026-07-28 refused each call of a tool whose schema marks arguments, GitHub's own among
  them. `RemoteMcpClient._look_up` reads the list within the bounds of a discovery and the time of one request. 3
  test functions in `test_tooling.py`, one of them against the SDK's own server, and one in Core's unit tests over
  HTTP; 6 required mutants (M-TOL20-01 to -06). Tried with GitHub's server v2.4.2, built from its source: an agent
  read an issue and the log of a CI job [done 2026-12-30: `orchestration/mcp_remote_client.py`,
  `services/mcp_registration_service.py`]

**Checkpoint (2026-12-30, what the protocol asks of a call)**: INV-TOL-20 is enforced and GAP-256 closed. GitHub's
hosted server was not tried, which needs a token.

## Phase 17: what a failing server costs (2026-12-31)

An independent reading of Phases 15 and 16, by another model and with a fresh context, before their release.

- [X] T051 HIGH [US3] Let a server that fails end its own calls and not the Run, per FR-008 (GAP-270; INV-TOL-07
  restated): a connection that broke during a call cancelled the whole Run, and a server that had been started
  again stayed out of reach for the rest of it. `orchestration/mcp_run_session_manager.py` answers the calls of a
  session with what ended it, and takes no cancellation for the Run's that is not; a 404 to a session's request ends
  the session (`orchestration/mcp_outbound_transport.py`, `orchestration/mcp_tool_executor.py`). 2 test functions of 5
  cases over the MCP SDK's own client, one of them with whole Runs of both kinds; 5 required mutants (M-TOL07-11 to
  -15). Compared with the released Core, which cancels: a refused connection, a call without an answer in time and a
  connection cut off in the middle [done 2026-12-31]
- [X] T052 MEDIUM [US7] Repair what the reading found of an owner's AWS account, per FR-022 (INV-TOL-18 and INV-TOL-19
  restated; no gap, nothing of it was released): a role that trusts a pattern which every owner's id here fits was
  kept; a Run that was going on lost its tools when its owner replaced the role; owners read that this deployment
  connects no accounts while AWS could not be asked; a sign-in service that did not answer failed every call although
  the session had minutes left, and could hold up other work of the same process; and a role that was taken back during
  a Run was told by the name of an exception. 2 new test functions in `test_aws_account.py` and 5 extended; 8
  required mutants (M-TOL18-14 to -16, M-TOL19-12 to -16), 9 re-anchored [done 2026-12-31]
- [X] T053 LOW [US3] Count the look-up of a tool as it is read, per FR-023 (INV-TOL-20 restated): tools that the MCP SDK
  drops, because their marks are wrong, did not count, so a list without end was read to the hundredth page. 1 test
  extended; 1 required mutant (M-TOL20-07), 2 re-anchored [done 2026-12-31]

These repairs were read in the same way before their release, and the next two tasks are what that found.

- [X] T054 MEDIUM [US3] Wait no longer than five seconds for a server's answer to the goodbye, per FR-008 (GAP-271;
  INV-TOL-07 restated): whoever left a connection waited for that answer five minutes and more. That was a Run which its
  owner had cancelled and the look at a server's tools, in the released Core too, and since T051 also a call that found its
  session gone. `orchestration/mcp_outbound_transport.py` gives the request up and does not read what the server says to
  it; while a session goes, the Run's next call opens another one (`orchestration/mcp_run_session_manager.py`). 1 test
  function of 3 cases; 3 required mutants (M-TOL07-16 to -18) [done 2026-12-31]
- [X] T055 LOW [US7] Let no call wait for a slow AWS while its session still works, per FR-022 (INV-TOL-19 restated; no
  gap, nothing of it was released): from five minutes before the end of a session every request waited for the next one, up
  to half a minute, and its call failed with its own time limit. A request waits for a second now, AWS is asked once
  for all of them, and what it answers is used from then on (`services/aws_account_access.py`). 1 test function; 3 required
  mutants (M-TOL19-17 to -19), 2 re-anchored [done 2026-12-31]

**Checkpoint (2026-12-31)**: INV-TOL-07 and INV-TOL-18 to INV-TOL-20 are restated and enforced; GAP-270 and GAP-271 are
closed. T040, a whole call with a real AWS account, stays open.

## Phase 18: a server that acts for a person (2027-01-01, constitution v8.7.0)

A story of the project board: Gmail, Google Drive and Google Calendar over MCP, and any other server that lets a person in
with OAuth 2.1 (User Story 8, FR-024). What was decided is in [plan.md](plan.md).

- [X] T056 MEDIUM [US8] Let an owner sign in to a server of theirs (INV-TOL-21): Core finds the server's service as the MCP
  specification says, asks for the rights that the owner chose and for nobody else's, hands out the address for the
  browser, and exchanges what the browser brings back once, in time, and only for the owner who began. The client is the
  operator's, for the servers and the rights that the operator listed with it; the owner's own; or one that Core registers
  where the service offers that. The routes `GET`, `POST` and `DELETE /v1/mcp/servers/{id}/sign-in`, `GET /v1/mcp/sign-in`
  and `POST /v1/mcp/sign-in/complete`, and the SDK's methods for them. 12 test functions in `test_mcp_sign_in.py`, two in
  the SDK's unit tests; 43 required mutants (M-TOL21-01 to -43) [done 2027-01-01: `services/mcp_sign_in.py`,
  `services/mcp_registration_service.py`, `routers/mcp_router.py`, `app.py`, `packages/sdk`: `clients/mcp_client.py`]
- [X] T057 MEDIUM [US8] Renew the token by itself, in one call of all that need it, and say what the owner has to do where
  that is not possible (INV-TOL-22): a token is renewed a minute before its end, a lease in the Credential keeps every other
  worker from using the same renewal, a service that cannot be asked ends nothing, and no secret reaches a log or an
  answer. The tests found two faults before anything was released: a renewal whose owner had signed out or in again
  meanwhile was still used for the call that had asked for it, and a Run read the name of an exception where a server wanted
  a sign-in. 14 test functions in `test_mcp_sign_in.py`, two on MySQL in `test_mysql_meetings.py`; 36 required mutants
  (M-TOL22-01 to -36; the first is killed only on MySQL), four re-anchored (M-TOL18-11, M-TOL19-03, M-TOL19-09,
  M-INF-09) [done 2027-01-01: `services/mcp_sign_in.py`, `services/credential_service.py`,
  `orchestration/mcp_outbound_transport.py`, `orchestration/mcp_remote_client.py`, `orchestration/mcp_tool_executor.py`,
  `cli/rotate_credential_keys.py`]
- [X] T058 MEDIUM [US8] End a sign-in at its service too, when its owner signs out, signs in anew, removes the server or
  erases the account (INV-TOL-23), and leave it where another sign-in of the same owner lives of the same grant. 6 test
  functions in `test_mcp_sign_in.py`; 11 required mutants (M-TOL23-01 to -11) [done 2027-01-01:
  `services/mcp_sign_in.py`, `services/mcp_registration_service.py`, `services/account_erasure.py`]
- [X] T059 LOW [US8] Give an operator what they need to offer it: the setting in every example environment file
  (INV-TOL-16 restated; M-TOL16-03), the guide `apps/core/docs/mcp-sign-in-clients.md` with Google's steps, and the way
  through it in `apps/core/MCP.md` and the platform's `docs/UPDATING.md` [done 2027-01-01]
- [ ] T060 MEDIUM [US8] Sign in to one real Google account with a client of the operator's: each of the three servers, a
  call that reads, a call that writes with and without that right, a renewal after an hour, and a sign-out that Google
  shows. It needs a Google Cloud project, a consent screen and a person, which no test has

**Checkpoint (2027-01-01)**: INV-TOL-21 to INV-TOL-23 are enforced over Core's own routes, with stand-ins that answer what
Google's servers and sign-in service answered to requests without an account on that day. T060 stays open.

## Phase 19: what another model read in phase 18 (2027-01-01)

Before the change was proposed, a reader on another model held phase 18 against its code. What it found, each
reproduced first:

- [X] T061 [US8] An erased account's sign-ins end at their services, which only the start of an erasure by itself had
  done, and the route that erases had not; a sign-in that Core cannot keep ends at its service alone where no other
  sign-in of the owner lives of the same grant; the registration is asked for its sign-in at every request, so that one made
  while a Run goes on counts in it; and AWS's server without a role asks for the role and not for a sign-in (INV-TOL-19,
  INV-TOL-22 and INV-TOL-23 restated). 4 test functions in `test_mcp_sign_in.py`, one in `test_aws_account.py`; 10 required
  mutants (M-TOL19-20, -21, M-TOL22-37 to -40, M-TOL23-12 to -15), ten re-anchored (M-AUT17-04, M-TOL22-13, -15, -25, -29,
  -33, M-TOL23-01, -02, -07, -08) [done 2027-01-01: `services/mcp_sign_in.py`, `services/mcp_registration_service.py`,
  `services/aws_account_access.py`, `services/account_erasure.py`, `routers/mcp_router.py`]

## Phase 20: what Google asks the person first (2027-01-01)

Google's documents were read once more before the change was proposed. Since December its servers want a person's approval
before some of their tools act, and ask for it through the client, which Core does not offer.

- [X] T062 [US8] The model reads that a server acts only once a person has approved it, where it read the name of an
  exception of the MCP library and could try for ever (INV-TOL-22 restated), and the operator's guide and every example
  name Google's addresses for clients that cannot ask, which leave out the tools that always do. One test function in
  `test_mcp_sign_in.py`; 2 required mutants (M-TOL22-41 and -42) [done 2027-01-01: `orchestration/mcp_tool_executor.py`,
  `apps/core/docs/mcp-sign-in-clients.md`]
