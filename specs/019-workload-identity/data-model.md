# Data Model: Workload identity

Nothing here adds a table, column, migration or API type. The entities live in the host's
configuration, in IAM, in the kernel and in the broker's memory. The aggregates are those of the
context `workload`.

## WorkloadIdentity (aggregate)

One cloud identity for one Compose service of the deployment's project.

| Field | Meaning |
|---|---|
| name | `core-api`, `ingestion` (configuration) |
| service | the Compose service it serves (`api`, `ingestion-worker`) |
| role_arn | the IAM role the broker assumes for it |
| uid, gid | the user the service runs as, who alone may open its socket |
| socket directory | `<socket_root>/<name>/`, root-owned, mode 0711, mounted read-only into that service only |
| session | the role's current credentials, held in memory, renewed below 30 minutes left, served stale only while STS fails and more than 5 minutes remain |

A caller is a `(peer pid, container id)` pair read from the kernel; the container engine's record
gives its project, service and isolation. A refusal is a code (`not-a-container`,
`another-workload`, `unsafe-container`, `unknown-container`, `caller-gone`, `docker-unavailable`,
`no-credentials`). Protocol: [contracts/broker-protocol.md](contracts/broker-protocol.md).

Rules: INV-WLD-01, INV-WLD-02.

## MetadataGuard (aggregate)

The nftables table `inet pd_imds` of the host, with its unit, its verify timer and the metadata
options of the instance.

| Field | Enforced | Interim |
|---|---|---|
| forwarded traffic to `169.254.169.254`, `.170.2`, `.170.23`, `fd00:ec2::254`, `::23` | dropped | dropped, but IPv4 `169.254.169.254` from the bridge `pd-imds0` |
| hop limit | 1 | 2 |
| broker | running | not running |

Rules: INV-WLD-03.

## StorageErasure (aggregate)

The removal of one stored object for good.

States: live (newest entry is data) → deleted (newest entry is a delete marker, written by the API)
→ gone (no entry; written by the purge service, older entries first, the marker last). Core reports
success only from the state gone. A purge request names the bucket and the whole key; the service
checks both against its own configuration.

Rules: INV-WLD-04, INV-WLD-05.

## DeploymentCheck (aggregate)

One run of the preflight: a list of named checks, each passed or failed with a fixed reason, over
the guard in the kernel, the units, the sockets, the Compose model on standard input, every running
container and the host's own identity. It holds no secret and changes nothing. The deployment engine
runs it before and after recreating services; a deployment without any sign of workload identities
skips it.

Rules: INV-WLD-06, INV-WLD-07.
