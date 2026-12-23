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
- **[Story]**: the user story in spec.md (US1 to US4)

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
- [X] T011 Review the unreferenced Firecrawl crawl clients (`platform_tools/handlers/web/web_search_handler.py`, `services/search_service.py`), which would send model-chosen URLs to a crawler without `outbound_network_policy`, and record them as a side finding in `specs/001-platform-baseline/gap-report.md` per SC-004 (unrequested)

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
