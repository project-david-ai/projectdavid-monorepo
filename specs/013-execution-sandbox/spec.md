# Feature Specification: Execution sandbox (Code Interpreter isolation)

**Feature Branch**: `013-execution-sandbox`

**Created**: 2026-12-14

**Status**: Implemented. gVisor is the default runtime and the sandbox image ships it; the runtimes
that do not separate tenants (`none`, `firejail`) run generated code only behind an explicit
acknowledgement meant for local development; every runtime starts from the hardened limits. All six
gaps of this context are closed (GAP-20 to GAP-25). The deployer's upgrade steps and the rollback are
in [migration-plan.md](migration-plan.md).

**Input**: The draft story "Code Interpreter: hardened multi-tenant execution sandbox", proposed
by the project's maintainer (gVisor preferred, Kata Containers and Firecracker as alternatives),
and the DevOps direction that goes with it: the agent runtime on AWS uses Firecracker microVMs for
short-lived agents (up to 8 hours) and virtual machines for long-lived ones (up to 14 days). This
context is the layer that keeps model-written code, which runs inside either, away from the other
tenants, the host and the platform's credentials. See [architecture-note.md](architecture-note.md).
The first version of this work kept the default and left four gaps open by decision; the
maintainer then decided that the optimal hardened sandbox is the default and that no gap stays
open, which is what this specification describes.

The Code Interpreter runs Python that a model wrote for a tenant, who may never have read it. The
code acts on the operating system directly, so none of the service-layer checks of the other
contexts applies to what it does; only the sandbox stands between it and another tenant. This
context specifies that sandbox: the sandbox service under `apps/core/src/api/sandbox/` and the
isolation runtime seam in `apps/core/src/api/sandbox/services/isolation/`. Its rules are the
invariants `INV-SBX-01` to `INV-SBX-09` and the process invariant `PI-14` in
[contracts/invariants.md](contracts/invariants.md), proved by `tests/invariants/test_sandbox.py`
(offline, in every CI run) and by the probes against the real runtimes in
`apps/core/tests/sandbox_isolation` (CI workflow `sandbox-isolation`). Where the code does not
keep a rule the rule still stands, and the shortfall is a registered gap; none is open.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Generated code cannot reach other tenants, the host or the platform's credentials (Priority: P1)

A tenant's agent runs code that a model wrote. Whatever that code does, it sees none of the
platform's credentials, none of another tenant's files and nothing of the host. A runtime says
what it guarantees and never claims more.

**Why this priority**: a cross-tenant read from the one component that runs arbitrary code is the
worst failure the platform has.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k
"allowlist or filtered_environment or mounts or privilege or disjoint or share_no or claims or
separates or hides"`; for a real runtime, `cd apps/core && python -m pytest
tests/sandbox_isolation` with `runsc` installed.

**Acceptance Scenarios**:

1. **Given** a sandbox service whose environment holds credentials, **When** generated code lists
   its environment, **Then** none of the service's names or values is there, under every runtime
   and in the environment of `runsc` itself (INV-SBX-01).
2. **Given** the gVisor runtime, **When** its specification is built, **Then** the code gets a
   read-only skeleton root, read-only interpreter files, memory-backed scratch space and its own
   workspace as the only writable host path, no capability, no new privilege, no network, and
   operator mounts of the service or of other tenants are refused (INV-SBX-03).
3. **Given** two executions of different owners, or of different runs, **When** both write,
   **Then** they share no writable path: workspaces are per hashed owner and per run, scratch space
   is private memory (INV-SBX-04).
4. **Given** every runtime that an operator can select without an acknowledgement, **When** its
   declaration is read, **Then** it separates tenants and hides the host; the Firejail and `none`
   runtimes, which do not, are refused unless the operator sets the acknowledgement, and then they
   log that they are unsafe when the service starts and for every execution (INV-SBX-04; GAP-22
   and GAP-23 closed).
5. **Given** a new installation set up with the platform tooling, **When** it starts, **Then**
   `SANDBOX_RUNTIME=gvisor` is selected, no acknowledgement is present, and the sandbox image
   contains the pinned `runsc` (INV-SBX-09; GAP-21 closed).

---

### User Story 2 - A runaway execution is stopped and leaves nothing behind (Priority: P1)

An execution that prints without end, never finishes, allocates memory, fills the disk, forks or
leaves a hostile directory tree is stopped, the client is told in fixed words, and the host keeps
no process, workspace or runtime state of it.

**Why this priority**: the service is shared; one tenant's loop must not take the others down, and
a workspace that cannot be removed holds the next tenant's data hostage until a sweeper looks.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k
"cap or wall or watchdog or charged or hostile or sweepers or drain or killed or leaves_nothing"`.

**Acceptance Scenarios**:

1. **Given** a limit, **When** an execution passes it (output, wall time, memory, workspace size),
   **Then** the sandbox is killed with everything it started and the client receives the fixed
   message of that limit; the wall limit holds while the code keeps printing (INV-SBX-06).
2. **Given** the processes of one sandbox that map the same memory, **When** the watchdog charges
   memory, **Then** each page is counted once, so a sandbox within its limit is not killed
   (INV-SBX-06).
3. **Given** a workspace with directories that have no permission bits, links into another tenant's
   workspace and a tree deeper than the interpreter's recursion limit, **When** the execution ends,
   the sweeper runs or the account is erased, **Then** the tree is removed completely, nothing it
   links to is touched, and a removal that fails is reported and found again later, never swallowed
   (INV-SBX-07).
4. **Given** any way an execution can end (finished, failed, stopped by a limit, the client left,
   cancelled, could not start, refused by an unavailable sandbox), **When** the handler returns,
   **Then** the launched process and its group are gone, the runtime's state is cleaned once, the
   one-off workspace is removed (a run's workspace is kept for the run), only regular files are
   uploaded and as the owner, the client was told in fixed words and its socket is closed (PI-14).

---

### User Story 3 - The operator chooses and checks the runtime, and a broken sandbox refuses work (Priority: P2)

An operator selects the runtime with `SANDBOX_RUNTIME` (`gvisor`, the default, or `none` and
`firejail` behind the acknowledgement) and sets limits with `SANDBOX_LIMIT_*`. A configuration the
sandbox cannot honour, or a runtime that cannot start here, makes the service refuse executions in
fixed words; it never falls back to something weaker.

**Why this priority**: an isolation setting that silently degrades is worse than none, because the
operator believes it holds.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k "chosen or unknown
or cannot_start or ready or malformed or firejail or refuses or default"`; `python -m
sandbox.cli.doctor` on a candidate host.

**Acceptance Scenarios**:

1. **Given** `SANDBOX_RUNTIME` unset or blank, **When** the sandbox starts, **Then** the runtime is
   gVisor, whatever `DISABLE_FIREJAIL` says and whatever the operating system is; an explicit name
   always wins (INV-SBX-02).
2. **Given** `SANDBOX_RUNTIME=none` or `firejail` without the acknowledgement
   `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE=generated-code-can-reach-the-host-and-other-tenants`
   (exactly that sentence; `true`, `1` and `DISABLE_FIREJAIL` do not count), **When** the service
   starts, **Then** it is recorded as failed and every execution is refused in fixed words, none
   starts (INV-SBX-02; GAP-21 to GAP-23 closed).
3. **Given** an unknown runtime name or a malformed limit, **When** the service starts, **Then** it
   is recorded as failed and every execution is refused, none starts (INV-SBX-02, INV-SBX-05).
4. **Given** a host that cannot run gVisor, or a Firejail that rejects the launch options or is
   missing, **When** the service starts, **Then** the runtime is unavailable and executions are
   refused instead of run unsandboxed, and `python -m sandbox.cli.doctor` says what is missing
   (INV-SBX-02, INV-SBX-08; GAP-20 closed).
5. **Given** a limit that the selected runtime cannot enforce itself, **When** the service starts,
   **Then** the startup log names it (INV-SBX-05).
6. **Given** the retired `DISABLE_FIREJAIL=true` in an existing configuration, **When** the service
   starts, **Then** the log says that the setting no longer selects a runtime for generated code,
   and gVisor is used (INV-SBX-02).

---

### User Story 4 - The protocol and the programs keep working, and the default is the hardened runtime (Priority: P2)

The WebSocket protocol, the artifact upload flow and the programs tenants run are unchanged. With
no new configuration the service now runs generated code in gVisor with the hardened limits; the
upgrade path and the rollback are written down for the deployer.

**Why this priority**: the default is the platform's real exposure; the isolation that a deployer
has to ask for is isolation that most deployments do not get.

**Independent Test**: `python tools/sandbox-bench/bench.py all --only compat` (28 programs on each
runtime); `cd tests/invariants && python -m pytest test_sandbox.py -k "default or chosen or limited"`.

**Acceptance Scenarios**:

1. **Given** `SANDBOX_RUNTIME` and `SANDBOX_LIMIT_*` unset, **When** an execution runs, **Then**
   gVisor runs it with the hardened limits (INV-SBX-02, INV-SBX-05; GAP-21 and GAP-24 closed).
2. **Given** the hardened runtime, **When** the 28 programs of the compatibility set run, **Then**
   all give the same result as on `none` (measured, [benchmarks.md](benchmarks.md)).
3. **Given** a deployer who upgrades, **When** they read [migration-plan.md](migration-plan.md),
   **Then** it says what the host and the image must provide, what the doctor checks, what a refused
   configuration looks like, and how to go back (GAP-21).

---

### User Story 5 - The cost and the placement of the sandbox are known (Priority: P3)

The maintainer can read what the hardened runtime costs (labelled measured or estimated), how a
deployment moves to it, and where the sandbox sits relative to the AWS agent runtimes.

**Why this priority**: the story asks for a commercially sustainable design and a migration
strategy, not only a mechanism.

**Independent Test**: read [cost-model.md](cost-model.md), [migration-plan.md](migration-plan.md)
and [architecture-note.md](architecture-note.md); no code runs.

**Acceptance Scenarios**:

1. **Given** the cost model, **When** it quotes a figure, **Then** it says whether it was measured
   here, published by a vendor, or estimated from both.
2. **Given** the upgrade guide, **When** a deployer needs to go back, **Then** the rollback is
   written down, and what was measured is kept apart from what is inferred.

### Edge Cases

- A background process that detaches from the program and outlives it survives the end of an
  execution under `none`; Firejail holds the execution until its idle timeout and then kills the
  group; under gVisor nothing survives, because the sandbox is torn down. PI-14 promises the kill
  for a process that still runs. This is a measured limitation of `none`
  ([threat-model.md](threat-model.md)), not a gap, and `none` runs only behind the acknowledgement.
- The computer shell (`shell_session.py`) has its own Firejail wrapper and still reads
  `DISABLE_FIREJAIL`; it is outside this seam and a different surface (a follow-up, listed in the
  threat model). The generated configuration therefore still carries `DISABLE_FIREJAIL=true`, with
  a comment that says it is for the computer shell only; the Code Interpreter ignores it.
- Memory is polled every half second: a spike shorter than that is not seen. The address-space limit
  inside the sandbox bounds such a spike, and an operator with a delegated cgroup can add a hard
  limit (`SANDBOX_GVISOR_CGROUPS=true`).
- A virtualenv's interpreter prefix may live under `/home` or `/opt`; it is checked without the
  rule that refuses paths below the forbidden roots, which applies to operator-supplied paths.
- gVisor needs a Linux host. Rootless operation on a host that restricts unprivileged user
  namespaces (Ubuntu 24.04 does by default) needs one sysctl, which the doctor reports. A host that
  cannot run gVisor at all refuses executions; it does not fall back, and the rollback is
  [migration-plan.md](migration-plan.md).
- Output of exactly the cap is delivered; the first byte past it stops the stream.
- A limit that a runtime cannot enforce is reported, not hidden: `none` enforces wall time and
  output in the service and memory and workspace size in the watchdog, and is the only runtime that
  leaves CPU time, file size, open files, processes and `/tmp` size to the operating system.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (credentials): Generated code MUST receive an allowlisted environment and never the
  environment of the service, and `runsc` MUST start with an environment of its own. Invariant:
  INV-SBX-01.
- **FR-002** (selection): The runtime MUST be chosen by configuration and the default MUST be gVisor;
  an explicit name MUST win; a runtime that does not separate tenants and hide the host MUST be
  refused unless the operator states the exact acknowledgement; a runtime or limit that cannot be
  honoured MUST refuse executions and never fall back. Invariant: INV-SBX-02 (GAP-21 closed).
- **FR-003** (closed sandbox): The gVisor sandbox MUST mount only a read-only skeleton, read-only
  interpreter files, private scratch memory and the execution's workspace, hold no capability and no
  network, and refuse operator mounts that expose the service or other tenants. Invariant:
  INV-SBX-03.
- **FR-004** (separation): No writable path may be shared by two executions, the code MUST NOT see
  the host's files, processes or the service's environment in any runtime an operator can select
  without the acknowledgement, and a runtime MUST declare exactly what it guarantees. Invariant:
  INV-SBX-04 (GAP-22, GAP-23 closed).
- **FR-005** (limits): Nine limits (wall time, CPU time, memory, processes, file size, open files,
  scratch space, workspace size, output) MUST be explicit, hardened by default for every runtime,
  strictly parsed, and a limit a runtime cannot enforce MUST be reported. Invariants: INV-SBX-05
  (GAP-24 closed), INV-SBX-06.
- **FR-006** (disposal): A workspace MUST be disposed of completely whatever the code left in it,
  by the handler, the sweepers and the erasure drain alike. Invariant: INV-SBX-07.
- **FR-007** (Firejail): The Firejail runtime MUST start only with options the installed Firejail
  accepts and MUST be unavailable otherwise. Invariant: INV-SBX-08 (GAP-20 closed).
- **FR-008** (generated configuration): The configuration the platform generates MUST select an
  isolating runtime, the sandbox image MUST contain it, and every compose file that starts the
  sandbox MUST give its container exactly the privileges that were measured to be enough for it
  (no AppArmor profile of Docker's and no seccomp filter, which each stop the runtime; nothing
  wider than that). The repository MUST ship the AppArmor profile that lets the runtime create user
  namespaces on a host that restricts them, for the binary the image installs and nothing else.
  Invariant: INV-SBX-09 (GAP-21 closed).
- **FR-009** (lifecycle): One execution is one disposable sandbox, ended the same way whichever way
  it ended. Invariant: PI-14.
- **FR-010** (compatibility): The WebSocket protocol, the upload flow and the file infrastructure
  MUST be unchanged, and the programs of the compatibility set MUST give the same results. Proved
  by the benchmark harness, not by an invariant (a measurement, not a rule that code can keep or
  break in a unit test).
- **FR-011** (upgrade path): The change of default MUST be explainable and reversible: the upgrade
  guide states what a deployer must provide and check, a host that cannot run the runtime MUST
  refuse rather than run code unisolated, and the way back is a documented configuration switch or
  an image pin. The doctor MUST say which setting of the container or the host stops the runtime
  when it is not ready, and `--debug` MUST show the runtime's own error lines. Proved by INV-SBX-02
  and INV-SBX-09 (the refusal and the generated configuration), the unit tests of the doctor, and
  written in [migration-plan.md](migration-plan.md).

### Key Entities *(include if feature involves data)*

- **ExecutionSandbox** (aggregate): one disposable sandbox for one execution, started by an
  isolation runtime, ended by the handler.
- **SandboxWorkspace** (aggregate): the one host directory an execution may write, per hashed owner
  and per run, disposed of by the handler, the sweepers and the drain.
- **IsolationPolicy** (aggregate): the runtime that is selected and the limits that apply to it.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All ten invariants of the context (`INV-SBX-01` to `INV-SBX-09`, `PI-14`) are proved by
  at least one test (66 test functions, 130 cases, none an expected failure); checked by
  `test_registry.py`.
- **SC-002**: All 98 required sandbox mutants are killed, as an unprivileged user as in CI; checked
  by `python mutation/run_kill_list.py --context sandbox`.
- **SC-003**: GAP-20 (medium), GAP-21 (critical), GAP-22 (high), GAP-23 (high), GAP-24 (medium) and
  GAP-25 (medium) are closed with regression tests and required mutants; no gap of the context is
  open and none is encoded as a strict expected failure.
- **SC-004**: The 28 programs of the compatibility set give the same result under the hardened
  runtime as without it (measured here, [benchmarks.md](benchmarks.md)).
- **SC-005**: The probes against the real runtimes (`apps/core/tests/sandbox_isolation`) agree
  with the flags each runtime declares (`test_the_declared_flags_agree_with_the_probes_that_still_fail`):
  gVisor passes every isolation probe, and the probes that the unsafe runtimes still fail are
  expected failures that document what `none` and Firejail do not guard.
- **SC-006**: The CI job `image` builds the sandbox image from the repository, loads the
  repository's AppArmor profile for runsc on a host that restricts user namespaces, starts the image
  as the generated configuration does, and requires the start-up check to report gVisor ready and
  not unsafe, the gVisor probes to pass inside the container, and the start-up check to fail and say
  so when the profile is taken away (no fallback). It also prints which container and host settings
  gVisor starts under, with runsc's own error lines for those it does not (measured on a
  GitHub-hosted Ubuntu 24.04 runner, see [migration-plan.md](migration-plan.md)).

## Assumptions

- The hardened runtime is gVisor on the `systrap` platform, chosen over Kata Containers and
  Firecracker for the reasons in [research.md](research.md). Kata and Firecracker need `/dev/kvm`,
  which neither the benchmark machine nor the CI runner offers, so they were evaluated from
  documentation only.
- The production deployment's current setting (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`) was not
  inspected for this work. The configuration that the platform generated before this change set
  `DISABLE_FIREJAIL=true`, which selected `none`; if production uses it, generated code ran there
  with the privileges of the service, and the upgrade changes that behaviour (gVisor, or a refusal
  where the host cannot run it).
- The AWS facts in [architecture-note.md](architecture-note.md) were read from the AWS
  documentation on 2026-12-14; nothing was run on AWS.
- Other bounded contexts reach this one through the sandbox service's WebSocket protocol:
  [005-run-execution](../005-run-execution/spec.md) (a run's code interpreter tool, PI-14),
  [002-identity-access](../002-identity-access/spec.md) (erasure drains the workspaces),
  [008-knowledge](../008-knowledge/spec.md) (artifacts are uploaded as files),
  [009-tool-integration](../009-tool-integration/spec.md) (the sandbox has no network, which is
  not the outbound policy of principle VI) and
  [011-distribution-licensing](../011-distribution-licensing/spec.md) (the gVisor binary is pinned
  in the image).
- Recovery of a lost worker ([014](../014-agent-harness/spec.md)) never runs generated code again:
  the Action of a code interpreter call that was open is closed as an unknown outcome, so no
  execution of this context is repeated (INV-HRN-09).
- The signer of the computer ticket refuses to sign when its secret is not configured; it no
  longer falls back to a default that the source published ([015](../015-execution-authority/spec.md),
  INV-AUT-07, GAP-35). The sandbox's isolation and Core's admission are unchanged. The sandbox
  token route (`POST /v1/tools/sandbox/authorize`), which nothing in this repository calls, is kept
  and bounded: the token carries the owner, its issue and expiry (sixty seconds apart) and its
  type, admission admits it for running code for its owner and nothing else, and a read-only key
  cannot ask for one (INV-AUT-12). Whether it should be removed or bound to an Assistant's
  declaration is the maintainer's decision (015 research, M2).
