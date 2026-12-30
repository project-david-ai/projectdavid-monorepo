# Feature Specification: Distribution and licensing

**Feature Branch**: `011-distribution-licensing`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Distribution and licensing bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

**Updated**: 2026-12-26, reverse engineered again from `dev` at e0e16e4: what the platform CLI does
on the operator's machine is now described (FR-003 to FR-012, User Stories 3 and 4). Where the code
does not keep a requirement, it stands and a task of that day's convergence names it
([tasks.md](tasks.md), Phase 5); those registered as gaps name them.

Distribution and licensing covers the operator's side of the platform: the `projectdavid_platform`
CLI that installs and runs a deployment validates an offline license signed by Project David,
and allows a finite grace period without one. It is a separate deployment concern with no tenant
data. Its rules are the invariants `INV-DST-01` to `INV-DST-05` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_distribution.py`. Where the code does not keep a rule, the rule still
stands and the shortfall is a registered gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only genuine, current licenses run (Priority: P2)

An operator installs the platform with a license file. The CLI accepts it only if Project David
signed it and it has not expired; without a license it runs for a finite grace period and then
stops.

**Why this priority**: commercial protection of the platform; no tenant data is at stake, so it
ranks after the tenant-facing contexts.

**Independent Test**: `cd tests/invariants && python -m pytest test_distribution.py -k
"trust_anchor_and_unexpired or finite"`.

**Acceptance Scenarios**:

1. **Given** a license signed by the trust anchor and valid for 90 days, **When** it is
   validated, **Then** it is valid and runnable, with its organisation and remaining days
   (INV-DST-01).
2. **Given** a tampered, extended, foreign-signed or malformed license, **When** it is validated,
   **Then** it is invalid; **Given** an expired one, **Then** it is expired; neither is runnable
   (INV-DST-01).
3. **Given** no license, **When** the CLI first runs, **Then** it records the start of the grace
   period and runs; **Given** a grace start more than 30 days ago, **Then** it is missing and not
   runnable (INV-DST-01).
4. **Given** a signed license whose expiry has no time zone, **When** it is validated, **Then**
   it is invalid, not a crash (INV-DST-01).

---

### User Story 2 - Nothing local can extend trust (Priority: P3)

Nothing on the operator's machine, neither an environment variable nor the file the CLI writes,
can replace the trust anchor or extend the grace period beyond its length.

**Why this priority**: a replaceable anchor turns licensing into an honour system.

**Independent Test**: `cd tests/invariants && python -m pytest test_distribution.py -k
"replace_the_license or grace_marker or clock_corrected"`.

**Acceptance Scenarios**:

1. **Given** `PDAVID_PUBLIC_KEY_B64` set to an attacker's key and a license the attacker signed,
   **When** it is validated, **Then** it is invalid and not runnable, and a license signed by the
   pinned key is still valid (INV-DST-02; GAP-08, closed).
2. **Given** a grace marker dated more than a day in the future, **When** the CLI runs, **Then**
   there is no grace period: the result is missing and not runnable (INV-DST-02; GAP-08, closed).
3. **Given** a marker a few hours ahead of the clock (a clock set to the wrong time zone and
   corrected), **When** the CLI runs, **Then** the grace period counts from the marker with an age
   of zero, never a negative one (INV-DST-02).
4. **Given** a marker that cannot be read (not a date, empty, not text, without a time zone, or
   not a file), **When** the CLI runs, **Then** there is no grace period and no crash
   (INV-DST-02).

### User Story 3 - One command installs the platform with secrets of its own (Priority: P1)

An operator runs the CLI in an empty directory and gets a working stack whose secrets were made for
this installation, readable by the operator alone.

**Why this priority**: the generated file holds every credential of the deployment and every
address its services use.

**Independent Test**: generate a runtime in an empty directory under umask 022 and read the file's
mode, its values and the command's output (`tests/invariants/test_distribution.py`).

**Acceptance Scenarios**:

1. **Given** an empty directory, **When** the stack is first started, **Then** `.env` holds random
   secrets of this installation and every address in it is well formed (INV-DST-04; GAP-216,
   closed).
2. **Given** the same, **Then** `.env` is readable by its owner only and no secret is printed unless
   the operator asks for it (INV-DST-03; GAP-217, closed).
3. **Given** a caller that asks `bootstrap-admin` to write the admin key to a file, **When** it
   succeeds, **Then** the key is in a file that only its owner reads, written atomically, and the
   answer does not contain it.

---

### User Story 4 - Upgrades and destructive commands do no silent harm (Priority: P2)

An operator upgrades the package, or asks it to destroy the stack.

**Why this priority**: an upgrade must not lose the operator's choices, and a destructive command
must destroy only what it says.

**Independent Test**: upgrade a generated directory with an edited `.env`; run `--nuke` on a host
with other containers (the package's `tests/test_nuke_and_join.py` checks that only Compose runs,
on the stack's own files; not run on a Docker host).

**Acceptance Scenarios**:

1. **Given** a generated runtime with operator values, **When** a newer release runs there, **Then**
   missing settings are added, obsolete generated defaults are migrated, and no value or secret
   that was set is replaced.
2. **Given** the operator confirms `--nuke`, **Then** only this stack's containers, volumes and
   images are removed.

### Edge Cases

- A license signed with a naive timestamp used to raise `TypeError` instead of returning invalid
  (side finding, task T007, done): it is invalid now. The issuer script always signs a time zone.
- The grace marker lives at `~/.pdavid/.grace_start`; the license is looked up from the explicit
  path, `PDAVID_LICENSE_PATH`, the working directory and `~/.pdavid/`.
- Deleting the marker starts the grace period again. The check is offline and nothing outside the
  machine remembers the first run, so only a license ends that; INV-DST-02 does not promise more.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (validity): Only a license signed by the trust anchor and unexpired MUST be valid,
  and the unlicensed grace period MUST be finite. Invariant: INV-DST-01.
- **FR-002** (local trust): Runtime configuration MUST NOT be able to replace the trust anchor,
  and the grace marker MUST NOT extend the grace period: a marker that cannot be read, or that is
  dated more than a day ahead of the clock, is no grace at all. Invariant: INV-DST-02 (GAP-08,
  closed).

FR-003 to FR-012 were reverse engineered from `dev` at e0e16e4. Unless one is named, they have no
catalogued invariant yet; "not kept" names the task. The package's own tests
(`packages/platform/tests`) exercise the credential handoff, the reconciliation, the storage
checks, the env defaults, the billing provisioning, what `configure` stores, what `--nuke` removes
and which image a joining worker runs.

- **FR-003** (first run): The first `up` writes `.env` with secrets made for the installation, and
  every value that a service reads from it MUST be usable as written, addresses included.
  Invariant: INV-DST-04 (GAP-216, closed).
- **FR-004** (the operator's secrets): `.env` MUST be readable by its owner only, and the CLI MUST
  NOT print a secret that the operator did not ask to see. Invariant: INV-DST-03 (GAP-217, closed);
  an `.env` that pdavid generated is tightened, an operator's own is named in a warning, and on
  Windows the folder's permissions decide. `configure` MUST store a value exactly as given: it
  writes the form that Docker Compose and python-dotenv read back, and refuses a value that no
  form can carry (T020).
- **FR-005** (admin credential): `bootstrap-admin` can hand the admin key to a file that only its
  owner reads, written atomically, with the answer carrying no key; it also gives the runtime a
  stable, non-secret instance id.
- **FR-006** (storage profiles): `--environment dev` selects the Samba backend and `sovereign` the
  local one; an existing `.env` that names another backend, or lacks the database address or a
  generated secret, is refused; before `up`, the CLI checks that the API and the ingestion worker
  agree on the storage backend, without logging the composed configuration. On Linux Samba writes its
  share as `SAMBA_USERID`: the CLI hands that user an empty share folder when it runs as root, and
  otherwise names a folder that the user cannot write, with the command that fixes it (INV-DST-05;
  GAP-242, closed).
- **FR-007** (upgrades): A newer release adds missing settings and services through a generated
  overlay, migrates obsolete generated defaults, never replaces a value or a secret that is set,
  never edits the operator's own files and never adds a host bind without the operator's review.
  Where a local value or file is still exactly what a release shipped and it exposed a service (a
  publication beyond the loopback interface, a proxy route without authentication), the overlay
  replaces it; exposure of the operator's own stays and is named in a warning.
- **FR-008** (optional billing bridges): `provision-billing` is off until run; it writes the bridge
  secrets readable by their owner only and a compose overlay that turns the bridges on. The public
  package MUST depend on nothing outside this repository (not kept: T019).
- **FR-009** (workers): `worker --join` adds a GPU host to the cluster with the inference worker of
  the same release as the stack: the image that the packaged compose file of the installed
  package names, so the joining host installs the head node's version of the package (T022).
- **FR-010** (destructive commands): `--nuke`, after the operator types the confirmation, MUST
  remove only this stack's containers, volumes and images: Compose takes down the stack's own
  project, and nothing prunes the host (T021).
- **FR-011** (the license exemption): Only the frozen executable built from
  `packages/platform/standalone/` runs without a license check; the package never does, and it
  refuses to start when its validator is missing.
- **FR-012** (license metadata): Every published package MUST declare the license of its `LICENSE`
  file. The repository's registry check (`tools/ci/check_registry.py`, run on every pull request)
  holds each package's metadata against it (kept since 2026-12-26, T018).

### Key Entities *(include if feature involves data)*

- **License** (value object, validated offline): Ed25519-signed payload with organisation and
  expiry; the result carries a status (`valid`, `grace`, `expired`, `invalid`, `missing`).
- **Grace marker**: the local record of the first unlicensed run.
- **Runtime directory**: the generated `.env`, the compose files (packaged or generated) and the
  secrets and instance id that the CLI writes there.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 5 invariants of this context (all aggregate) are proved by at least one test
  (15 test functions); checked by `test_registry.py`.
- **SC-002**: All 21 required licensing and distribution mutants are killed; checked by
  `python mutation/run_kill_list.py --context distribution`.
- **SC-003**: GAP-08 (medium) is closed (2026-12-12): the anchor is pinned in code and a marker
  that cannot be read or is dated ahead gives no grace, both detected by their strict expected
  failures turning into unexpected passes and kept as regression tests. The defects that the
  convergence of 2026-12-26 found in the CLI's installation and upgrade behaviour are closed (GAP-216,
  GAP-217; [tasks.md](tasks.md), Phase 5; T019 waits for the owner's decision), and so is GAP-242, which a
  local setup on Linux found on 2026-12-28.

## Assumptions

- The code on `dev` at 25af2f7 was the behaviour specified; GAP-08 was remediated in this
  monorepo after the cutover (2026-12-12), and the fix reaches operators with the next release of
  the platform package.
- The license signing key never enters the repository; the suite signs test licenses with keys
  generated at test time.
- Licensing protects distribution, not tenant data; it is out of the tenant-isolation scope of
  the constitution's principle I.
- The sandbox image's optional gVisor binary (build argument `INSTALL_GVISOR=true`) is a
  third-party binary, pinned in the Dockerfile to a release and a SHA-512 digest. It is not part
  of the licensed platform package and the license checks of this context do not cover it
  ([013](../013-execution-sandbox/spec.md)).
- The self-host stack that the platform package starts carries the coding agent's services
  ([016](../016-coding-agent/contracts/clients-and-self-hosting.md), section 4): the workspaces'
  volume of the sandbox (phase 2a) and, since phase 2b (2026-12-19), the egress proxy of coding
  sessions, a service `coding-egress` that runs Core's API image on a network of its own with the
  volumes `coding_egress` (its sockets, read-only for the sandbox), `coding_egress_control` (its
  control socket for Core, mounted by the API alone beside it, since 016 T059) and
  `coding_egress_ca` (the CA that it creates). Network for sessions is off until the operator
  turns it on in `.env`; the launcher writes no CA and no setting for it. On an upgraded stack the
  launcher's reconciliation adds the new service, volumes and network, but not the sandbox's and the
  API's new mounts (016 research E45). Since 016 T058 the proxy also reads the operator's private
  origins (`CODING_EGRESS_PRIVATE_ORIGINS`, which the API reads too) and the file of the operator's
  CA for them (`CODING_EGRESS_PRIVATE_CA_FILE`); both are empty by default, and the file, and any
  internal name that public resolvers do not know (`extra_hosts`), go in the operator's own compose
  override, never in a shipped file.
  Since phase 2c (the same day) the stack also has the git proxy of coding sessions, a service
  `coding-git` that runs Core's API image on a network of its own (`coding_git_network`) with the
  volumes `coding_git` (the sessions' git sockets, read-only for the sandbox) and
  `coding_git_control` (its control socket, mounted by the API alone). Git for sessions is off
  until the operator registers a GitHub App, mounts its key and client secret into the API and
  turns git on in `.env`; no shipped file mounts those files (016 research D61), and an upgraded
  stack needs the API's and the sandbox's new mounts by hand, as for phase 2b. Since 016 T072 the
  git proxy's environment list also names the operator's git host (`CODING_GIT_GITHUB_URL`, which
  the API reads too, github.com when empty) and, for a GitHub Enterprise Server, its networks and
  CA file (`CODING_GIT_GITHUB_NETWORKS`, `CODING_GIT_GITHUB_CA_FILE`); all three are empty by
  default, and the CA file's mount and any internal name (`extra_hosts`) go in the operator's own
  compose override, never in a shipped file.
  Since 016 T047 the owner's network credentials add one setting, `CODING_EGRESS_CREDENTIALS` (the
  most that an owner may store, 0 by default, which turns them off), which only the API reads and
  which the `.env` examples list; no service, volume, network or mount of the stack changes, since
  Core hands a credential to the egress proxy over the control socket that already exists.
  Since 016 T083 the egress proxy's cache of anonymous downloads adds one more,
  `CODING_EGRESS_CACHE_MB` (its size in whole megabytes from 0 to 4,096, 0 by default, which keeps
  nothing), which only the proxy reads, which the `.env` examples list and which every compose
  file passes on in the proxy's environment; no service, volume, network or mount changes, since
  the cache is in the proxy's memory.
  None of this is licensed separately; the license checks of this context are unchanged.
