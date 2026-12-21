# Contract: one core, three planes

**Status**: built, with the differences that [research.md](../research.md), section 11, gives: the
listeners, the counters for bounds and the settings readers stayed in each plane, and the host
names (`outbound/hosts.py`) and the agent plane's tunnel head (`outbound/tunnel.py`) joined the
core. Proven by `INV-ARC-04` and by the existing proofs of the coding proxies, which follow their
code to its new place with no rule changed (research D12).

## 1. What is shared, and where it comes from

| Part | Today (research E9 to E11) | After the move (`outbound/`) | Used by |
|---|---|---|---|
| Principle VI's policy | `services/outbound_network_policy.py` | stays there (Core calls it too) | Core, all three planes |
| Routing rules, their check, the privilege drop | `egress/wall.py` | `outbound/wall.py` | all three planes |
| Destinations (public, private) and the upstream TLS context | `egress/proxy.py` (`public_destination`, `private_destination`, `upstream_context`, `Unresolved`) | `outbound/destinations.py` | coding egress, git proxy, agent plane (search) |
| The operator's private networks | `egress/private.py` | `outbound/private.py` | coding egress, git proxy, agent plane (MCP origins) |
| Unix socket listeners, their volumes and owners | each plane's own code | not moved: each plane keeps its own | each plane |
| Counters for bounds | each plane's own code | not moved: each plane keeps its own | each plane |
| The record line (fields, cuts, no content) | `egress/rules.py::fact_line` and the git proxy's own | `outbound/record.py` | all three planes; each keeps its event name |
| Settings (positive integers, absolute paths, fail closed) | `egress/settings.py`, `gitproxy/settings.py` | not moved: each plane keeps its readers and its names | each plane |
| Exact host names and host lists | `egress/hosts.py` | `outbound/hosts.py` | coding egress, the agent plane's search host list, Core's git routes |
| The agent plane's tunnel head and answers | new | `outbound/tunnel.py` | Core's client, the agent plane |
| Shown values (`shown_host`, `shown_method`) | `egress/proxy.py` | `outbound/record.py` | coding egress, git proxy |

## 2. What each plane keeps

| Plane | Its own |
|---|---|
| coding egress proxy | TLS termination with the deployment CA, the session's allow-list, the rules per request (downloads only, no credential header from the guest), the owner's credentials that Core hands it and the one header it adds (spec 016 T047), the cache of anonymous downloads (T083), the control protocol with Core and the sandbox, `CODING_EGRESS_*` settings, the CA key |
| git proxy | git's smart HTTP protocol, grants from Core, the pack reader and push proofs, the installation tokens, the git host, `CODING_GIT_*` settings |
| agent egress plane | the tunnel head, the checks per purpose, the search host list, the relay, `AGENT_EGRESS_*` settings, no credential |

Each keeps its process, container, network, volumes and switch: a failure, a restart or a bound
of one never touches another (research D1).

## 3. The rule (`INV-ARC-04`)

- `egress`, `gitproxy` and `agentegress` import from `outbound`, from
  `services/outbound_network_policy.py` and from their own package, and from no other plane.
- `outbound` imports from no plane.
- The planes' third-party imports stay `h11` alone (as the git proxy's test already requires for
  it); TLS contexts that need `certifi` stay in the shared destinations module.

## 4. What the move must not change

Every catalogued proof and required mutant of `INV-COD-14`, `INV-COD-15`, `INV-COD-19` and
`INV-COD-20` passes at its new path; the kill list, run before and after the move, kills the same
mutants (a mutant's file path follows its code; its find string does not change). The coding
proxies' compose blocks, settings and record lines are unchanged.
