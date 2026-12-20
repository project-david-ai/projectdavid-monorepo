# Quickstart: Outbound gateway

**Status**: design only. These are the steps that will show the build working; none of them runs
today, because nothing is built. The build writes the final commands here (tasks T022).

## 1. Start the stack with the plane

```bash
cd packages/platform
docker compose up -d
docker compose ps agent-egress searxng-relay browser searxng api
docker logs agent_egress 2>&1 | grep -m1 'rules in place'
```

The plane logs that its rules are in place before it serves; the relay logs its start.

## 2. See where the browser and SearxNG sit

```bash
docker network inspect web_render_network search_network agent_egress_network \
  --format '{{.Name}} internal={{.Internal}} {{range .Containers}}{{.Name}} {{end}}'
```

Expected: `web_render_network internal=true` with the API and the browser only;
`search_network internal=true` with the API and SearxNG only; `agent_egress_network
internal=false` with the plane alone.

## 3. A web read, an MCP call and a search through the plane

With an Assistant that has web access and an MCP registration (the SDK's quickstart of spec 012
shows how), run one Run that reads a page, calls one MCP tool and searches. Then:

```bash
docker logs agent_egress 2>&1 | grep agent_egress_tunnel | tail -n 20
```

Each line names a purpose (`web`, `mcp`, `search`), a host, an address class, an outcome and bytes;
none names a path, a query, a header or a body.

## 4. Fail closed, and the unsafe setting

```bash
docker compose stop agent-egress
# run the same Run: the web read and the MCP call fail as an unreachable destination does
docker logs fastapi_cosmic_catalyst 2>&1 | grep -m1 'agent egress plane unreachable'
docker compose start agent-egress
```

`AGENT_EGRESS_UNSAFE_DIRECT=true` on the API makes it connect directly and say so in its log at
start and for each connection. No shipped file sets it.

## 5. The proofs

```bash
cd tests/invariants
python -m pytest test_outbound_gateway.py -m "not mutation"
python -m pytest -m mutation -k "GWY or ARC04"   # the required mutants
```

The real-kernel test of the plane's rules runs with Core's sandbox isolation tests
(`apps/core/tests/sandbox_isolation/`), and the real-image job runs §3 in CI.

## 6. A deployment with its own compose file

Follow the migration plan in [plan.md](plan.md#migration-plan-a-deployment-that-runs-a-compose-file-of-its-own):
the change, the read-only checks (§2 and §3 above, where the stack serves), the rollback and the
credential to rotate (SearxNG's secret key).
