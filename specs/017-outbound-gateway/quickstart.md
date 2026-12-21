# Quickstart: Outbound gateway

**Status**: built. These steps show the plane working in a stack started from the shipped compose
file; §5 runs the proofs, and §6 is the migration of a deployment with a compose file of its own.

## 1. Start the stack with the plane

```bash
cd packages/platform
docker compose up -d
docker compose ps agent-egress searxng-relay browser searxng api
docker logs agent_egress 2>&1 | grep -m1 'rules in place'
docker logs agent_egress 2>&1 | grep -m1 'The agent egress plane is ready.'
docker logs searxng_relay 2>&1 | grep -m1 'The relay to the agent egress plane is ready.'
```

The plane logs that its rules are in place, with the number of the operator's exceptions, before it
serves; the relay logs its start. A plane that cannot put its rules in place, or that finds a
listed network holding one of its own addresses, logs why and does not start.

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
python mutation/run_kill_list.py --context gateway           # the context's required mutants
python mutation/run_kill_list.py M-ARC04-01 M-ARC04-02 M-ARC04-03 M-ARC04-04

cd ../../apps/core
python -m pytest tests/unit/test_agent_egress_upstream.py
python -m pytest tests/sandbox_isolation/test_agent_egress_rules.py \
  --confcutdir=tests/sandbox_isolation                                     # a real kernel
python tests/sandbox_isolation/agent_egress_network.py --plane-image IMAGE  # a real engine
```

The real-kernel test makes a network namespace of its own; where the machine cannot make one it
skips (and fails under `SANDBOX_ISOLATION_REQUIRED=1`, as in CI). The real-engine probe needs
Docker, the internet and an image with Python 3.11 to stand in for the API's (the image job of the
sandbox-isolation workflow passes the sandbox image); it starts the compose file's plane, relay,
SearxNG and browser under its own project name and removes them at the end. Its options:
`--no-internet` skips the checks that need the internet, `--override FILE` adds a compose file for
the machine (on a host without IPv6, SearxNG's newest image needs `GRANIAN_HOST=0.0.0.0` to start),
and `--web-url` names the page to read.

## 6. A deployment with its own compose file

Follow the migration plan in [plan.md](plan.md#migration-plan-a-deployment-that-runs-a-compose-file-of-its-own):
the change, the read-only checks (§2 and §3 above, where the stack serves), the rollback and the
credential to rotate (SearxNG's secret key). A platform stack that the launcher runs without
`--managed-runtime` keeps its own compose file and its own pin of the API's image: the same plan
applies when its operator moves the API to an image with gateway mode.
