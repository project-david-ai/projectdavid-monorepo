# Implementation Plan: Outbound gateway

**Branch**: `017-outbound-gateway` | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/017-outbound-gateway/spec.md`

## Summary

Give the platform one outbound gateway module with separate data planes. A new agent egress plane
carries every connection of Core whose destination a tenant or a model chooses (MCP calls, web
reads and their requests, favicons): Core keeps its policy and its pinning and opens
each connection as a tunnel through the plane's Unix socket; the plane checks the pinned address
again for the tunnel's purpose, refuses private destinations with its own routing rules, holds no
credential, bounds tunnels per owner, per Run and in all, and records each one without its content.
The web reader's browser and SearxNG move to internal networks that only Core's API shares with
them; the browser gets no other network, and SearxNG reaches its engines only through a relay in
its namespace and the plane's search socket. The coding egress proxy, the git proxy and the new
plane share one core package and import nothing from one another. The facts, decisions and
maintainer items are in [research.md](research.md). The maintainer approved the design on
2026-12-20 as proposed; one pull request carries the design and its build, and what the build
changed from the design is in [research.md](research.md), section 11.

## Technical Context

**Language/Version**: Python 3.11 (Core's API image, which every plane runs with its own entry point)

**Primary Dependencies**: none new. The plane parses its sockets' heads with `h11`, as the coding
proxies do; Core's backend implements httpcore's network backend interface, which `httpx` 0.27.2 and
`httpx2` 2.13.1 already pull in (research E17, O9); the relay uses the standard library

**Storage**: none. No table, column, migration, Redis key or file is added; the record is a log line

**Testing**: the invariant suite (offline proofs over a plane double and a fake upstream, the compose
check over `every_compose_document`, the import check, the closed-list scan, the required mutants of
the kill list); a real-kernel test of the plane's rules in a network namespace, as
`apps/core/tests/sandbox_isolation/test_egress_rules.py` does; the real-image CI job, which starts the
stack and runs a web read, an MCP discovery against a local server and a SearxNG query through the
plane; Core's unit tests; the SDK's tests (unchanged)

**Target Platform**: Docker Compose stacks on Docker Engine 28.0 or later (as the sandbox's network
already needs); the hosted platform and self-hosted deployments alike

**Project Type**: platform service (Core) and deployment configuration

**Performance Goals**: the tunnel adds little enough to a web read and an MCP call that the measured
medians stay within the noise of the destinations (research, section 10; SC-005). Measured on the
build machine: about 1 ms a call, 21 MB of memory at rest

**Constraints**: fail closed (research D6); no change of any route's status or text except the new
bound text (D16); no credential in the plane (D3); the shipped files and the generator change
together (constitution, development workflow)

**Scale/Scope**: bounds per owner, per Run and in all (research D11); one plane per stack

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v5.0.0 on 2026-12-20, when it was written, and again against v6.0.0 when it joined the coding
agent's pull request. The design passes as the constitution stands; the build adds a requirement to
principle VI (a MINOR amendment, below) so that the plane and the placement are principles, not
only configuration. Rechecked as built against v6.1.0, which the same pull request makes: passes.
Rechecked on 2026-12-26 against v8.0.0 (from dev at e0e16e4): passes; two findings concern what a
model and an operator read, not where a connection goes ([tasks.md](tasks.md), Phase 2). Rechecked on
2026-12-30 against v8.3.0: passes.*

- **I. Tenant isolation**: passes. The plane keeps no state of a tenant; bounds count per owner and
  per Run, and the record names the owner only by pseudonym.
- **II. Erasure**: passes. Nothing is stored; an owner's pseudonym in the logs is what the coding
  egress proxy already writes.
- **III. Aggregates own their invariants**: passes. The plane, the tunnel and the placement are
  aggregates of the new context `gateway`, each with its rules (data-model.md).
- **IV. Evidence**: passes. One record line per tunnel, append-only in the log, with no content.
- **V. Secrets never leave and errors say nothing**: passes, and the build closes `PG-08` (the fixed
  SearxNG key). The plane holds no credential, and its refusals reach callers as today's fixed texts.
  The owners' network credentials that the coding egress proxy adds (v6.0.0, spec 016 T047) stay
  with that proxy; no plane of this spec receives one.
- **VI. Outbound access is policy-gated**: passes as it stands (Core's policy is unchanged); the
  amendment below adds the plane and the placement as requirements.
- **VII. One published language**: passes. No route, frame or SDK type changes.
- **VIII. Invariants are executable**: passes. Each rule that contracts/proposed-invariants.md
  proposed is catalogued with its proofs (35 test functions) and required mutants (82), and the kill list
  kills every one.
- **IX. Untrusted code runs in a sandbox**: passes, unchanged. The sandbox, its network and its
  proxies' sockets stay as they are; only the proxies' shared code moves.
- **X. Agent execution**: passes. A Run's tools behave as before; a refused or cut tunnel fails the
  call as an unreachable destination does.
- **XI. Authority is decided by the platform**: passes. The planes enforce the network only; which
  tool a Run may call stays Core's decision, and no second authorisation system is added.
- **Development workflow**: the build changes every compose file and generator that the repository
  ships, adds a check that finds them by itself, and gives a migration plan (below).

### The amendment (MINOR: constitution 6.1.0)

Principle VI gained, after its first paragraph, the text below. It was proposed in nearly these
words; the build adjusted them to what it made: the plane is the default rather than a mode that
a configuration turns on, and an access fails when the plane is missing.

> Those accesses leave the platform only through its agent egress plane, by a Unix socket that only
> Core's API reaches. The plane forwards a connection only to the address that Core pinned, after
> checking it again under this policy for the connection's purpose and origin; it adds nothing to
> the connection and reads nothing inside it, holds no credential, refuses private, shared,
> link-local, multicast and reserved destinations with routing rules of its own (the operator's
> allow-list for an exact origin is the only exception), and works within bounds per owner, per Run
> and in all. Without the plane, such an access fails as an unreachable destination does. A
> deployment may connect directly only when the operator states, in a setting whose name and value
> say so and which no shipped configuration contains, that these accesses leave without the plane;
> Core then says so in its log when it starts and for each connection. The services that render or
> parse what such an access brings back (the web reader's browser, the metasearch service) share a
> network only with Core's API and reach no other service of the platform; the browser has no
> network beyond it, and the metasearch service reaches the internet only through the plane, to the
> search hosts that the operator listed. The platform's outbound planes share one core of rules and
> import nothing of one another.

Its invariants line gained `INV-GWY-01` to `06` and `INV-ARC-04`. The Sync Impact Report names it
MINOR: a requirement is added and none is weakened (research D14).

## Phases and pull requests

One pull request into `dev` carries the design and the build, after the pull request of spec 016's
phases 2c and 3 (research D18, M2). Its commits, in order, as built:

1. `docs(specs)`: the design, as approved.
2. `refactor(core)`: move the shared parts of `egress/` into `outbound/`; `egress` and `gitproxy`
   import them from there; the catalogue's code locations and the kill list's paths follow; no
   behaviour changes (every relocated mutant is still killed).
3. `feat(core)`: the agent egress plane (`agentegress/`), its relay, Core's network backend for the
   MCP transport, the web egress and the favicon resolver, the closed list, fail-closed mode and the
   unsafe setting.
4. `feat(platform)`: the compose files and the generator (the plane, its network and volumes, the
   relay, the browser's and SearxNG's networks, SearxNG's settings) and the environment examples.
5. `ci(deploy)`: the governed deployment tool moves every service of the API's image with the API.
6. `ci(sandbox-isolation)`: the real-engine probe of the deployment, in the image job.
7. `test(invariants)`: `INV-GWY-01` to `06`, `INV-ARC-04`, the restatements, the proposed gaps
   `PG-03` to `PG-08` registered and closed as `GAP-59` to `GAP-64`, and the kill list.
8. `docs(specs)`: this spec marked as built, the constitution's amendment, the measurements, the
   migration plan in quickstart.md, and the specs that name the changed rules (001, 009, 011, 013,
   015, 016).

The later steps of User Story 6 are not planned.

## Migration plan (a deployment that runs a compose file of its own)

The release does not reach such a deployment; its operator makes the change below before upgrading
Core to the release that turns gateway mode on, or sets `AGENT_EGRESS_UNSAFE_DIRECT=true` for the
API until they do. The exact service blocks are those of the shipped
`packages/platform/docker-compose.yml` of that release.

1. **The change.** Add the networks `agent_egress_network` (bridge), `web_render_network` and
   `search_network` (both `internal: true`, with the isolated gateway modes of `sandbox_network`);
   the volumes `agent_egress` and `agent_egress_search`; the services `agent-egress` (the API's
   image, its own entry point, its network only, both volumes) and `searxng-relay` (the API's image,
   `network_mode: "service:searxng"`, the search volume only). Give `api` the networks
   `web_render_network` and `search_network` and the volume `agent_egress`. Move `browser` to
   `web_render_network` and `searxng` to `search_network`, each with no other network; remove
   SearxNG's `depends_on: redis`. In SearxNG's settings, add `outgoing.proxies` for
   `http://127.0.0.1:3128`, turn its Redis off and delete `server.secret_key`; pass the deployment's
   generated key as `SEARXNG_SECRET`. A deployment whose private MCP servers run on a compose network
   attaches `agent-egress` to that network and lists the origin with it
   (`PROJECT_DAVID_MCP_PRIVATE_ORIGINS`); one whose servers run on the shared network moves them to a
   network of their own first.
2. **Read-only checks, where the stack serves.**
   `docker network inspect web_render_network search_network agent_egress_network --format '{{.Name}} {{.Internal}} {{range .Containers}}{{.Name}} {{end}}'`
   (two internal networks, each with the API and one service; the plane's network with the plane
   alone); `docker inspect browserless_chromium searxng --format '{{.Name}} {{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}'`
   (one network each); `docker logs agent_egress 2>&1 | grep -m1 'rules in place'` (the plane's
   own check of its rules at start); one web read and one MCP discovery through the API, then
   `docker logs agent_egress 2>&1 | grep -c agent_egress_tunnel` (the record grew).
3. **Rollback.** Restore the saved compose file and SearxNG settings and recreate the changed
   services; or keep the new files and set `AGENT_EGRESS_UNSAFE_DIRECT=true` for the API, which
   reconnects directly and says so in its log.
4. **Credentials to rotate.** SearxNG's secret key, which the shipped settings fixed and which was
   therefore public: the new arrangement reads a generated one. The old arrangement gave the browser
   and SearxNG no credential of the platform, so nothing else needs rotating on its account.

For a deployment that deploys through the governed deployment tool, the tool of the same release
pins and recreates the plane with the API (research D15); the compose change of step 1 is a
separate, reviewed change, because the tool refuses any other change of the configuration.

A platform stack that the launcher (`pdavid`) runs is one of two kinds. A managed runtime
(`--managed-runtime`) copies the shipped compose file and SearxNG's settings again at every start,
so it gets the whole arrangement with the release. An unmanaged runtime keeps its own copies and
adds only what they lack in a generated overlay (016 research E45): the plane, the relay, the
three networks, the two volumes, SearxNG's `SEARXNG_SECRET` and the API's wait for the plane, but
neither the API's new mount and networks nor the browser's and SearxNG's moves, and it keeps its
own pin of the API's image. Nothing changes for it until its operator moves the API to an image
with gateway mode; that operator makes step 1's changes to the API, the browser and SearxNG in the
same edit, or sets `AGENT_EGRESS_UNSAFE_DIRECT=true` for the API until they do.

## Project Structure

### Documentation (this feature)

```text
specs/017-outbound-gateway/
├── spec.md
├── plan.md                      # this file
├── research.md
├── data-model.md
├── quickstart.md
├── tasks.md
├── checklists/
│   └── requirements.md
└── contracts/
    ├── agent-egress.md          # the plane, its sockets, its tunnel head and its answers
    ├── network-placement.md     # the browser, SearxNG and the relay
    ├── shared-core.md           # what the three planes share and what each keeps
    └── proposed-invariants.md   # INV-GWY-01 to 06, INV-ARC-04, restatements, PG-03 to PG-08
```

### Source Code (repository root; as built)

```text
apps/core/src/api/entities_api/
├── outbound/                    # new: the shared core (moved from egress/, research D12)
│   ├── wall.py                  # routing rules, their check, the privilege drop
│   ├── destinations.py          # public and private destinations over principle VI, upstream TLS
│   ├── private.py               # the operator's private networks
│   ├── hosts.py                 # exact host names and host lists
│   ├── record.py                # what a record line may show of a host or a method
│   └── tunnel.py                # the agent plane's tunnel head and answers (Core and the plane)
├── agentegress/                 # new: the agent egress plane
│   ├── __main__.py              # settings, rules and their check, privileges, sockets, serve
│   ├── plane.py                 # both sockets: the heads, the checks, bounds, forwarding, record
│   ├── relay.py                 # the relay in SearxNG's namespace
│   └── settings.py              # the plane's settings, bounds and search host list
├── services/agent_egress_client.py  # new: Core's network backend and mode
├── egress/                      # imports the shared core; its own rules and protocol stay
├── gitproxy/                    # imports the shared core; its own rules and protocol stay
├── orchestration/mcp_outbound_transport.py  # uses the backend
├── services/web_egress.py       # uses the backend
└── services/favicon_resolver.py # uses the backend
packages/platform/docker-compose.yml, packages/platform/projectdavid_platform/docker-compose.yml,
apps/core/docker-compose.dev.example.yml, apps/core/src/api/entities_api/cli/generate_docker_compose.py
packages/platform/docker/searxng/settings.yml (and its copies), the environment examples
tools/deploy/core-production.py, tools/tests/test_core_deployment.py
tests/invariants/test_outbound_gateway.py  # new
apps/core/tests/sandbox_isolation/test_agent_egress_rules.py   # new: the rules on a real kernel
apps/core/tests/sandbox_isolation/agent_egress_network.py      # new: the deployment on a real engine
apps/core/tests/unit/test_agent_egress_upstream.py             # new: no Nagle delay upstream
```

The planned `listeners.py`, `bounds.py` and `settings.py` of the shared core were not built: each
plane keeps its own (research, section 11).

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Proposed ids written in a spec | the catalogue owns ids; the proposals took the ids they proposed, and `PG-03` to `PG-08` became `GAP-59` to `GAP-64` |
| A third proxy container | Core's tenant-directed connections need a wall outside Core's own code; neither coding proxy fits (one terminates TLS for a hostile client, the other holds tokens) (research D1) |
| A relay container in SearxNG's namespace | SearxNG speaks only to proxies over TCP, and the plane takes Unix sockets only (research D9) |
| A change to the governed deployment tool | a plane that runs the API's image must move with the API (research D15) |
| Edits under `apps/` | as in [016 plan](../016-coding-agent/plan.md#complexity-tracking): the monorepo is the source of truth since the cutover |
