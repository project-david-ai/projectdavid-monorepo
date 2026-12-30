# Implementation Plan: Workload identity and metadata isolation

**Branch**: `019-workload-identity` | **Date**: 2026-12-26 | **Spec**: [spec.md](spec.md)

## Summary

A small host service, the workload credential broker, gives each workload its own short-lived IAM
role on a Unix socket that only that workload's container mounts, and knows its callers from the
kernel and the container engine. The host drops all container traffic to the metadata service in
the kernel. Removing object versions, which erasure needs, is a permission of the broker's purge
service alone. A preflight checks the running host and refuses a release that breaks the rules;
an interim mode is the rollback. Local and self-hosted deployments are unchanged, because all of it
is added by a Compose overlay and a host installer.

## Technical Context

**Language/Version**: Python 3.11 in Core's images; the host's system `python3` for the broker and
the preflight (standard library and `python3-boto3`); nftables; systemd; Terraform 1.6 or later.

**Primary Dependencies**: none new in Core. The SDKs' `credential_process` takes the broker's
credentials, so boto3 in the images needs no new code path.

**Storage**: no table, column, migration or Redis key.

**Testing**: the invariant suite (`test_workload_identity.py`, with the Docker records, `/proc`,
STS, S3 and the purge socket stood in for: 25 functions; `kill_list_workload.yaml`: 57 required
mutants); the IAM policy simulator
(`permission_matrix.py`); a lab run of the host parts on a systemd host
([quickstart.md](quickstart.md)).

**Target Platform**: a Linux Docker host on EC2.

**Constraints**: fail closed; no credential, setting value or presigned URL in any output; no
change to any price, meter, wallet, provider, route or storage key; no package release (the
change is in Core, because the images install the storage package from the index before a
release publishes it).

## Constitution Check

*Checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md) v8.0.0 when it
was built, and again on 2026-12-30 against v8.4.0. Version 8.3.0 took two of its requirements from here: a
container gets the rights of its own work alone (V), and a release is held to the host's own checks where a
deployment uses workload identities (the workflow section).*

- **I. Tenant isolation**: passes. No route or query changes; the roles narrow what each process
  can reach beneath the platform.
- **II. Erasure**: passes, and it is the part that needed care. Erasure still removes every version
  and reports success only when none remains (INV-WLD-05), through the purge service.
- **III. Aggregates own their invariants**: passes; the context `workload` with four aggregates.
- **IV. Evidence**: not touched.
- **V. Secrets never leave and errors say nothing**: passes, and the change serves it: short-lived
  credentials per workload, none baked in, none in a log, fixed refusal codes.
- **VI. Outbound access**: unchanged. The agent egress plane already refuses link-local
  destinations for tenant-chosen addresses; the guard closes the metadata service to every
  container whatever opens the connection.
- **VII. One published language**: passes; no API, frame or SDK type changes.
- **VIII. Invariants are executable**: passes; seven invariants with proofs and required mutants.
- **IX to XII**: not touched. What the broker reads from a caller is one line of bounded length, and
  its sessions and requests have time limits of their own.
- **Development workflow (controls in deployment configuration)**: the shipped Compose files and
  generators are **not** changed, on purpose: a local or sovereign deployment must not need AWS or
  a broker. The control is delivered as an overlay. A check finds every shipped Compose file and
  generator that runs both workloads and proves that the overlay applied over it meets the rules
  (INV-WLD-01), and another that none of them depends on the broker without it (INV-WLD-07). The
  reviewer should judge whether this meets the rule.

## Decisions

| Question | Decision | Why not the other way |
|---|---|---|
| How a container gets credentials | Host broker, `credential_process` over a per-workload Unix socket | Static keys are long-lived secrets. A sidecar needs its own credential to start. An HTTP credential endpoint puts identity back on the network. IAM Roles Anywhere needs a CA and a private key in each container. |
| How the broker knows the caller | `SO_PEERCRED` (and a pidfd where the kernel gives one), the control group, the engine's record | An IP address is not an identity and changes with every recreation. |
| Who may remove versions | A purge service in the broker, for one already-deleted key at a time | Giving the API `s3:DeleteObjectVersion` exposes it to every request. Leaving versions to the lifecycle breaks hard deletion. |
| Where the metadata rules live | nftables, `prerouting` at raw priority, in a table of their own | `DOCKER-USER` runs in the forward path and belongs to Docker's rules; a rule per container address goes stale. |
| How it is turned on | An overlay, a host installer and a workflow variable | Changing the shipped files would make every installation need AWS. |
| How presence is asked before deletion | A listing under the key | A role scoped to a prefix may be refused a `HEAD` of a missing key. |
| What the API may do in owners' AWS accounts | Ask for a role with an external ID, where the operator switched it on; Core then checks each role ([009](../009-tool-integration/plan.md)) | Naming the accounts in the policy would need a change of the infrastructure for each owner. The right to ask gives nothing by itself: the owner's role decides. |

## Migration plan

For a deployment on AWS whose containers take the host role's credentials from the metadata
service. The commands are in [the runbook](../../apps/core/deploy/workload-identity/README.md).

**The exact change**: the roles and instance profiles of
`apps/core/deploy/workload-identity/terraform`; the broker, preflight and guard by `install.sh`;
the overlay beside the runtime's Compose files; the deployment engine of this version; the metadata
options (IMDSv2 required, hop limit 1, IPv6 disabled); the host's instance profile, last. Until then
the workload roles also trust the role the host has, from that instance only
(`transition_role_arn`), so the two services use the broker before the host loses anything.

**Read-only checks that show the control in place**: the preflight (`all checks passed`);
`workload_broker.py --check`; `permission_matrix.py`; `verify_live_permissions.py` from inside the
two containers (it writes one test object and removes it); `aws s3api head-bucket` from the host
answering 403.

**Rollback**: the interim mode (runbook). It restores the two workloads' access without giving any
other container the metadata service. Once the host's role has changed, it needs the old instance
profile back, or `interim_mode` where no permissions boundary keeps the host from the storage.

**Credentials to rotate**: the old instance role's sessions (revoke them once no host uses the
role), and any secret a container could have read with that role, such as Parameter Store values
readable through the Systems Manager managed policy.

## Project Structure

```text
specs/019-workload-identity/        spec, plan, data model, tasks, quickstart, contracts, checklist
apps/core/deploy/workload-identity/ broker, preflight, guard rules, units, installer, overlays,
                                    checks, Terraform and runbook
apps/core/src/api/entities_api/workload_identity/  the SDK's credential client and config
apps/core/src/api/entities_api/services/storage_erasure.py  Core's side of the purge service
tools/deploy/                       the deployment engine runs the preflight
.github/workflows/deploy-core.yml   checks the instance's metadata options
tests/invariants/                   test_workload_identity.py, kill_list_workload.yaml
```
