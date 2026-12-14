# Threat model: Code Interpreter execution

Scope: the code that a model writes for a tenant and the sandbox service that runs it
([spec.md](spec.md)). It states what the platform assumes about that code, which boundaries it
relies on, which threats were considered, which control answers each, and what is **not** covered.
It describes controls, not ways around them: where a runtime is open, the gap says which control is
missing and the probes in `apps/core/tests/sandbox_isolation` demonstrate it in a test environment.
The statuses come from those probes and from the invariants; where a status was not tested it says
so.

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
2. **The sandbox service to the generated code**: the boundary this context exists for.
3. The generated code to the other tenants' workspaces: a directory convention under `none` and
   Firejail, a mount boundary under gVisor.
4. The sandbox container to its host and network: the code reaches it only through whatever the
   runtime lets through.

## Threats and controls

Status per runtime, from the invariants and the real-runtime probes: closed, **open** (a registered
gap) or not tested.

| # | Threat | Control | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| T1 | The code reads the service's credentials from its own environment | allowlisted environment; `runsc` gets its own | closed | closed | closed | INV-SBX-01 |
| T2 | The code reads credentials from the service's other processes or files | a separate process table and filesystem | **open** | closed (processes) | closed | INV-SBX-04; GAP-23 |
| T3 | One tenant reads or changes another tenant's workspace or shared scratch space | per-owner private mounts and private scratch memory | **open** | **open** | closed | INV-SBX-04; GAP-22 |
| T4 | The code reads the host's files | a skeleton root with only the interpreter, read-only | **open** | **open** | closed | INV-SBX-03, INV-SBX-04; GAP-23 |
| T5 | The code reaches local services or the network, including the cloud metadata service | no network inside the sandbox (`--net=none`, no network namespace sharing, `runsc --network=none`) | **open** | closed | closed | INV-SBX-03, INV-SBX-08; GAP-21 |
| T6 | The code gains privileges (capabilities, mounts, setuid) | no capabilities, no new privileges, seccomp | **open** | closed | closed | INV-SBX-03, INV-SBX-08 |
| T7 | An operator misconfiguration exposes the service or tenants to the guest | refusal of read-only mounts of the forbidden roots and below | n/a | n/a | closed | INV-SBX-03 |
| T8 | A configuration typo silently removes isolation or a limit | strict parsing, fail closed, start-up check, no fallback | closed | closed | closed | INV-SBX-02, INV-SBX-05, INV-SBX-08 |
| T9 | The platform's own tooling generates an unisolated configuration | selection of an isolating runtime in generated files | **open** | n/a | n/a | INV-SBX-09; GAP-21 |
| T10 | The code exhausts CPU, memory, processes, disk or output | nine limits, a host watchdog, a stream cap | **open** (no default limits) | **open** (no default limits) | closed (hardened defaults) | INV-SBX-05, INV-SBX-06; GAP-24 |
| T11 | The code leaves processes, files or runtime state after it ends | one ending for every outcome, kill of the process group, disposal | partial (a detached process survives, R4) | partial (held until the idle timeout, then killed) | closed | PI-14, INV-SBX-07 |
| T12 | The code leaves a tree that cannot be removed (permissions, links, depth) so data stays after erasure or fills the disk | non-recursive descriptor-based removal in the handler, the sweepers and the drain | closed | closed | closed | INV-SBX-07; GAP-25 closed |
| T13 | A link in the workspace is uploaded or measured as the tenant's file | regular, non-link files only; links are never followed | closed | closed | closed | PI-14, INV-SBX-06 |
| T14 | A failure message tells the client or the model about the host, a path or a credential | fixed words for every outcome | closed | closed | closed | PI-14 |
| T15 | The Firejail wrapper cannot start the code, so operators switch it off | the real option list run at start-up; refusal when rejected | n/a | closed | n/a | INV-SBX-08; GAP-20 closed |
| T16 | Another tenant's artifact is published or an artifact is published as another owner | uploads use the owner id the service was given, regular files only | closed | closed | closed | PI-14 |

## Not covered, and residual risks

- **R1 Soft limits.** Memory and workspace size are polled every half second; a spike shorter than
  that is not seen. Inside gVisor an address-space limit bounds such spikes; an optional cgroup
  backstop (`SANDBOX_GVISOR_CGROUPS=true`) is implemented but was not exercised in CI.
- **R2 Runtime and kernel vulnerabilities.** A flaw in gVisor, Firejail or the host kernel is
  outside this model. gVisor narrows the host's attack surface compared with a shared kernel, which
  is the reason it was chosen; a microVM (Kata, Firecracker) narrows it further at the price of
  KVM ([research.md](research.md) D2).
- **R3 Host configuration.** Rootless gVisor needs unprivileged user namespaces; some hosts restrict
  them (the doctor reports it). Docker's own AppArmor or SELinux profile was not exercised.
- **R4 A detached process under `none`.** A background process that detaches from the program
  survives the end of an execution under `none` (measured). Firejail holds the execution until its
  idle timeout and then kills the group; gVisor tears everything down. The remedy is to stop using
  `none` outside development; adding a kill after the leader is reaped would race with pid reuse
  (D11).
- **R5 The legacy runtimes remain selectable** and share one uid and the host's filesystem view
  (GAP-22, GAP-23); they have no default limits (GAP-24).
- **R6 The computer shell** (`shell_session.py`) is a separate way to run commands with its own
  Firejail wrapper that still reads `DISABLE_FIREJAIL`. It is outside this seam and is listed as
  follow-up T019. Its network filter was read from configuration only and not tested; it is the
  subject of a separate note to the maintainer and is not catalogued here.
- **R7 The agent runtime around the sandbox.** Code that runs inside an AgentCore microVM can reach
  the execution role's credentials and, on instances, share a filesystem with other agents
  ([architecture-note.md](architecture-note.md)). The sandbox layer is what keeps model-written
  code from using that reach; it is not replaced by the microVM.
- **R8 Side channels** (timing, shared caches) between tenants on one host are not addressed.
- **R9 The regex blocklist** in the handler is not a control (D10).
- **R10 Rate and abuse.** How many executions a tenant may start, and what they may cost, is an
  application-level policy outside this context.
- **Unverified here:** what the production sandbox container runs today; Docker profile
  interactions; aarch64.
