# Feature Specification: Workload identity and metadata isolation

**Feature Branch**: `019-workload-identity`

**Created**: 2026-12-26

**Updated**: 2026-12-30: read against the code on `dev` at 4607329; nothing below had to change. The
script that retires a temporary firewall chain was repaired on 2026-12-29 ([tasks.md](tasks.md), T019).

**Status**: Implemented; the cutover of a deployment is its operator's ([tasks.md](tasks.md), phase
3). Everything here is inert until a host is given the Compose overlay, the broker and the
firewall rules; local and self-hosted deployments are unchanged.

**Input**: The story "Permanent Workload Identity and IMDS Isolation for Production Storage"
(a draft on the project board).

## The problem

On a cloud host, a process that reaches the instance metadata service gets the credentials of the
host's instance role. Where that role is what lets the platform read, write and delete its
customers' files, every container that can reach the service holds the same power, whatever it is
for, and one compromised container reaches every file, its versions included. Filtering by the
containers' addresses is no lasting boundary: addresses change when containers are recreated, and
an address is not an identity.

## User Scenarios & Testing

### User Story 1 - Each workload holds only its own, short-lived credentials (Priority: P1)

The API reads, writes and deletes the deployment's objects; the ingestion worker reads uploaded
documents; no other container gets any credential.

**Acceptance**: from the ingestion worker a write and a delete are refused; from the API reading or
removing a version is refused, and so is anything outside the deployment's prefix; a container of
another service, a privileged one and one on the host's network get no credentials; the backups are
refused to every role.

### User Story 2 - No container reaches the metadata service, and the host still does (Priority: P1)

**Acceptance**: a probe from inside every running container fails, before and after containers are
recreated, the Docker engine restarts and the host reboots; a rule that is removed is put back; the
host's management agent keeps its access.

### User Story 3 - Erasure stays complete (Priority: P1)

Deleting a file, erasing an account and purging expired files leave no version behind, although the
API may not remove versions itself.

**Acceptance**: a deleted object has no version and no delete marker left; when the removal cannot
be confirmed, the deletion reports that it is incomplete and a retry finishes it.

### User Story 4 - A deployment that breaks the rules is not promoted, and rollback is safe (Priority: P1)

**Acceptance**: the deployment engine runs a preflight before and after it recreates services, and
rolls back when it fails; the rollback (the interim mode) restores the workloads' access without
giving any other container the metadata service again.

### User Story 5 - Local and self-hosted deployments are unchanged (Priority: P2)

**Acceptance**: no shipped Compose file or generator needs AWS or the broker; the local and Samba
backends and an S3 deployment without the overlay behave as before.

### Edge Cases

- A container recreated with a new address, or an address reused: identity never uses addresses.
- A process of a container nested inside another, a host process, a caller that has already ended:
  refused.
- The Docker engine or STS does not answer: no new credentials; a session already held is served
  while it has more than five minutes left.
- A service that mounts the Docker socket could ask any socket: the preflight refuses a host that
  runs one. The shipped training worker (`training` profile) mounts none (spec 001 FR-023); a host
  file that still gives it one is refused.
- An image older than this feature under the overlay: the API would report erasures complete while
  versions remain, so the preflight refuses it.
- An upload that fails after its bytes were stored: the cleanup removes them with their versions.
- A purge that fails half way: the delete marker stays on top, so the object stays deleted.
- A purge of a key that still reads as a file: refused.
- Both overlays, or the overlay of the other mode: refused by the preflight.
- The kernel has no IPv6: the IPv6 probe counts as blocked.

## Requirements

### Functional Requirements

- **FR-001**: The host runs a credential broker that serves each workload its own role's short-lived
  credentials on a Unix socket that only that workload's container mounts.
- **FR-002**: The broker identifies a caller by the kernel's peer process and the container engine's
  record of its container, never by an address or anything the caller sends.
- **FR-003**: The AWS SDKs in the two workloads use the broker alone (`credential_process`), with
  the metadata service and shared credential files disabled for them.
- **FR-004**: Each role has only its workload's rights on the deployment's prefix; the Core host's
  own role may only assume those roles; the other hosts' roles only manage them; no role reaches a
  backup bucket. Where the operator lets owners connect their own AWS accounts
  (`connect_owner_accounts`, off by default; [009](../009-tool-integration/spec.md), FR-022), the
  API's role may also ask for a role of another account, with an external ID, and for no role of its
  own account.
- **FR-005**: Removing object versions is a permission of the purge service alone, which removes
  every version of one already-deleted key on the API's request and confirms that none remains.
- **FR-006**: Core reports an erasure complete only when the purge service confirms it, or, without
  one, when the backend no longer lists the object.
- **FR-007**: The host drops every container's traffic to the metadata addresses, IPv4 and IPv6,
  before Docker starts and for as long as it runs; the host's own traffic is not affected.
- **FR-008**: The instance metadata service requires IMDSv2, with a hop limit of 1 (2 in the interim
  mode) and IPv6 disabled.
- **FR-009**: A preflight verifies the rules on the running host and in the Compose model, before and
  after a release, and refuses what it cannot verify, printing names and reasons only.
- **FR-010**: An interim mode, also the rollback, lets only the API and the ingestion worker reach
  the metadata service, on a bridge of their own.
- **FR-011**: The infrastructure (roles, policies, instance profiles) is version-controlled and
  carries no account, bucket or role names of any deployment. A deployment may have the roles made
  under its own IAM paths and with its own permissions boundaries.
- **FR-012**: Nothing changes for deployments without the overlay; no price, meter, wallet, provider
  or API contract changes.
- **FR-013**: A host that runs no workload can take the firewall alone, and the preflight checks it.
- **FR-014**: During a cutover the workload roles may also trust the role that the Core host has at
  that time, only from that instance, so that the two services use the broker before the host
  changes its role. The host's role changes last.

## Invariants

Catalogued in `tests/invariants/invariants.yaml` (context `workload`), proved by
`tests/invariants/test_workload_identity.py`, with required mutants in
`tests/invariants/mutation/kill_list_workload.yaml`; rendered in
[contracts/invariants.md](contracts/invariants.md).

- **INV-WLD-01**: credentials come from the broker alone, on the workload's own socket, to the
  running container of its own service.
- **INV-WLD-02**: each identity may do its own work and nothing else.
- **INV-WLD-03**: no container reaches a metadata service; a stopped guard cannot take the rules away.
- **INV-WLD-04**: only the purge service removes versions, only of an already-deleted key under the
  deployment's prefix, the delete marker last.
- **INV-WLD-05**: an object is reported erased only when nothing of it remains.
- **INV-WLD-06**: a release stands only when the preflight passes.
- **INV-WLD-07**: without the overlays nothing changes and nothing needs AWS.

## Success Criteria

The story's release gates and how each is met:

- **SC-001** (every production container probed; host SSM usable): the preflight probes each running
  container and the host, on the Core host and, with `--no-workloads`, on the others.
- **SC-002** (positive and negative permissions, with test objects and policy simulation):
  `permission_matrix.py` asks the IAM policy simulator; `verify_live_permissions.py` asks S3 with a
  test object from inside each workload.
- **SC-003** (other hosts cannot reach the bucket): their roles carry an explicit deny; the matrix
  asks it.
- **SC-004** (ingestion reads and cannot overwrite or purge; API upload, download and deletion work):
  SC-002, plus the operator's check of the running application.
- **SC-005** (erasure purges versions; others cannot; erasure and isolation suites pass):
  INV-WLD-04 and INV-WLD-05, and Core's test suite.
- **SC-006** (recreate, change addresses, restart Docker, reboot; still closed): the lab run of
  [quickstart.md](quickstart.md); identity and the firewall use no container addresses.
- **SC-007** (other bridges, host namespaces, IPv4 and IPv6; sandbox and coding egress): the guard
  drops all forwarded traffic to the metadata addresses; the preflight probes every container.
- **SC-008** (database backups): no role here touches a backup bucket; backup automation is not
  changed. The operator verifies the next backup after the cutover.
- **SC-009** (preflight refuses; safe logs): INV-WLD-06.
- **SC-010** (recovery and rollback; lab tests; approval): [plan.md](plan.md), migration plan, and
  [the runbook](../../apps/core/deploy/workload-identity/README.md).
- **SC-011** (no price, meter, wallet, provider or API contract change): none.

## Assumptions

- The Core host is Linux with systemd, nftables, the system's `python3` and `python3-boto3`, and
  Docker Engine (28 or later for the interim mode), and runs the Compose project that the broker's
  configuration names.
- The deployment stores its files in S3 (`STORAGE_BACKEND=s3`) with versioning on.
- Whoever administers the host (root) is trusted: the broker protects workloads from one another,
  not from the host.

## Out of scope

- Identity for services other than the API and the ingestion worker, including training workers.
- Workload identity on other clouds, or on Kubernetes.
- Moving the erasure authority out of the API's reach altogether: the purge service acts on the
  API's request, so a compromised API can still delete an object and then have its versions removed.
  What it gains: it cannot read or remove another object's versions, touch another prefix or bucket,
  or act outside its session's rights, and every purge is logged.
