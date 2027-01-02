# Feature Specification: Execution sandbox (Code Interpreter and computer shell isolation)

**Feature Branch**: `013-execution-sandbox`

**Created**: 2026-12-14

**Status**: Implemented. gVisor is the default runtime and the sandbox image ships it; the runtimes
that do not separate tenants (`none`, `firejail`) run generated code only behind an explicit
acknowledgement meant for local development; every runtime starts from the hardened limits. The
computer shell runs in the same runtime as generated code, and the sandbox container holds only the
settings that the sandbox reads and shares a network with the API alone. All registered gaps of
this context are closed (GAP-20 to GAP-25, GAP-48, GAP-49, GAP-101, GAP-131, GAP-200 to GAP-207, GAP-236, GAP-237, GAP-252, GAP-255 and GAP-278). A second reading of
the code (2026-12-26, `dev` at e0e16e4) found further work, now built as FR-017 to FR-019 and
INV-SBX-12 to INV-SBX-16, and the sandbox's own key and the viewer's relay as FR-020, FR-021, INV-SBX-17
and INV-SBX-18. Since 2026-12-29 the model reads a bounded part of an output (FR-022), the service takes a
bounded share of its host (FR-023; memory and CPUs by default since 2026-12-30) and what a computer shell
left behind is removed (FR-006). The known
shortfalls left are under Edge Cases, with their tasks in [tasks.md](tasks.md), Phase 3. The deployer's upgrade steps and the rollback are in
[migration-plan.md](migration-plan.md).

**Input**: The draft story "Code Interpreter: hardened multi-tenant execution sandbox", proposed
by the project's maintainer (gVisor preferred, Kata Containers and Firecracker as alternatives),
and the DevOps direction that goes with it: the agent runtime on AWS uses Firecracker microVMs for
short-lived agents (up to 8 hours) and virtual machines for long-lived ones (up to 14 days). This
context is the layer that keeps model-written code, which runs inside either, away from the other
tenants, the host and the platform's credentials. See [architecture-note.md](architecture-note.md).
The first version of this work kept the default and left four gaps open by decision; the
maintainer then decided that the optimal hardened sandbox is the default and that no gap stays
open, which is what this specification describes. On 2026-12-18 the maintainer extended the
context to the computer shell, which still ran outside the runtime with the service's
environment, and to the sandbox container, which shared the stack's network and its whole
configuration file (GAP-48, GAP-49).

The Code Interpreter runs Python that a model wrote for a tenant, who may never have read it. The
code acts on the operating system directly, so none of the service-layer checks of the other
contexts applies to what it does; only the sandbox stands between it and another tenant. This
context specifies that sandbox: the sandbox service under `apps/core/src/api/sandbox/`, the
isolation runtime seam in `apps/core/src/api/sandbox/services/isolation/`, the computer shell that
the same service starts, and the container that the compose files start the service in. Its rules
are the invariants `INV-SBX-01` to `INV-SBX-20` and the process invariant `PI-14` in
[contracts/invariants.md](contracts/invariants.md), proved by `tests/invariants/test_sandbox.py`
(offline, in every CI run), by the probes against the real runtimes in
`apps/core/tests/sandbox_isolation` and by the container boundary check on a real Docker engine
(CI workflow `sandbox-isolation`). Where the code does not
keep a rule the rule still stands, and the shortfall is a registered gap or, until it is registered,
a task; no registered gap is open.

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
2. **Given** programs of one sandbox that hold memory of their own or share it, **When** the watchdog
   charges memory, **Then** each page is counted once, however many processes of the runtime show it
   and also when none does: a sandbox within its limit is not killed, and one past it is (INV-SBX-06).
3. **Given** a workspace with directories that have no permission bits, links into another tenant's
   workspace and a tree deeper than the interpreter's recursion limit, **When** the execution ends,
   the sweeper runs or the account is erased, **Then** the tree is removed completely, nothing it
   links to is touched, and a removal that fails is reported and found again later, never swallowed
   (INV-SBX-07). The directory of a computer shell that ended with its server, by a crash or a restart,
   goes the same way ten minutes after its last change (INV-SBX-07).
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
   starts, **Then** the log says that the setting no longer chooses anything, for generated code or
   for the computer shell, and gVisor is used (INV-SBX-02).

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

---

### User Story 6 - The computer shell is as contained as generated code, and the sandbox container reaches only the API (Priority: P1)

A tenant's agent drives a shell through the computer tool. The commands come from a model and act
on the operating system directly, as generated code does, so the shell gets the same sandbox: it
sees none of the platform's credentials, no other tenant and nothing of the host, and it has no
network. The container that the sandbox service runs in holds only the settings that the service
reads, and the only other service it can reach is the API.

**Why this priority**: a shell with the service's environment and the stack's network reaches the
database, the cache, the vector store and the file share with credentials in hand; that is the
cross-tenant failure of User Story 1 by another door.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox.py -k "computer_shell
or gvisor_shell or no_way_to_root or settings_that_the_sandbox_reads or no_way_out or privileges"`;
for a real runtime, `cd apps/core && python -m pytest tests/sandbox_isolation/test_computer_shell.py`
with `runsc` installed; for a real Docker engine, `python
tests/sandbox_isolation/container_boundary.py environment` and `... network` in `apps/core`.

**Acceptance Scenarios**:

1. **Given** a computer shell session, **When** it starts, **Then** `bash` runs in the configured
   runtime (gVisor by default), in the closed sandbox of FR-003 with a workspace of its own, with
   the allowlisted environment of FR-001 and no network (INV-SBX-10; GAP-48 closed).
2. **Given** a request for an elevated shell, a refused configuration or a runtime that failed its
   start-up check, **When** a session starts, **Then** it is refused in fixed words and no shell
   starts, under any runtime (INV-SBX-10).
3. **Given** a session that ends (the shell exits, the client leaves, the idle timer fires or the
   output cap is reached), **When** it is cleaned up, **Then** the shell and everything it started
   are gone and its workspace is removed (INV-SBX-10).
4. **Given** the sandbox image, **When** its user runs a command, **Then** it has no way to root:
   no `sudo`, no sudoers rule, no setuid or setgid file and no network tool, and the service runs
   as the unprivileged user (INV-SBX-10; GAP-207 closed).
5. **Given** a compose file that the platform ships, **When** it starts the sandbox, **Then** the
   container gets only the names that the sandbox service reads, `SANDBOX_SERVICE_KEY` being the
   one credential among them (INV-SBX-17), never the whole configuration file; it joins only a network that the API
   alone shares, which is internal and whose bridge has no gateway address on the host; it
   publishes no port, adds no device and drops every capability but the four of the image's
   supervisor (INV-SBX-11, INV-SBX-09; GAP-49 closed).
6. **Given** a real Docker engine, **When** the boundary check runs with canary values for every
   credential of the configuration file, **Then** only the sandbox's credential arrives, and from
   the sandbox container nothing answers but its own network: not the stack's services, not a port
   they publish, not a service of the host and not the internet, while the same targets answer
   from the stack's own network (INV-SBX-11; CI job `image`).

### Edge Cases

- A background process that detaches from the program and outlives it survives the end of an
  execution under `none`; Firejail holds the execution until the wall-time limit and then kills the
  group; under gVisor nothing survives, because the sandbox is torn down. PI-14 promises the kill
  for a process that still runs. This is a measured limitation of `none`
  ([threat-model.md](threat-model.md)), not a gap, and `none` runs only behind the acknowledgement.
- The computer shell (`shell_session.py`) runs through the same seam as generated code
  (INV-SBX-10), so `DISABLE_FIREJAIL` chooses nothing anywhere and the generated configuration no
  longer carries it. The shell has no network: commands that download (`pip install`, `curl`) fail
  in it. The egress allow-list of [016-coding-agent](../016-coding-agent/spec.md) (phase 2b,
  2026-12-19) serves coding sessions only; giving it to the shell is T028.
  Elevated shells are refused; nothing in the image can become root.
- The commands of a shell reach `bash` on its standard input, one at a time, with no terminal. A
  command that reads its input gets end of file, a syntax error ends the command and not the
  shell, and the directory and the variables carry over to the next command.
- The isolated gateway mode of the sandbox's network needs Docker Engine 28.0 or later. The CI
  boundary check shows it on the runner's engine; a deployer on an older engine upgrades Docker
  first ([migration-plan.md](migration-plan.md)).
- The development compose file used to publish the sandbox's port so that a browser could watch
  the computer shell directly (`SHELL_SERVER_EXTERNAL_URL`). The sandbox publishes no port now; a
  viewer connects to the API, which relays it (FR-021).
- Memory is polled every half second, in every sandbox and whatever else is measured: a spike shorter than that is
  not seen. The address-space limit inside the sandbox bounds such a spike (a coding session has none, because
  Node.js reserves more than a session may hold), and an operator with a delegated cgroup can add a hard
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

The cases below were reverse engineered from `dev` at e0e16e4 on 2026-12-26. Each is behaviour as
built; where it falls short of a requirement or of the constitution, the task that closes it is
named ([tasks.md](tasks.md), Phase 3).

- **The limits of a computer shell.** Each command ends at the wall-time limit; the output limit
  counts from each command on, what background processes print afterwards included; an idle timer
  of 300 s, which every command and every harvest request starts again, also ends the session
  (INV-SBX-14).
- **A client that stops reading** delays neither a limit nor the end of the sandbox: every message
  is waited for a bounded time, and a shell whose client does not take one within 10 s ends
  (INV-SBX-14).
- **A shell whose server stopped.** A crash or a restart of the sandbox service leaves a shell's directory
  on the host. The service looks for such directories when it starts and then every minute, and removes one
  that has not changed for ten minutes, twice the time after which an idle shell ends. It does so only
  while no shell, socket, task or other process runs but those of coding sessions, whose sandboxes mount
  no such directory: a busy service keeps what was left until it is idle for a moment, and an erasure of
  the account removes it in any case (INV-SBX-07, INV-SBX-12). The log gives how many were removed and how
  many could not be, never a path.
- **Silence and long lines.** There is no limit on silence but the wall-time limit, and a line of
  output arrives whole, up to 128 KiB in one message (INV-SBX-14).
- **The code that runs is the code that was sent.** The handler takes away a Markdown fence around
  it and adds the standard imports above it (after a docstring and `from __future__` imports). A
  program that does not parse as sent may lose an indentation common to all of it, and typographic
  quotes outside a literal become plain ones, only if it then parses. A single expression is no
  longer wrapped in `print()`: the program prints what it prints (FR-017), and where it prints
  nothing the model is told to use `print`.
- **What a harvest or an upload returns.** Only regular files at the top of the workspace, at most
  100 of them, and of a computer shell only files of at most 50 MiB. Every other file, and every
  failed upload, is named to the client with its reason before the workspace is removed; a shell
  uploads four at a time (INV-SBX-15).
- **Erasure and other tenants.** The drain answers 409 while the drained account has an execution, a
  shell, a task or a sandbox process of its own, or something runs whose owner is not known; Core's
  erasure of the account then stays pending and is retried. Another owner's work, viewers included,
  does not postpone it. A helper process of the service that belongs to no owner (the `runsc delete`
  that ends an execution) can answer one try with 409, and the next try passes (FR-018).
- **How many at once.** One owner runs at most 8 programs and holds at most 4 computer shells at a
  time, and no program of a Run starts while the owner's saved run workspaces hold 10 GiB; the
  answer at a bound is fixed words, and another owner is served meanwhile (FR-019; coding sessions
  and workspaces have bounds of their own, 016). What an execution may cost in money is an
  application policy outside this context.
- **Released images.** Release builds were configured without gVisor (`INSTALL_GVISOR=false`) from
  c4ca317 (2026-12-16) until 1f9fd12 (2026-12-17); the suite now fails when a workflow names
  either build argument of the image (FR-014, T054).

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
  strictly parsed, and a limit a runtime cannot enforce MUST be reported. Memory MUST be charged by what
  the sandbox really holds. A limit MUST end an execution and each shell command whatever its client
  does, and the output limit of a shell MUST count background output too. Invariants: INV-SBX-05
  (GAP-24 closed), INV-SBX-06 (GAP-101 and GAP-131 closed), INV-SBX-14 (GAP-202 to GAP-204 closed).
- **FR-006** (disposal): A workspace MUST be disposed of completely whatever the code left in it,
  by the handler, the sweepers and the erasure drain alike. The sweepers wait while a process that
  may hold a workspace runs; the processes of live coding sessions, whose sandboxes mount only
  coding workspaces, do not make them wait (spec 016, T053). The directory of a computer shell that
  ended with its server MUST be removed once it has not changed for ten minutes, twice the time after
  which a shell that nobody uses ends (built 2026-12-29, T058). Invariant: INV-SBX-07 (GAP-252 closed).
- **FR-007** (Firejail): The Firejail runtime MUST start only with options the installed Firejail
  accepts and MUST be unavailable otherwise. Invariant: INV-SBX-08 (GAP-20 closed).
- **FR-008** (generated configuration): The configuration the platform generates MUST select an
  isolating runtime, the sandbox image MUST contain it, and every compose file that starts the
  sandbox MUST give its container exactly the privileges that were measured to be enough for it
  (no AppArmor profile of Docker's and no seccomp filter, which each stop the runtime; nothing
  wider than that). The repository MUST ship the AppArmor profile that lets the runtime create user
  namespaces on a host that restricts them, for the binary the image installs and nothing else.
  An upgrade MUST take a container with the privileges that an earlier release gave it to these, its capabilities, devices and
  security options together. Where they are an operator's own, or Docker Compose cannot replace a list, it MUST drop
  nothing and say so: a part of them stops the service.
  Invariant: INV-SBX-09 (GAP-21 and GAP-278 closed).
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
- **FR-012** (computer shell): The computer shell MUST run in the runtime that runs generated code,
  with the same allowlisted environment, closed sandbox, network policy and disposal; an elevated
  shell, a refused configuration or a runtime that failed its check MUST refuse the session, and the
  image MUST give its user no way to root: it holds no `sudo` or sudoers rule, no setuid or setgid
  file, no file capability and no network tool that nothing uses. Firejail, whose package installs
  it setuid root, is installed only by a build that asks for it (`INSTALL_FIREJAIL=true`), for the
  unsafe runtime of local development. Invariant: INV-SBX-10 (GAP-48 and GAP-207 closed).
- **FR-013** (container boundary): Every compose file that starts the sandbox MUST give its
  container only the settings that the sandbox service reads, never a whole configuration file, and
  a network that only the API shares, with no route out and no gateway address of the host's on
  its bridge; the container MUST publish no port. The suite MUST find every compose file and every
  generator of one in the repository by itself, and a file that its checks do not read MUST NOT
  define the sandbox service or its network, run its image or put another service than the API on
  that network. A deployment that keeps a compose file of its own MUST be given the change, read-only
  checks, the rollback and the credentials to rotate by the migration plan (constitution v1.7.0).
  Since constitution v3.0.0 the container's one way out is the coding sessions' egress proxy: its
  sockets, mounted read-only from a volume that only the proxy and the sandbox mount, through which
  only HTTPS downloads from public addresses pass (016, INV-COD-14), and since v5.0.0 downloads from
  an origin that the operator listed with its own private networks, at addresses inside those
  networks only (016, INV-COD-15). Since v6.0.0 the proxy may add to a download the one credential
  that the session's owner stored for the exact host of its tunnel; the container never holds,
  mounts or is told it (016, INV-COD-30). Since v4.0.0 its second way
  out is the git proxy's sockets, mounted read-only from a volume that only the git proxy and the
  sandbox mount, through which only each session's git traffic with its own repository passes
  (016, INV-COD-19), on the operator's git host, which since 016 T072 may also be a GHE.com
  subdomain or a GitHub Enterprise Server (016, INV-COD-26).
  Invariants: INV-SBX-11, INV-SBX-09 (GAP-49 closed).
- **FR-014** (released images): A released sandbox image MUST hold the pinned gVisor runtime: the
  image installs it by default, its build fails when the installed `runsc` is not the pinned release,
  and no release build passes an argument that leaves it out. Invariant: INV-SBX-09 (the default of
  the Dockerfile and what the workflows pass, T054). From `dev` at e0e16e4 (1f9fd12, 06da249).
- **FR-015** (computer session and harvest): A computer shell session MUST end, with everything it
  started and its workspace, when the client leaves, the shell exits, a limit stops it or 300 s pass
  without a command or a harvest request. A harvest, asked for by the client or made at the end of
  the session, MUST upload the regular files of at most 50 MiB at the top of the workspace, at most
  100 of them, as the owner's files and announce each to the room with a signed link that lives ten
  minutes, and MUST name every other file with its reason (INV-SBX-15, GAP-205 closed). The names go to the
  client alone: the service's log says that an upload failed, in which session and by what class of failure
  (INV-RUN-11, GAP-251 closed). Reverse engineered from `dev` at e0e16e4.
- **FR-016** (admission and artifacts): The sandbox service MUST admit a socket only on Core's answer
  for the signed token that it carries, MUST store a generated file only through Core's internal
  artifact routes and as the owner that Core named, and Core MUST refuse both for an account under
  erasure. Reverse engineered from `dev` at e0e16e4 ([data-model.md](data-model.md), "Admission and
  artifacts"); proved by INV-AUT-12 ([015](../015-execution-authority/spec.md)) and the Core unit
  tests `test_sandbox_account_ownership.py` and `test_generated_artifact_registration.py`.
- **FR-017** (the program as sent): The program that runs MUST be the program that was sent: apart
  from a Markdown fence around it and the standard imports added above it, the service MUST NOT
  rewrite it. A program that does not parse as sent may be repaired (a common indentation,
  typographic quotes) only if it then parses. Invariant: INV-SBX-13 (GAP-201 closed).
- **FR-018** (drain and other owners): The drain of one account MUST wait for that account's own
  work only, and end or wait out that work before it removes the account's files (constitution,
  principle II); another owner's sessions MUST NOT postpone it. Nothing starts for the account once
  its drain began, its viewers are closed, and a socket that was admitted but sends no code is
  closed after 30 seconds. Invariant: INV-SBX-12 (GAP-200 closed).
- **FR-019** (bounds per owner): The service MUST bound, for each owner, the programs running at
  once, the computer shells open at once and the disk of the saved run workspaces, each with a
  default that an operator may replace, and MUST serve another owner while one is at a bound.
  Invariant: INV-SBX-16 (GAP-206 closed).
- **FR-020** (the service's credential): The sandbox service MUST need no credential of the
  platform but a key of its own, which the API accepts on its internal sandbox routes and nowhere
  else; the compose files that the platform ships MUST hand the container that key and no
  administrator's key, and a deployment that still passes the administrator's key MUST keep
  working (constitution, principle IX). Invariant: INV-SBX-17 (GAP-236 closed).
- **FR-021** (watching a shell): A browser MUST be able to watch a computer shell through the API,
  with a viewer's ticket for that room, without reaching the sandbox and without sending it
  anything; one owner holds a bounded number of viewers. Invariant: INV-SBX-18 (GAP-237 closed).
- **FR-022** (what the model reads, 2026-12-29): The model MUST read a bounded part of one
  execution's output, however much the program or command wrote: 30,000 characters, the start and
  the end of a longer output with the middle left out and counted, so that one call cannot fill the
  context window, and the bill for it. The client's stream is not clipped. Invariant: INV-SBX-19.
- **FR-023** (bounds of the service, 2026-12-29, 2026-12-30): What the sandbox service takes of the
  host for its runs together MUST be bounded, whatever their own limits: every shipped compose file
  gives its container a cap on processes (8,192), on memory and on CPUs, half the CPU weight of
  another service and the first place before the kernel's out-of-memory killer, so that the data
  stores and the API keep working when the host runs short. The right memory and CPU caps depend on
  the host: the platform's start MUST work them out from the machine (half of its memory, three
  quarters of its CPUs) where the deployment sets none, a value that the operator sets MUST stay,
  and `0` takes a cap away. Where memory runs out, at the cap or on the host, runs MUST end and not
  the service, the run that holds the most of its own limit first; and a service that ended MUST be
  started again however often it ends. Invariant: INV-SBX-20 (GAP-255 closed).

### Key Entities *(include if feature involves data)*

- **ExecutionSandbox** (aggregate): one disposable sandbox for one execution or one computer shell
  session, started by an isolation runtime, ended by the handler or the session.
- **SandboxWorkspace** (aggregate): the one host directory an execution may write, per hashed owner
  and per run, disposed of by the handler, the sweepers and the drain.
- **IsolationPolicy** (aggregate): the runtime that is selected, the limits that apply to it, and
  the boundary of the sandbox container (the settings it holds and the network it joins).

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All twenty-one invariants of the context (`INV-SBX-01` to `INV-SBX-20`, `PI-14`) are
  proved by at least one test (122 test functions, 205 cases: 119 functions in `test_sandbox.py` and 3
  in `test_coding_agent.py`; none an expected failure); checked by `test_registry.py`.
- **SC-002**: All 219 required sandbox mutants are killed, as an unprivileged user as in CI; checked
  by `python mutation/run_kill_list.py --context sandbox` (CI runs the kill list nightly).
- **SC-003**: GAP-20 (medium), GAP-21 (critical), GAP-22 (high), GAP-23 (high), GAP-24 (medium),
  GAP-25 (medium), GAP-48 (critical), GAP-49 (high), GAP-101 (high), GAP-131 (high), GAP-236 (medium), GAP-237 (low), GAP-252 (medium), GAP-255 (medium), GAP-278 (medium) and GAP-200 to
  GAP-207 (GAP-200 and GAP-201 high, the others medium) are closed with regression tests and
  required mutants; no registered gap of the context is open and none is encoded as a strict
  expected failure.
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
  GitHub-hosted Ubuntu 24.04 runner, see [migration-plan.md](migration-plan.md)). Before those
  steps it runs the container boundary check for the development compose file and for the one that
  the platform package starts: only the sandbox's credential arrives, and only the sandbox's own
  network answers.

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
- The sandbox container holds one credential, `SANDBOX_SERVICE_KEY`, which opens the API's
  internal sandbox routes and nothing else (INV-SBX-17). A deployment whose own compose file
  passes `ADMIN_API_KEY` keeps working and holds that key until its operator replaces it
  ([migration-plan.md](migration-plan.md), section 13).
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
  INV-AUT-07, GAP-35). The sandbox's isolation was unchanged. The standalone sandbox token route
  (`POST /v1/tools/sandbox/authorize`) was removed on 2026-12-29 (015, T051): code runs under a
  Run, and admission takes no token that names a user and no Run (INV-AUT-12).
