# Feature Specification: Execution sandbox (Code Interpreter isolation)

**Feature Branch**: `013-execution-sandbox`

**Created**: 2026-12-14

**Status**: Implemented behind configuration: the default is unchanged and nothing replaces
production. Two gaps are closed (GAP-20, GAP-25) and four are open by decision (GAP-21 to
GAP-24, see [migration-plan.md](migration-plan.md)).

**Input**: The draft story "Code Interpreter: hardened multi-tenant execution sandbox", proposed
by the project's maintainer (gVisor preferred, Kata Containers and Firecracker as alternatives),
and the DevOps direction that goes with it: the agent runtime on AWS uses Firecracker microVMs for
short-lived agents (up to 8 hours) and virtual machines for long-lived ones (up to 14 days). This
context is the layer that keeps model-written code, which runs inside either, away from the other
tenants, the host and the platform's credentials. See [architecture-note.md](architecture-note.md).

The Code Interpreter runs Python that a model wrote for a tenant, who may never have read it. The
code acts on the operating system directly, so none of the service-layer checks of the other
contexts applies to what it does; only the sandbox stands between it and another tenant. This
context specifies that sandbox: the sandbox service under `apps/core/src/api/sandbox/` and the
isolation runtime seam in `apps/core/src/api/sandbox/services/isolation/`. Its rules are the
invariants `INV-SBX-01` to `INV-SBX-09` and the process invariant `PI-14` in
[contracts/invariants.md](contracts/invariants.md), proved by `tests/invariants/test_sandbox.py`
(offline, in every CI run) and by the probes against the real runtimes in
`apps/core/tests/sandbox_isolation` (CI workflow `sandbox-isolation`). Where the code does not
keep a rule the rule still stands, and the shortfall is a registered gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Generated code cannot reach other tenants, the host or the platform's credentials (Priority: P1)

A tenant's agent runs code that a model wrote. Whatever that code does, it sees none of the
platform's credentials, none of another tenant's files and, under the hardened runtime, nothing of
the host. A runtime says what it guarantees and never claims more.

**Why this priority**: a cross-tenant read from the one component that runs arbitrary code is the
worst failure the platform has.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k
"allowlist or filtered_environment or mounts or privilege or disjoint or share_no or claims"`; for
a real runtime, `cd apps/core && python -m pytest tests/sandbox_isolation` with `runsc` installed.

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
4. **Given** the Firejail or `none` runtime, **When** the service starts, **Then** the runtime
   declares that it does not separate tenants or hide the host and the startup log says so; the
   probes that show it are strict expected failures (INV-SBX-04; GAP-22, GAP-23 open).
5. **Given** a new installation set up with the platform tooling, **When** it starts, **Then** an
   isolating runtime is selected (INV-SBX-09; GAP-21 open: the generated configuration still
   selects `none`).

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

An operator selects the runtime with `SANDBOX_RUNTIME` (`none`, `firejail` or `gvisor`) and sets
limits with `SANDBOX_LIMIT_*`. A configuration the sandbox cannot honour, or a runtime that cannot
start here, makes the service refuse executions in fixed words; it never falls back to something
weaker.

**Why this priority**: an isolation setting that silently degrades is worse than none, because the
operator believes it holds.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k "chosen or unknown
or cannot_start or ready or malformed or firejail"`; `python -m
sandbox.cli.doctor --runtime gvisor` on a candidate host.

**Acceptance Scenarios**:

1. **Given** `SANDBOX_RUNTIME` unset, **When** the sandbox starts, **Then** the legacy rule applies
   (`DISABLE_FIREJAIL=true` or Windows selects `none`, otherwise Firejail), and an explicit name
   always wins (INV-SBX-02).
2. **Given** an unknown runtime name or a malformed limit, **When** the service starts, **Then** it
   is recorded as failed and every execution is refused, none starts (INV-SBX-02, INV-SBX-05).
3. **Given** a Firejail that rejects the launch options, or is missing, **When** the service starts,
   **Then** the runtime is unavailable and executions are refused instead of run unsandboxed
   (INV-SBX-08; GAP-20 closed).
4. **Given** a limit that the selected runtime cannot enforce itself, **When** the service starts,
   **Then** the startup log names it (INV-SBX-05).

---

### User Story 4 - Existing programs and interfaces keep working, and the default does not change (Priority: P2)

The WebSocket protocol, the artifact upload flow and the programs tenants run are unchanged. With
no new configuration the service behaves as before; the hardened runtime is opt-in.

**Why this priority**: the story forbids replacing production before acceptance.

**Independent Test**: `python tools/sandbox-bench/bench.py all --only compat` (28 programs on each
runtime); `cd tests/invariants && python -m pytest test_sandbox.py -k "legacy or chosen"`.

**Acceptance Scenarios**:

1. **Given** `SANDBOX_RUNTIME` and `SANDBOX_LIMIT_*` unset, **When** an execution runs, **Then** the
   selection and the limits (none) are those of before this work (INV-SBX-02; GAP-24 records that
   the legacy runtimes are unlimited).
2. **Given** the hardened runtime, **When** the 28 programs of the compatibility set run, **Then**
   all give the same result as on `none` (measured, [benchmarks.md](benchmarks.md)).

---

### User Story 5 - The cost and the placement of the sandbox are known before it is adopted (Priority: P3)

The maintainer can read what the hardened runtime costs (labelled measured or estimated), how the
platform moves to it step by step, and where the sandbox sits relative to the AWS agent runtimes.

**Why this priority**: the story asks for a commercially sustainable design and a migration
strategy, not only a mechanism.

**Independent Test**: read [cost-model.md](cost-model.md), [migration-plan.md](migration-plan.md)
and [architecture-note.md](architecture-note.md); no code runs.

**Acceptance Scenarios**:

1. **Given** the cost model, **When** it quotes a figure, **Then** it says whether it was measured
   here, published by a vendor, or estimated from both.
2. **Given** the migration plan, **When** the default is to be flipped, **Then** the acceptance
   criteria and the rollback are written down (GAP-21).

### Edge Cases

- A background process that detaches from the program and outlives it survives the end of an
  execution under `none`; Firejail holds the execution until its idle timeout and then kills the
  group; under gVisor nothing survives, because the sandbox is torn down. PI-14 promises the kill
  for a process that still runs. This is a measured limitation of `none`
  ([threat-model.md](threat-model.md)), not a gap.
- The computer shell (`shell_session.py`) has its own Firejail wrapper and still reads
  `DISABLE_FIREJAIL`; it is outside this seam (a follow-up, listed in the threat model).
- Memory is polled every half second: a spike shorter than that is not seen. The address-space limit
  inside the sandbox bounds such a spike, and an operator with a delegated cgroup can add a hard
  limit (`SANDBOX_GVISOR_CGROUPS=true`).
- A virtualenv's interpreter prefix may live under `/home` or `/opt`; it is checked without the
  rule that refuses paths below the forbidden roots, which applies to operator-supplied paths.
- gVisor needs a Linux host. Rootless operation on a host that restricts unprivileged user
  namespaces (Ubuntu 24.04 does by default) needs one sysctl; the doctor reports it.
- Output of exactly the cap is delivered; the first byte past it stops the stream.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (credentials): Generated code MUST receive an allowlisted environment and never the
  environment of the service, and `runsc` MUST start with an environment of its own. Invariant:
  INV-SBX-01.
- **FR-002** (selection): The runtime MUST be chosen by configuration, an explicit name MUST win,
  and a runtime or limit that cannot be honoured MUST refuse executions and never fall back.
  Invariant: INV-SBX-02.
- **FR-003** (closed sandbox): The gVisor sandbox MUST mount only a read-only skeleton, read-only
  interpreter files, private scratch memory and the execution's workspace, hold no capability and no
  network, and refuse operator mounts that expose the service or other tenants. Invariant:
  INV-SBX-03.
- **FR-004** (separation): No writable path may be shared by two executions, the code MUST NOT see
  the host's files, processes or the service's environment under the hardened runtime, and a
  runtime MUST declare exactly what it guarantees. Invariant: INV-SBX-04 (GAP-22, GAP-23 open).
- **FR-005** (limits): Nine limits (wall time, CPU time, memory, processes, file size, open files,
  scratch space, workspace size, output) MUST be explicit, hardened by default where the runtime is,
  strictly parsed, and a limit a runtime cannot enforce MUST be reported. Invariants: INV-SBX-05
  (GAP-24 open), INV-SBX-06.
- **FR-006** (disposal): A workspace MUST be disposed of completely whatever the code left in it,
  by the handler, the sweepers and the erasure drain alike. Invariant: INV-SBX-07.
- **FR-007** (Firejail): The Firejail runtime MUST start only with options the installed Firejail
  accepts and MUST be unavailable otherwise. Invariant: INV-SBX-08 (GAP-20 closed).
- **FR-008** (generated configuration): The configuration the platform generates MUST select an
  isolating runtime. Invariant: INV-SBX-09 (GAP-21 open).
- **FR-009** (lifecycle): One execution is one disposable sandbox, ended the same way whichever way
  it ended. Invariant: PI-14.
- **FR-010** (compatibility): The WebSocket protocol, the upload flow and the file infrastructure
  MUST be unchanged, and the programs of the compatibility set MUST give the same results. Proved
  by the benchmark harness, not by an invariant (a measurement, not a rule that code can keep or
  break in a unit test).
- **FR-011** (no replacement): The default behaviour MUST NOT change before the acceptance
  criteria of the migration plan are met. Proved by INV-SBX-02 (the selection table) and recorded
  by GAP-21 to GAP-24.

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
  at least one test (56 test functions, 89 cases of which 4 are the strict expected failures of the
  open gaps); checked by `test_registry.py`.
- **SC-002**: All 77 required sandbox mutants are killed, as an unprivileged user as in CI; checked
  by `python mutation/run_kill_list.py --context sandbox`.
- **SC-003**: GAP-20 (medium) and GAP-25 (medium) are closed with regression tests and required
  mutants; GAP-21 (critical), GAP-22 (high), GAP-23 (high) and GAP-24 (medium) are registered and
  encoded as strict expected failures, so that closing one forces the catalogue to change.
- **SC-004**: The 28 programs of the compatibility set give the same result under the hardened
  runtime as without it (measured here, [benchmarks.md](benchmarks.md)).
- **SC-005**: The probes against the real runtimes (`apps/core/tests/sandbox_isolation`) agree
  with the flags each runtime declares (`test_the_declared_flags_agree_with_the_probes_that_still_fail`).

## Assumptions

- The hardened runtime is gVisor on the `systrap` platform, chosen over Kata Containers and
  Firecracker for the reasons in [research.md](research.md). Kata and Firecracker need `/dev/kvm`,
  which neither the benchmark machine nor the CI runner offers, so they were evaluated from
  documentation only.
- The production deployment's current setting (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`) was not
  inspected for this work. The generated configuration selects `none` (GAP-21); if production uses
  it, generated code runs there with the privileges of the service.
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
