# Threat model: Code Interpreter execution and the computer shell

Scope: the code that a model writes for a tenant, the commands that a model sends to the computer
shell, the sandbox service that runs both and the container it runs in ([spec.md](spec.md)). It states what the platform assumes about that code, which boundaries it
relies on, which threats were considered, which control answers each, and what is **not** covered.
It describes controls, not ways around them: where a runtime lacks a control, the probes in
`apps/core/tests/sandbox_isolation` demonstrate it in a test environment, and the registered gap
(now closed) records how the platform answers it. The statuses come from those probes and from the
invariants; where a status was not tested it says so.

## Assumptions

- The code is **untrusted**, whoever asked for it. A tenant can write it, a model can write it, and
  text the model read (a web page, a file, a tool result) can steer it. It is run for one tenant
  and must not be able to hurt another.
- The sandbox service is **trusted** but holds credentials (the key it uses to upload artifacts and
  the secrets it authenticates with), so the code must not read them.
- The host's kernel and the isolation runtime are trusted to be correct; a vulnerability in either
  is outside what this context can prevent (see R2).
- The network between the tenant and Core is protected by the other contexts and is not part of
  this model.

## Assets

| Asset | Why it matters |
|---|---|
| Other tenants' workspaces and artifacts | conversations' files, generated reports, uploaded data |
| The service's credentials | an artifact upload key, shared secrets, anything in the service's environment |
| The host and its neighbours | other containers, the cloud metadata service and the role behind it, local services |
| Availability of the shared service | one tenant's loop must not stop the others |
| The integrity of what the runtime executes | the interpreter and its libraries are shared by every execution |

## Trust boundaries

1. Client to Core to the sandbox service (WebSocket): authenticated and owner-scoped by the other
   contexts; this context receives an owner id and a run id it did not choose.
2. **The sandbox service to the generated code and to the computer shell's commands**: the boundary
   this context exists for. Both go through the same runtime (INV-SBX-10).
3. The generated code to the other tenants' workspaces: a directory convention under `none` and
   Firejail (runtimes that run only behind the acknowledgement), a mount boundary under gVisor.
4. The sandbox container to its host and network: the code reaches it only through whatever the
   runtime lets through. The container is the second wall: it joins only a network that the API
   shares, with no route out and no gateway address of the host's on its bridge, and holds only
   the settings that the service reads (INV-SBX-11).

## Threats and controls

Status per runtime, from the invariants and the real-runtime probes: closed (the runtime provides the
control), mitigated (reduced, not removed), **not provided** (the runtime lacks it) or not tested. `none` and Firejail lack several
controls by design; the platform's answer is that they do not run generated code unless the
operator states the acknowledgement (INV-SBX-02), which closed GAP-21 to GAP-24, so a **not
provided** cell is a property of a development runtime and no longer a registered shortfall.

| # | Threat | Control | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| T1 | The code reads the service's credentials from its own environment | allowlisted environment; `runsc` gets its own | closed | closed | closed | INV-SBX-01 |
| T2 | The code reads credentials from the service's other processes or files | a separate process table and filesystem | **not provided** | closed (processes) | closed | INV-SBX-04; GAP-23 closed |
| T3 | One tenant reads or changes another tenant's workspace or shared scratch space | per-owner private mounts and private scratch memory | **not provided** | **not provided** | closed | INV-SBX-04; GAP-22 closed |
| T4 | The code reads the host's files | a skeleton root with only the interpreter, read-only | **not provided** | **not provided** | closed | INV-SBX-03, INV-SBX-04; GAP-23 closed |
| T5 | The code reaches local services or the network, including the cloud metadata service | no network inside the sandbox (`--net=none`, no network namespace sharing, `runsc --network=none`) | **not provided** | closed | closed | INV-SBX-03, INV-SBX-08; GAP-21 closed |
| T6 | The code gains privileges (capabilities, mounts, setuid) | no capabilities, no new privileges, seccomp | **not provided** | closed | closed | INV-SBX-03, INV-SBX-08 |
| T7 | An operator misconfiguration exposes the service or tenants to the guest | refusal of read-only mounts of the forbidden roots and below | n/a | n/a | closed | INV-SBX-03 |
| T8 | A configuration typo silently removes isolation or a limit | strict parsing, fail closed, start-up check, no fallback | closed | closed | closed | INV-SBX-02, INV-SBX-05, INV-SBX-08 |
| T9 | The platform's own tooling generates an unisolated configuration | selection of an isolating runtime in every generated file, the runtime in the image, the privileges of the compose files checked | n/a | n/a | closed | INV-SBX-09; GAP-21 closed |
| T10 | The code exhausts CPU, memory, processes, disk or output | nine limits with hardened defaults for every runtime, a host watchdog, a stream cap | partial (wall time, output, memory and workspace; the other five are named at start-up as not enforced) | closed (all but the size of `/tmp`, named at start-up) | closed | INV-SBX-05, INV-SBX-06; GAP-24, GAP-101, GAP-131 closed |
| T11 | The code leaves processes, files or runtime state after it ends | one ending for every outcome, kill of the process group, disposal | partial (a detached process survives, R4) | partial (held until the idle timeout, then killed) | closed | PI-14, INV-SBX-07 |
| T12 | The code leaves a tree that cannot be removed (permissions, links, depth) so data stays after erasure or fills the disk | non-recursive descriptor-based removal in the handler, the sweepers and the drain; what a shell left when its server stopped is swept as well | closed | closed | closed | INV-SBX-07; GAP-25, GAP-252 closed |
| T13 | A link in the workspace is uploaded or measured as the tenant's file | regular, non-link files only; links are never followed | closed | closed | closed | PI-14, INV-SBX-06 |
| T14 | A failure message tells the client or the model about the host, a path or a credential | fixed words for every outcome | closed | closed | closed | PI-14 |
| T15 | The Firejail wrapper cannot start the code, so operators switch it off | the real option list run at start-up; refusal when rejected | n/a | closed | n/a | INV-SBX-08; GAP-20 closed |
| T16 | Another tenant's artifact is published or an artifact is published as another owner | uploads use the owner id the service was given, regular files only | closed | closed | closed | PI-14 |
| T17 | An operator selects a runtime that does not isolate, by mistake or by copying an old file (`DISABLE_FIREJAIL=true`, `SANDBOX_RUNTIME=none`) | refusal unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds its full sentence; the retired switch chooses nothing; `UNSAFE SANDBOX` in the log at start-up and for every execution | closed | closed | n/a | INV-SBX-02, INV-SBX-04; GAP-21 to GAP-23 closed |
| T18 | The image carries no runtime, or one that nothing checked | the pinned `runsc` release is installed by default and its SHA-512 is checked before it is unpacked; the start-up check refuses executions when it is missing | n/a | n/a | closed | INV-SBX-09, INV-SBX-02 |
| T19 | The container's or the host's settings stop gVisor, so a new installation refuses every execution (availability; isolation is not weakened, there is no fallback) | the compose files set what was measured to start it (`apparmor:unconfined`, `seccomp:unconfined`); the repository ships the AppArmor profile that lets runsc create user namespaces on a restricting host; the doctor names the setting that applies and `--debug` shows runsc's own error lines; the real-image job runs the start-up check under those settings and expects a refusal without the profile | n/a | n/a | closed | INV-SBX-09, INV-SBX-02; R3 |
| T20 | The computer shell's commands read the service's credentials, another tenant's files or the host, or reach the network | the shell runs in the configured runtime with the allowlisted environment, the closed specification, the limits and no network; an elevated shell, a refused configuration or a runtime that failed its check refuses the session; the shell and its workspace are disposed of however the session ends | partial (the environment only) | partial (all but other tenants' workspaces) | closed | INV-SBX-10; GAP-48 closed; the shell probes |
| T21 | A process in the sandbox container itself (an unsafe runtime, or code that escaped a sandbox) reads the deployment's secrets or reaches the database, the cache, the vector store, the file share, the host or the internet | the container gets only the names that the service reads, with one credential; it joins only `sandbox_network`, which the API alone shares, which is internal and whose bridge has no address on the host; it publishes no port and adds no capability or device | closed | closed | closed | INV-SBX-11, INV-SBX-09; GAP-49 closed; the boundary check of the CI job `image` |
| T22 | The sandbox's user becomes root inside the container | no `sudo`, no sudoers rule; the service and every shell run as `sandboxuser` | closed | closed | closed | INV-SBX-10 |
| T23 | The controls of T21 never arrive: a compose file added to the repository later, or a deployment that keeps a compose file of its own, still hands the sandbox container the whole configuration file and the stack's network after an upgrade | the suite finds every compose file and generator of the repository by itself and holds each to INV-SBX-11; for a deployment's own file, the migration plan's override file, read-only checks and rollback, and the rule that the boundary is in place there only once those checks pass (constitution v1.7.0) | closed; by hand in a deployment's own file | closed; by hand in a deployment's own file | closed; by hand in a deployment's own file | INV-SBX-11 (M-SBX11-10 to M-SBX11-12); [migration-plan.md](migration-plan.md) section 9; R15 |
| T24 | Runs that together hold more memory, CPU or processes than the host has starve the data stores and the API, or the kernel kills one of them | caps on processes, memory and CPUs, a smaller CPU weight and first place before the out-of-memory killer for the sandbox service; at the memory cap the run that holds the most of its limit ends, and not the service; a deployment's own compose file needs the settings ([migration-plan](migration-plan.md) section 14) | mitigated | mitigated | mitigated | INV-SBX-20; [research](research.md) D18 |

## Not covered, and residual risks

- **R1 Soft limits.** Memory and workspace size are polled every half second, the size of a coding session's
  workspace every five seconds; a spike shorter than that is not seen. Inside gVisor an address-space limit
  bounds such spikes, except in a coding session, which has none; an optional cgroup
  backstop (`SANDBOX_GVISOR_CGROUPS=true`) is implemented but was not exercised in CI.
- **R2 Runtime and kernel vulnerabilities.** A flaw in gVisor, Firejail or the host kernel is
  outside this model. gVisor narrows the host's attack surface compared with a shared kernel, which
  is the reason it was chosen; a microVM (Kata, Firecracker) narrows it further at the price of
  KVM ([research.md](research.md) D2).
- **R3 Host configuration.** Rootless gVisor needs unprivileged user namespaces and the mounts that
  runsc makes. On an Ubuntu 24.04 runner, in the real image, Docker's default AppArmor profile denied
  the mounts, Docker's default seccomp filter refused the namespace, and the host's restriction on
  user namespaces (the default `1`) refused it to an unconfined container; each stopped gVisor and
  every execution would have been refused. The compose files now set `apparmor:unconfined` and
  `seccomp:unconfined`, and the repository ships an AppArmor profile that lets runsc, and nothing
  else, create user namespaces on a restricting host ([migration-plan.md](migration-plan.md), section
  2.4); the doctor names each of the three settings when gVisor is not ready. SELinux hosts, rootless
  Docker and Docker Desktop were not exercised.
- **R12 The container around gVisor has fewer protections than Docker's defaults.** It runs without
  Docker's AppArmor profile and seccomp filter, which gVisor needs (measured); `SYS_ADMIN` and
  `/dev/fuse`, which only the computer shell's old Firejail call used, were dropped on 2026-12-18
  (T026). The service and runsc run as an unprivileged user, and the container reaches only the API
  (INV-SBX-11), so an escape from gVisor lands in a container with nothing but the sandbox's own
  settings and one neighbour. INV-SBX-09 pins the settings and forbids anything wider (privileged,
  host namespaces, the engine socket, another capability or a device). Every capability of
  Docker's is dropped but DAC_OVERRIDE, KILL, SETGID and SETUID, which the image's supervisor, the
  one process that runs as root, uses to run the service as its user (2026-12-27, measured);
  profiles derived from Docker's defaults in place of the two `unconfined` settings are T024.
- **R4 A detached process under `none`.** A background process that detaches from the program
  survives the end of an execution under `none` (measured). Firejail holds the execution until the
  wall-time limit and then kills the group; gVisor tears everything down. The remedy is to stop using
  `none` outside development; adding a kill after the leader is reaped would race with pid reuse
  (D11).
- **R5 The unsafe runtimes remain selectable behind the acknowledgement.** `none` and Firejail share
  one uid and the host's filesystem view, and `none` enforces only some limits. They run generated
  code only when the operator sets `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` to its full sentence, which
  no generated file contains, and they say so in the log at start-up and for every execution. An
  operator who sets it on a shared deployment accepts what the sentence says.
- **R11 The default changed.** An installation whose generated configuration selected `none` ran
  generated code with the privileges of the service until now; after the upgrade it runs gVisor, or
  refuses executions on a host that cannot run it ([migration-plan.md](migration-plan.md)). If such
  an installation served untrusted tenants, the credentials in the service's environment should be
  treated as exposed (T021).
- **R6 The computer shell has no network and no elevated mode.** Since 2026-12-18 it runs one
  `bash` per session through the runtime (INV-SBX-10; GAP-48 closed), and its own Firejail call,
  its network filter and `sudo` are gone. Commands that download fail until the coding agent's
  egress allow-list exists (T028), and a viewer watches through the API's relay, which asks the
  sandbox for the viewer's role only (INV-SBX-18). Under the unsafe runtimes the shell has what generated code has there
  (T20).
- **R13 What the sandbox's one credential opens.** `SANDBOX_SERVICE_KEY` opens the API's internal
  sandbox routes and no other (INV-SBX-17): a process that escaped gVisor in the container could
  admit a session for a signed token it holds, report coding events and store files as any owner it
  names, and nothing more. The code in the sandbox never sees the key (INV-SBX-01). A deployment
  whose own compose file passes `ADMIN_API_KEY` instead holds a key that opens every route until
  its operator replaces it; the doctor reports it.
- **R14 The network boundary depends on the engine.** The isolated gateway mode needs Docker Engine
  28.0 or later: with `internal: true` alone, a container still reached the host's own services
  through its bridge's address (measured on Docker Engine 29). The migration plan makes the engine
  version a prerequisite, and the boundary check shows the boundary on the CI runner's engine and
  on the measuring machine's; hosts that turn IPv6 on for new networks were not exercised (the mode
  is set for IPv6 too), nor were other network drivers or orchestrators than Compose.
- **R15 A control in a compose file does not travel with the image.** A release carries the
  repository's compose files, not the one that a deployment keeps: such a deployment keeps the stack's
  network and the whole configuration file in the sandbox container after the upgrade until its owner
  applies section 9.2 of the migration plan, and a tool that upgrades by image pins only, as the
  governed Core deployment does, never applies it. Until then T21 stays open there, although the
  shell itself moves into the runtime with the new image (T20). The checks of section 9.3 tell
  whether a deployment has the boundary, and the sandbox's doctor reports it from inside the
  container (T032); T031 would put the check into the upgrade.
- **R7 The agent runtime around the sandbox.** Code that runs inside an AgentCore microVM can reach
  the execution role's credentials and, on instances, share a filesystem with other agents
  ([architecture-note.md](architecture-note.md)). The sandbox layer is what keeps model-written
  code from using that reach; it is not replaced by the microVM.
- **R8 Side channels** (timing, shared caches) between tenants on one host are not addressed.
- **R9 The regex blocklist** in the handler is not a control (D10).
- **R10 Rate and abuse.** What one tenant holds at a time is bounded (programs, computer shells and
  saved run workspaces; INV-SBX-16). How many executions a tenant may start over time, and what they
  may cost, is an application-level policy outside this context, and the bounds are per tenant, not
  for the host as a whole.
- **Unverified here:** what the production sandbox container runs today and what its host allows
  (T021), and whether a deployment with a compose file of its own has the boundary of INV-SBX-11
  (T029); aarch64; SELinux hosts; rootless Docker; Docker Desktop; kernels and Docker versions other
  than the CI runner's.
