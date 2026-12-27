# Tasks: Outbound gateway

**Input**: Design documents from `/specs/017-outbound-gateway/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested (every proposed invariant needs its proofs and required mutants when it is
catalogued).

**Organization**: Phase 0 is the design. Phase 1 is its build. The maintainer approved the design on
2026-12-20 as proposed, and one pull request into `dev` carries both, after the pull request of spec
016's phases 2c and 3 (research D18, M2); it is green and not merged by its author. The later steps
are recorded, not planned. The maintainer's decisions M1 to M7 of [research.md](research.md) took
their proposed answers. What the build changed from the design is in research.md, section 11.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 0: Design

- [X] T001 Verify at `775cad8` the facts the design rests on, each with a command that reproduces it (research.md, section 2)
- [X] T002 Read the outside facts: AgentCore Gateway's targets, credentials, policies and limits, Strands Box on AgentCore Runtime, Claude Code's cloud paths, agentgateway, Docker's MCP gateway, SearxNG's secret, cache and proxy settings, Compose's shared namespaces and httpcore's network backend (research.md, section 3)
- [X] T003 Write spec.md (6 user stories, 14 requirements, 6 success criteria), plan.md (constitution check, the MINOR amendment of VI, one build pull request, the migration plan), data-model.md, quickstart.md and the contracts (agent-egress.md, network-placement.md, shared-core.md)
- [X] T004 Write the proposed rules (INV-GWY-01 to 06, INV-ARC-04, the restatements) and the proposed gaps PG-03 to PG-08, each with its planned proof and required mutants (contracts/proposed-invariants.md); record D1 to D18, M1 to M7 and R1 to R8 (research.md)

## Phase 1: the build (US1 to US5)

### The shared core (US5; first commit, no behaviour change)

- [X] T005 [US5] Run the kill list on the base and keep its result (the proof that the move changes nothing). The base's own full run killed all of its 1,209 mutants; the move relocated 16 of them, each killed again at its new path
- [X] T006 [US5] Create `apps/core/src/api/entities_api/outbound/` and move into it the wall and privilege drop, the destinations and upstream TLS context, the private networks, and the shown values and record helpers (contracts/shared-core.md, section 1); `egress` and `gitproxy` import them from there and from nowhere else. As built: `wall`, `destinations`, `private`, `hosts`, `record` and `tunnel`; each plane keeps its own listeners, counters and settings (research, section 11)
- [X] T007 [US5] Move the catalogue's code locations of INV-COD-14, 15, 19 and 20 and the kill list's file paths with the code; `run_kill_list.py --check`; run the kill list again and compare with T005

### The agent egress plane (US1, US4)

- [X] T008 [US1] Write `agentegress/`: settings (data-model.md), start (contracts/agent-egress.md, section 2), Core's socket with the head, the checks per purpose and the answers (section 3), forwarding with bounds (section 5) and the record (section 6), over the shared core's listeners, wall, bounds and record
- [X] T009 [US2] Write the search socket (section 4) and `agentegress/relay.py` (contracts/network-placement.md, section 4). The search socket is part of `agentegress/plane.py`
- [X] T010 [US1] Write Core's network backend and mode (`services/agent_egress_client.py`): the head from the transport's purpose, origin, owner pseudonym and Run; fail closed; `AGENT_EGRESS_UNSAFE_DIRECT` with its log lines; refusals mapped to today's classes and texts (research D16)
- [X] T011 [US1] Use the backend in `orchestration/mcp_outbound_transport.py` (`httpx2`), `services/web_egress.py` and `services/favicon_resolver.py` (`httpx`), passing the owner and Run from their callers; MCP discovery outside a Run sends `-`
- [X] T012 [US1] Write the closed list of outbound clients (research E12) where the scan of INV-GWY-01 reads it, each entry with its destination class

### Placement and deployment (US2, US3)

- [X] T013 [P] [US2] Change `packages/platform/docker-compose.yml`, its packaged copy, `apps/core/docker-compose.dev.example.yml` and the generator: the networks, volumes, the plane, the relay, the browser's and SearxNG's networks, the API's networks and mount (contracts/network-placement.md)
- [X] T014 [P] [US2] Change the shipped SearxNG settings and their copies: the outgoing proxy, no Redis, no secret key; pass `SEARXNG_SECRET` in compose, the example environment file and the generator; derive the default search host list from the engines that the shipped settings enable, read from the pinned image. As built, the environment keeps `SEARXNG_SECRET_KEY` and compose passes it as `SEARXNG_SECRET`, required (research, section 11)
- [X] T015 [US3] Teach `tools/deploy/core-production.py` every service that runs a Core image: pin, recreate and health-check the plane with the API; refuse a missing or ambiguous pin; keep every other refusal; offline tests for the tool

### Proofs (US1 to US5)

- [X] T016 [US1] Catalogue the context `gateway` (`invariants.yaml`: contexts, aggregates, spec) and INV-GWY-01 to 06 and INV-ARC-04 with their proofs in `tests/invariants/test_outbound_gateway.py` (contracts/proposed-invariants.md) and their required mutants in the kill list: 32 proofs, 79 required mutants (`kill_list_gateway.yaml`)
- [X] T017 [US1] Add the real-kernel test of the plane's rules (a network namespace, as `apps/core/tests/sandbox_isolation/test_egress_rules.py`)
- [X] T018 [US2] Extend the real-image CI job: the stack with the plane; a web read, an MCP discovery against a local test server listed as an operator origin, and a SearxNG query, each through the plane and on its record; the browser cannot connect anywhere itself. As built: `apps/core/tests/sandbox_isolation/agent_egress_network.py` in the image job, which also renders the page in the browser's own image through Core's web reader; it found the wall's own-address bug (research, section 11)
- [X] T019 Restate PI-06, INV-TOL-04, INV-TOL-05 and INV-AUT-18; register PG-03 to PG-08 as gaps, closed; regenerate the contracts of the contexts that change. Registered as GAP-59 (PG-03: Core's own policy was the only wall), GAP-60 (PG-04: the browser on the shared network), GAP-61 (PG-05: SearxNG's direct way out and shared Redis), GAP-62 (PG-06: no bound or record per owner), GAP-63 (PG-07: the shared core inside one plane) and GAP-64 (PG-08: SearxNG's fixed key), all closed
- [X] T020 Run the fast subset, the kill list, Core's unit tests, the SDK's tests, the registry test on a clean export, pre-commit and the secret scan; record the counts and times
- [X] T026 Core says at start whether its clients can be routed through the plane (the independent review's point 4, 2026-12-21; 016: phase 6, T089 to T095): the routing reads two private attributes of `httpx` and `httpcore`, so `check_routing` builds one client of each kind when Core starts and, when a pool cannot take the plane's backend, `route` logs a fixed error at start and at most once a minute while a client is refused for it, instead of refusing every connection unseen; Core still never connects around the plane [done 2026-12-21: `agent_egress_client.py`, registered at start in `app.py`; 2 new test functions in `test_outbound_gateway.py`; 7 required mutants M-GWY01-13 to M-GWY01-19 in `kill_list_review.yaml`, all killed, and the find of M-GWY01-10 follows the code] (001: T138)

### Documents

- [X] T021 Apply the amendment of principle VI (plan.md) with its Sync Impact Report, as a MINOR version
- [X] T022 [P] Mark this spec as built; write the measurements (research, section 10) and the migration plan's final commands into quickstart.md. The measurements found a 40 ms wait on each MCP request (Nagle's algorithm on the plane's connections), fixed with a unit test
- [X] T023 [P] Update the specs that name the changed rules: 001 (gap report, phases), 009 (the plane as a caller of the policy), 011 (the self-host stack's services and settings), 013 (the sandbox's network unchanged, the proxies' shared code), 015 (INV-AUT-18), 016 (the coding proxies' code locations)

## Later (recorded, not planned; US6)

- [X] T024 [US6] Design a closed API: an API with no route to the internet, the operator's destinations (model providers, billing, the git host's API) through an operator plane, and the network of the API, the router and the web server laid out again [designed 2026-12-27 in [closed-api-design.md](closed-api-design.md), not built: building it waits for the maintainer's decisions listed there, and for a need]
- [ ] T025 [US6] Design an MCP-aware plane for an untrusted client (a coding session, an external agent) that injects the owner's credential, once such a client needs MCP tools [waits for a client that needs MCP tools, then for the maintainer's design decision]

## Dependencies

- Phase 1 needs the pull request of spec 016's phases 2c and 3 merged (or joins it): T006 changes the git proxy's imports (research D18).
- T005 before T006; T007 after T006. T008 and T009 after T006. T010 and T011 after T008's head format. T013 and T014 can run beside T008 to T012. T015 after T013. T016 to T018 after T008 to T015. T019 to T023 last.

## Follow-ups for the maintainer (research.md, section 7)

- M1 fail closed by default with the unsafe setting (proposed) or direct by default for one release
- M2 one build pull request with the move first (proposed) or two
- M3 SearxNG without a cache (proposed) or with a Valkey of its own
- M4 the bounds' defaults, after measurement
- M5 the search host list (proposed) or any public host at port 443
- M6 the later steps stay design only (proposed)
- M7 web reads to any port, as today (proposed), or a refused list

## Phase 2: Convergence (2026-12-26)

- [X] T027 MEDIUM [US4] Tell the model and the caller that a bound was reached, per FR-012 and US4 acceptance 1 (contradicts): `apps/core/src/api/entities_api/services/web_reader.py:331-333` answers every `OutboundPolicyError`, the plane's "limits were reached" included, with "The web reader only fetches public internet addresses; this URL is not permitted", and `orchestration/mcp_tool_executor.py:165-200` answers an MCP call with the class name only (probe: a plane double that refuses with `429 bound` made a web read answer with the public-address refusal; the MCP path read). Done when: a web read that fails on a bound and an MCP call that fails on a bound each give the model one fixed text for a bound, which says nothing of the address or the owner, and a test drives each path through a plane that refuses with `bound`. [done 2026-12-26: GAP-197, INV-GWY-04; `OutboundBoundReached`; M-GWY04-15 to 17]
- [X] T028 LOW [US4] Count refusals over a bound under their own owner, per FR-015 and INV-GWY-04 (partial): `apps/core/src/api/entities_api/agentegress/plane.py:605-616` keeps one counter per socket and `:623-651` writes it on the next line with that refusal's owner, Run and host, and the last refusals of a burst are never written (probe: owner B's one line carried `count` 100, 99 of them owner A's; 50 refusals at the end of a burst were written nowhere). Done when: counters are kept per owner (and Run where the line names one), a pending count is written when the second ends and at stop, the contract's field list names `count`, and a test shows two owners' bursts counted apart. [done 2026-12-27: GAP-231, INV-GWY-04]
