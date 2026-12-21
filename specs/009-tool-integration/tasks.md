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
- **[Story]**: the user story in spec.md (US1 to US3)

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
