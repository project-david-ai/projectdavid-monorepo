# Data Model: Outbound gateway

Nothing here is stored. The build adds no table, column, migration, Redis key or file; its
entities live in the planes' memory, in their settings and in the compose files, and the only
evidence is one log line per tunnel. The aggregates below are those of the context `gateway`
(research D13).

## EgressPlane (aggregate)

One data plane of the outbound gateway. Three exist:

| Plane | Entry point | Client | Network | Sockets (volume: who mounts it) | Holds | Switch |
|---|---|---|---|---|---|---|
| coding egress proxy | `egress` | a coding session (untrusted) | `coding_egress_network` | sessions' sockets (`coding_egress`: proxy, sandbox); control (`coding_egress_control`: proxy, API) | the deployment CA's key | `CODING_EGRESS_ENABLED` |
| git proxy | `gitproxy` | a coding session (untrusted), with grants from Core | `coding_git_network` | sessions' sockets, control (API-only volume) | live installation tokens | `CODING_GIT_ENABLED` |
| agent egress plane (new) | `agentegress` | Core's API (trusted); SearxNG through its relay | `agent_egress_network` | `core.sock` (`agent_egress`: plane, API); `search.sock` (`agent_egress_search`: plane, relay) | nothing | gateway mode in Core (`AGENT_EGRESS_UNSAFE_DIRECT` absent) |

Every plane, whatever its protocol (rules of the shared core, `INV-GWY-03` for the new one and
`INV-COD-14`, `15`, `19`, `20` for the coding proxies):

- serves only on Unix sockets in volumes that only its clients mount;
- runs on a network that no other service joins;
- puts its routing rules in place and checks them before it serves, then holds no root and no
  capability, read-only, with only its own settings;
- reads its bounds from its own settings, accepting only positive values, and fails to start on a
  bad one;
- writes one record line per connection or request, never with a path, query, header or body.

State in memory (agent plane): the counters of open tunnels per owner, per Run and in all, and the
sliding counts of tunnels per minute; nothing survives a restart.

## EgressTunnel (aggregate)

One connection that the agent egress plane forwards.

| Field | From | Rule |
|---|---|---|
| `purpose` | the head: `mcp`, `web`, `favicon` (Core's socket); `search` (SearxNG's socket, implied) | an unknown purpose is `bad_request` |
| `address`, `port` | the `CONNECT` target (Core's socket: a numeric address that Core pinned; SearxNG's socket: a host name) | Core's socket takes only a numeric address; SearxNG's only a name on the search host list, port 443 |
| `origin` | `Gateway-Origin` (Core's socket only): `scheme://host:port` as Core's policy normalised it | its port equals the target's; `mcp` needs `https` unless the origin is the operator's |
| `owner` | `Gateway-Owner`: 64 hex characters, the owner's SHA-256 pseudonym | required on Core's socket; `-` for search |
| `run` | `Gateway-Run`: a Run id, or `-` (an MCP discovery outside a Run) | counted for bounds per Run when present |
| `address_class` | the plane's check | `public`, or `operator` for an address inside the networks that the operator listed for that exact origin (`mcp` only) |
| `outcome` | the plane | `forwarded`, `not_permitted`, `bound`, `bad_request`, `unreachable`, `timeout`, `cut` |
| `bytes_in`, `bytes_out`, `seconds` | the plane | counted against the tunnel's bounds |

Lifecycle: `head read` → `checked` (or refused with its outcome) → `connected` (or `unreachable`,
`timeout`) → `forwarding` → `closed` or `cut` (a bound, the plane's stop). The record line is written
once, when the tunnel ends or is refused.

## NetworkPlacement (aggregate)

Where a service that renders or parses outside content sits.

| Service | Networks | Members of its network | Its way out |
|---|---|---|---|
| `browser` | `web_render_network` (internal, isolated gateway) | `api`, `browser` | none: Core fetches every request of a page (`PI-06`) |
| `searxng` | `search_network` (internal, isolated gateway) | `api`, `searxng` (and `searxng-relay`, in its namespace) | the relay on `127.0.0.1:3128`, then the plane's `search.sock` |

SearxNG keeps no state in the platform's stores (no Redis), and reads its secret from
`SEARXNG_SECRET`.

## Value objects

- **Bounds** (research D11): per owner (tunnels at once, tunnels per minute), per Run (tunnels at
  once), in all (tunnels at once), per purpose (bytes in, bytes out, lifetime, idle time), and for
  the search socket (tunnels at once, per minute, bytes, lifetime, idle time).
- **RecordLine** `agent_egress_tunnel`: `plane`, `purpose`, `owner`, `run`, `host` (the origin's
  host name for Core's tunnels, the target name for search; at most 253 characters), `address_class`,
  `port`, `outcome`, `bytes_in`, `bytes_out`, `seconds`, and on a line for refusals over a bound that
  stands for more than one, `count` (from dev at e0e16e4; its attribution: spec FR-015).
- **Mode** (Core): `gateway` (nothing set) or `direct` (`AGENT_EGRESS_UNSAFE_DIRECT=true`).

## Settings

| Setting | Read by | Default | Meaning |
|---|---|---|---|
| `AGENT_EGRESS_SOCKET` | API | `/run/agent-egress/core.sock` | Core's socket of the plane |
| `AGENT_EGRESS_UNSAFE_DIRECT` | API | absent | `true` connects directly, logged at start and per connection |
| `AGENT_EGRESS_RUN_DIR` | plane | `/run/agent-egress` | the volume of Core's socket |
| `AGENT_EGRESS_SEARCH_DIR` | plane, relay | `/run/agent-egress-search` | the volume of SearxNG's socket |
| `AGENT_EGRESS_SEARCH_HOSTS` | plane | the hosts of the engines that the shipped settings enable | exact host names that SearxNG may reach |
| `AGENT_EGRESS_OWNER_TUNNELS`, `AGENT_EGRESS_OWNER_TUNNELS_PER_MINUTE`, `AGENT_EGRESS_RUN_TUNNELS`, `AGENT_EGRESS_TUNNELS`, `AGENT_EGRESS_SEARCH_TUNNELS` | plane | 32, 600, 16, 1024, 64 | bounds; only other positive values |
| `PROJECT_DAVID_MCP_PRIVATE_ORIGINS` | API, plane | `{}` | the operator's private MCP origins and their networks (unchanged meaning) |
| `SEARXNG_SECRET` | SearxNG | the deployment's generated `SEARXNG_SECRET_KEY`, which the compose files pass under this name and require | SearxNG's secret key (replaces the shipped fixed one) |

No setting holds a credential that the plane uses; the plane's container receives only the settings
above, never the deployment's whole environment.
