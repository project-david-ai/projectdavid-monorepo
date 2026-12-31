# Research: Execution sandbox

How each choice of [spec.md](spec.md) was made, what it was weighed against, and what was
measured versus read. Measured figures are in [benchmarks.md](benchmarks.md); every statement about
a product that was not run here is marked "documentation".

## Method

1. **Examine the implementation** that the story asks about: the sandbox service, its Firejail
   wrapper, the configuration the platform generates, the sweepers and the erasure drain (the
   files named in [plan.md](plan.md)). Each guard became a candidate invariant; each place that
   skipped one became a candidate gap.
2. **Run what exists.** Firejail 0.9.72, the version of the sandbox image's base distribution,
   was installed in a scratch environment and driven with the argument list the code built. gVisor
   `runsc` was run rootless in the same envelope as the platform's container.
3. **Write the threat model and the control inventory first** ([threat-model.md](threat-model.md),
   [control-inventory.md](control-inventory.md)), so that every control has a proof or a gap.
4. **Build the seam, then the runtimes**, with each rule written as an invariant before the code
   that keeps it.
5. **Prove** offline (`tests/invariants/test_sandbox.py`, with a real child process and a real
   handler but no `runsc`) and against the real runtimes (`apps/core/tests/sandbox_isolation`,
   probes that assert the isolated outcome and are documented expected failures for the two
   runtimes that are known not to give it, which are unsafe by declaration).
6. **Kill**: each enforced invariant has required mutants (98), run as an unprivileged user as CI
   does. Five mutants that survived or ran a test out of memory on the first run led to
   stronger tests (M-SBX03-14, M-SBX05-08, M-SBX06-03, M-SBX06-06 and M-PI14-08); when the gaps
   were closed, one more (M-SBX02-12) would have survived because the start-up check had recorded
   the failure, which led to a test of a configuration that was never checked.
7. **Decide with the maintainer.** The first version kept the default and left four gaps open by
   decision. The maintainer decided on 2026-12-14 that this made no sense and asked for the
   optimal gVisor sandbox as the default with every gap closed (D12).
8. **Extend to the computer shell and the container** (2026-12-18, the maintainer's request): the
   shell was registered as GAP-48 and the container's configuration and network as GAP-49, both
   closed in the same change (D14, D15). The shell probes ran against the three real runtimes, and
   the container's network against a real Docker engine, where `internal: true` alone turned out
   not to be enough (D15).
9. **Follow the control to the deployments** (2026-12-18, the maintainer asked why the rollout
   steps are not part of the compose files): a release does not bring a compose change to a
   deployment that keeps a compose file of its own, so the migration plan gives that deployment the
   change as an override file, and the suite finds every compose file of the repository by itself
   (D16; constitution v1.7.0). The context now has 125 required mutants.

## Decisions

### D1. One seam, three runtimes, chosen by configuration

- **Decision**: a `SandboxRuntime` interface (`launch`, `preflight`, declared guarantees) with
  `none`, `firejail` and `gvisor` behind it; `SANDBOX_RUNTIME` selects and gVisor is the default
  (D12). The first version applied the legacy rule (`DISABLE_FIREJAIL`) when the variable was
  unset; that rule is retired for the Code Interpreter.
- **Rationale**: the story asks that the existing interfaces survive. A seam keeps the WebSocket
  protocol and the handler's control flow as they are, lets the hardened runtime be measured and
  switched per deployment, makes the default flip a configuration change with a rollback, and is
  where a microVM runtime would plug in later.
- **Alternatives**: replace Firejail in place (a flag day, no rollback); a separate service for
  hardened execution (a new network hop and a second deployment before there is a measurement).

### D2. gVisor on the `systrap` platform is the first hardened runtime

| Option | Boundary | Needs `/dev/kvm` | Evidence in this work | Verdict |
|---|---|---|---|---|
| Plain container with a seccomp profile | shared host kernel | no | not evaluated | the baseline gVisor improves on, not an option |
| Firejail (as used) | shared host kernel, namespaces and seccomp, one uid | no | measured: 37 ms start, 28 of 28 programs; repaired launch; tenants and host visible (GAP-22, GAP-23) | not a multi-tenant boundary: development only, behind the acknowledgement (D12) |
| **gVisor `systrap`** | user-space kernel (the sentry) answers the code's system calls; a small set of host calls reaches the host | no | measured: 71 ms start, 28 of 28 programs, 2.4 times the CPU of the set, probes closed | **chosen** |
| gVisor `kvm` platform | the same sentry, running in a VM context | yes | not measurable here | revisit with D9 |
| Kata Containers | a guest kernel per sandbox in a lightweight VM (QEMU, Cloud Hypervisor or Firecracker) | yes | documentation only | second tier where KVM exists |
| Firecracker microVMs started by the platform | a guest kernel per sandbox, minimal device model | yes | documentation only; the AWS agent runtimes use it | second tier, see [architecture-note.md](architecture-note.md) |
| AgentCore Code Interpreter (managed) | an isolated microVM sandbox run by AWS | no | vendor documentation and price list only | a buy option for a later step; it moves execution and files out of the platform |
| Lambda MicroVMs (Firecracker, up to 8 hours) | an isolated microVM | no | vendor announcement only | as above |

- **Decision**: gVisor `systrap`, as the default runtime (it was first built as opt-in, D12).
- **Rationale**: the story prefers gVisor; it needs no `/dev/kvm`, so it runs in the container
  hosts the platform already has and on the CI runners that test it (the KVM options could not
  even be measured on the benchmark machine, which is itself a microVM); the compatibility set
  passes unchanged; the measured overhead is a fixed 62 ms per execution and about 2.4 times the CPU
  for library-heavy programs (benchmarks.md). `ptrace` was measured as well and is up to 20 times
  slower on call-heavy work, so it is a fallback for hosts where `systrap` cannot run.
- **Alternatives**: start with Kata or Firecracker (a stronger boundary, but every host needs KVM and
  a way to build and ship guest images, an infrastructure dependency the story asks to avoid).
- **Risk**: a gVisor sentry escape would reach the host with the privileges of the service user;
  the runtime runs rootless where the host allows it and holds no capability inside.

### D3. Fail closed, never fall back

- **Decision**: an unknown runtime name, an unsafe runtime that was not acknowledged, a malformed
  limit or a runtime whose start-up check fails is recorded as `failed`, and every execution is
  refused in fixed words; no execution starts on a weaker runtime. A handler that has no runtime at
  all, because the configuration was refused after the start-up check, refuses in the same words and
  leaves nothing on disk. (INV-SBX-02, INV-SBX-08)
- **Rationale**: the old Firejail argument list could not start any code, and the only installations
  that ran code were the ones that switched Firejail off. A sandbox that quietly degrades teaches
  operators to switch it off.
- **Alternatives**: log and fall back (rejected for that reason); crash the service (takes the
  Code Interpreter down for every tenant, while a refused execution is a visible, local failure).

### D4. An allowlist for the environment, not a denylist

- **Decision**: fifteen names and `LC_*` reach the code; for gVisor the guest gets its own small
  environment and `runsc` gets three variables. (INV-SBX-01)
- **Rationale**: a denylist fails the day a credential gets a new name. The contract is also kept
  as a second copy in the test so that widening the list fails a test and not only a review.

### D5. Limits: strict, hardened by default for every runtime, polled where it must be

- **Decision**: nine limits, `SANDBOX_LIMIT_*` overrides, `0` or `unlimited` to remove one on
  purpose, anything malformed is a configuration error. Every runtime starts from the same hardened
  defaults; the first version kept the legacy runtimes unlimited for parity, which was GAP-24, and
  a limit that a runtime cannot enforce is reported at start-up. Memory and workspace size are
  polled by a host-side watchdog. A gVisor sandbox is charged for what the file holds in which the
  runtime keeps its programs' memory, and for what its processes hold beside it; the processes of
  another runtime are charged by proportional share. (INV-SBX-05, INV-SBX-06)
- **Rationale**: a typo must not turn into an unlimited sandbox. gVisor has no aggregate memory cap
  inside the sentry and no disk quota for a bind mount, so those two are enforced from outside.
  Summing resident sizes charges a dozen processes several times for the same pages, which would kill
  sandboxes that are within their limit. Their proportional shares were charged first, and that was
  wrong as well: a page of the guest can stand in two of the processes or in none, so the sum lay below
  what the programs held or up to double of it (GAP-101). The file has each page once.
- **Alternatives**: a cgroup memory limit (needs a delegated cgroup, available as
  `SANDBOX_GVISOR_CGROUPS=true` but not assumed); `RLIMIT_AS` alone (counts reserved address space,
  which BLAS thread arenas inflate, so it is a multiple of the limit plus an allowance per CPU).

### D6. Disposal that hostile code cannot block

- **Decision**: remove a workspace with file-descriptor based, non-recursive `remove_tree`, which
  unlinks links, makes unreadable directories accessible first, reports failure and never raises.
  The handler, both sweepers and the erasure drain share it. (INV-SBX-07)
- **Rationale**: code controls the tree it leaves. `shutil.rmtree` fails on directories without
  permission bits, and recurses to the interpreter's limit on a deep tree; the old handler swallowed
  that error and left the files (GAP-25). Erasure must not depend on what the code did.

### D7. Repair Firejail, do not extend it

- **Decision**: `--net=none` instead of the bare `--net`, no `--env=PYTHONPATH`, the real argument
  list run once at start-up. (INV-SBX-08)
- **Rationale**: Firejail 0.9.72 rejects both old forms. It stays what it was: one uid and the
  host's filesystem view, not a tenant boundary (GAP-22, GAP-23), which is why it is development
  only and runs behind the acknowledgement (D12).

### D8. Two kinds of proof

- **Decision**: offline invariants with fakes where `runsc` would be (the specification, the
  command line, the environment are checked as data) plus real children for process handling, and a
  separate real-runtime suite for what only a real sandbox shows.
- **Rationale**: the invariant suite must run in every CI run in seconds, on any runner; whether
  another tenant's file is visible from inside gVisor can only be shown by running gVisor. The
  declared flags of each runtime are checked against the probes, so a runtime cannot claim a
  guarantee that a probe shows it lacks.

### D9. Where microVM and instance runtimes go

- **Decision**: no new infrastructure dependency in this change; the sandbox layer stays the inner
  boundary inside whatever runs the agent, and a Kata or Firecracker runtime is a later
  `SandboxRuntime` for hosts with KVM. Details in [architecture-note.md](architecture-note.md).
- **Rationale**: AgentCore documents that code inside a microVM can reach the execution role's
  credentials through the metadata endpoint, and that instances share a filesystem between agents,
  so the agent runtime's isolation is between sessions, not between a tenant's agent and the code
  it was asked to run.

### D10. The regex blocklist is not a boundary

- **Decision**: leave `_validate_code_security` as it is and do not rely on it. Measured: 6 of 7
  probes that are ordinary Python get past it. The tests stub it so that they exercise the sandbox.
- **Rationale**: removing it would change behaviour the story says to preserve; relying on it would
  be a false control.

### D11. No kill of leftovers after the program ends

- **Decision**: the handler kills the process group while the process still runs and does not
  signal the group after the leader has exited and been reaped.
- **Rationale**: after the leader is reaped its pid can be reused, and signalling the group could
  hit an unrelated process. A background process that detaches from the program survives under
  `none` (measured); Firejail holds the execution until the wall-time limit and then kills the group
  (when this was measured, a 30 s idle limit ended it; that limit is gone, T049);
  gVisor tears everything down. The rule of PI-14 is scoped to what is still running, and the
  residual risk of `none` is recorded in the threat model.

### D12. The default flips, and a runtime that does not isolate needs an acknowledgement

- **Decision**: with `SANDBOX_RUNTIME` unset, gVisor runs the code. `none` and `firejail` are
  refused unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds the exact sentence
  `generated-code-can-reach-the-host-and-other-tenants`; they then log `UNSAFE SANDBOX` at start-up
  and for every execution. The retired `DISABLE_FIREJAIL` and the operating system choose nothing.
  Every runtime starts from the hardened limits. The sandbox image installs the pinned `runsc` by
  default, and the generated `.env` says `SANDBOX_RUNTIME=gvisor`. A host that cannot run gVisor
  refuses executions and the doctor says why; the rollback is a documented switch or an image pin,
  not a fallback. (INV-SBX-02, INV-SBX-04, INV-SBX-05, INV-SBX-09)
- **Rationale**: the maintainer's decision of 2026-12-14. A critical gap (the platform's own
  generated configuration ran code with no isolation) and two high ones left open for the sake of
  a default are an exposure, not a migration plan. The acknowledgement is a sentence and not a
  boolean so that it cannot be set by accident, by copying a `true` from an old file, or without
  reading it, and no generated file contains it.
- **Alternatives**: delete `none` and Firejail (rejected: local development on hosts without gVisor,
  such as a laptop, would have no way to run the Code Interpreter, and the rollback would be a
  rebuild); keep them selectable by name (rejected: one wrong line in an old `.env` would turn the
  sandbox off without anyone saying so); fall back from gVisor to Firejail or `none` when gVisor
  cannot start (rejected: the silent degradation that INV-SBX-02 forbids). The cost that remains:
  an installation that cannot run gVisor loses the Code Interpreter until its host is fixed or its
  operator states the acknowledgement; [migration-plan.md](migration-plan.md) says what to check
  first.
- **Changed since** (2026-12-18, D14): the computer shell runs in the same runtime, so
  `DISABLE_FIREJAIL` chooses nothing at all and the generated configuration no longer carries it.

### D13. The container's settings were measured in the real image, not assumed

- **Decision**: the sandbox container runs with `seccomp:unconfined` and `apparmor:unconfined`
  (the `SYS_ADMIN` and `/dev/fuse` that the computer shell's Firejail needed were dropped on
  2026-12-18, D14 and D15), and the repository ships an AppArmor profile that lets runsc, and nothing else, create
  user namespaces on a host that restricts them. The settings are pinned by INV-SBX-09, the profile
  is checked against the Dockerfile by the same invariant, and the doctor names whichever setting
  stops gVisor when it is not ready.
- **Rationale**: the first run of the real-image job (CI, 2026-12-14) showed that the code was right
  and the deployment was not: under the compose file's settings of the day, Docker's default AppArmor
  profile (`deny mount`) stopped runsc's sandbox process, and the next layers each stopped it too
  (Docker's default seccomp filter refuses the user namespace; a host that restricts user
  namespaces refuses it to an unconfined container). A default that no installation can start
  would have been a refusal of every execution. The matrix of what was tried, with runsc's own
  error lines, is in [migration-plan.md](migration-plan.md) (section 2.3) and is printed by the job.
- **Alternatives**: `privileged: true` (rejected: wider than needed, and INV-SBX-09 refuses it; it
  also needs the host restriction off); `systempaths=unconfined` (tried, no help); switching the
  host's restriction on user namespaces off (works, documented as the alternative, but it widens the
  host for every program); running runsc as root in the container (rejected: it gives up the
  rootless design, in which the sentry owns nothing on the host); a profile that confines the container
  more tightly than "unconfined" (the right end state, T024; the computer shell no longer stands in
  the way (D14), and it was not attempted).
- **Cost**: the container has fewer protections than Docker's defaults (threat-model R12). They are
  the ones gVisor's own sentry replaces for generated code, and the service runs as an unprivileged
  user, but an escape from gVisor would land in a container with them off.

### D14. The computer shell runs in the runtime of generated code

- **Decision**: a shell session starts `bash` through the runtime's seam (`LaunchRequest` with
  `shell=True`), so it gets what generated code gets from the configured runtime: gVisor by default,
  with its own kernel, the closed sandbox, the allowlisted environment, no network, the hardened
  limits and the same disposal. Commands reach the shell on its standard input, each as an `eval` of
  its text with nothing to read on its own standard input, followed by a sentinel that marks its end.
  A request for an elevated shell, a configuration that the sandbox refuses and a runtime that failed
  its start-up check refuse the session in fixed words. The image has no `sudo` and no sudoers rule,
  and the shell's own Firejail call and network rules are gone. (INV-SBX-10, GAP-48)
- **Rationale**: the maintainer's decision of 2026-12-18. A shell's commands come from a model and act
  on the operating system directly, so they are generated code that comes in by another door; a shell
  beside the sandbox, with the service's environment and the container's network, made every control
  of this context moot for it. Reusing the seam gives one set of rules and one set of proofs, not a
  second wrapper to keep in step.
- **Alternatives**: repair the shell's Firejail wrapper (rejected for the reasons of D7: it would
  still share the host's kernel and see the host); a terminal in the guest (not chosen: the client
  sends whole commands and reads their output, and the standard-input protocol needs nothing more
  from the runtime); a network through an allow-list (the right end state for a coding agent; it waits
  for the egress proxy of spec 016, T028); an elevated mode for administrators (rejected: no caller
  needs root in the guest, and a root shell in the container would be the way out of it).
- **Cost**: a command that needs the network fails, a command that waits for input reads an end of
  file, and an interactive program gets no terminal.

### D15. The sandbox container holds only what it reads and reaches only the API

- **Decision**: every compose file that starts the sandbox lists the names that the service reads
  (twenty; `ADMIN_API_KEY` is the one credential) in place of `env_file`, each without a value, so it
  is passed from the configuration file or the shell when it is set there and not at all otherwise.
  The container joins only `sandbox_network`, which the API alone shares, declared `internal: true`
  with the isolated gateway mode for IPv4 and IPv6; it publishes no port and adds no capability or
  device. The orchestration tooling reads a name listed without a value as unset. A boundary check on
  a real engine (`apps/core/tests/sandbox_isolation/container_boundary.py`) runs in CI for the
  development compose file and for the platform's. (INV-SBX-11, INV-SBX-09, GAP-49)
- **Rationale**: the runtime is the first wall and the container is the second, for when the first
  fails (constitution, principle IX, v1.6.0). With the whole configuration file and the stack's
  network, one escape from the runtime, or one runtime acknowledged as unsafe, reached every
  credential and every service. The invariant derives the list from the sandbox's source, so a name
  cannot be read without being listed, nor listed without being read.
- **Measured**: on Docker Engine 29.9.3, `internal: true` alone kept the sandbox from other networks,
  published ports, the internet and outside names, but a service of the host that listened on every
  address answered through the bridge's gateway address. With the isolated gateway mode the bridge
  has no address on the host and that service no longer answers. The mode arrived in Docker Engine
  28.0 and is accepted only on an internal network (documentation). That guest's kernel has IPv6
  off; on the CI runner, whose kernel has it on, the bridge has no IPv4 address but keeps the
  link-local IPv6 address that the kernel gives every interface. Docker 26.0.2 and later turn IPv6
  off on a container's interface in a network without IPv6 (its fix for CVE-2024-32473), so the
  sandbox should have no way to that address; the boundary check probes it from the sandbox.
- **Alternatives**: `internal: true` alone (measured above: the host stays reachable); a firewall
  rule on the host (rejected: outside the compose file, so each deployment would add it by hand and
  nothing could check it offline); `network_mode: none` with a socket shared with the API (rejected
  for now: the API reaches the sandbox over HTTP and WebSocket, and the sandbox calls the API back,
  so both services would change); hosts of its own for the sandbox (the end state at scale, D9 and
  [migration-plan.md](migration-plan.md) section 8; not needed to close the gap).
- **Cost**: a deployment needs Docker Engine 28.0 or later; the development compose file no longer
  publishes the sandbox's port (T030); the one credential was the platform's admin key until T027
  (2026-12-27) gave the sandbox a key of its own.

### D16. A deployment's own compose file gets the control by hand, checked where it lands

- **Decision**: the suite checks every compose file and every generator of one that the repository
  ships, found by a search of the tree and not from a list (INV-SBX-11). For a deployment that keeps
  a compose file of its own, section 9.2 of [migration-plan.md](migration-plan.md) gives the change
  as an override file (`!reset`, `!override`), the order, the checks, the rollback and the
  credentials; the control is in place there only once the checks of section 9.3 pass (constitution
  v1.7.0, development workflow). T031 would make the governed Core deployment check the boundary on
  every upgrade, and T032 the doctor.
- **Rationale**: a release carries the repository's compose files, and a deployment that keeps its
  own keeps its old arrangement after the upgrade. A tool that changes only image pins cannot bring
  a change of networks or settings, by design: it refuses any other change of the effective
  configuration, which is what makes an unattended upgrade safe. And the suite read a fixed list of
  compose files, so a file added later would have escaped its checks too.
- **Measured**: with Docker Compose 5.7.1 the override file gives the sandbox exactly what the
  shipped compose files give it, whatever form the earlier file used for the keys it resets
  (migration plan, section 9.6). The search finds the thirteen compose files and the one generator
  of the repository; three required mutants (an overlay that no check read handing the sandbox the
  whole `.env`, an overlay running the sandbox's image under another name, an overlay defining its
  network again; M-SBX11-10 to M-SBX11-12) are killed by it and by no other test.
- **Alternatives**: editing the deployment's compose file in place (it works, and section 9.2 lists
  what changes, but the edit sits among the pins that an upgrade tool rewrites and is harder to
  review or take back than one file); a third compose file (rejected: a tool that names its files,
  as the governed deployment does, would not read it, and its next upgrade would recreate the
  sandbox without the boundary); letting the upgrade tool apply changes of structure (rejected for
  now: it would give an unattended upgrade the power to change networks and credentials, which its
  refusal of any other change exists to prevent); the deployment running the release's own compose
  file with an override of its own for what differs (the end state, in which a control arrives with
  the release; the decision of whoever owns the deployment).
- **Cost**: until T031 or that end state, each such control needs one hand step in every deployment
  that keeps a compose file of its own.

### D17. A release image carries gVisor, and the build says which one

Recorded on 2026-12-26 from `dev` at e0e16e4; the changes were made without a specification.

- **Decision**: release builds pass no build argument to the sandbox image, so the Dockerfile's
  default (`INSTALL_GVISOR=true`) applies; the build fails unless `runsc --version` names the pinned
  release (06da249). (FR-014)
- **History**: c4ca317 (2026-12-16) made release builds pass `INSTALL_GVISOR=false` for a
  direct-Python baseline; 1f9fd12 (2026-12-17) removed the argument. The suite did not notice either
  change, because INV-SBX-09 then read the Dockerfile and the compose files, not the release
  workflows; a test reads every workflow and action since T054. The build-time smoke test of that baseline (`docker/sandbox/smoke_legacy.py`, which runs
  one script under `none` with the acknowledgement, in the build only) remains.
- **Not inspected**: the published images themselves.

### D18. The sandbox service is bounded as a whole, and yields first

Added on 2026-12-29: limits on what the service takes of its host as a whole. Since 2026-12-30 the
memory and CPU caps are on by default, and where memory runs out the runs go before the service.

- **Decision**: every shipped compose file gives the sandbox container `cpu_shares: 512`,
  `oom_score_adj: 500`, `pids_limit` of 8,192 (`SANDBOX_SERVICE_PIDS_LIMIT`), `mem_limit` of 8 GB
  (`SANDBOX_SERVICE_MEMORY_LIMIT`) and `cpus` of 2 (`SANDBOX_SERVICE_CPUS`), half of the smallest
  machine that the platform supports. Where `.env` sets no memory or CPU cap, `pdavid` puts half of
  the machine's memory and three quarters of its CPUs in their place at each start. The limits of
  each run stay as they are.
- **Why**: the limits of one run do not add up to a limit of the service (eight coding sessions of
  2 GiB and 16 runs of 1 GiB exceed a 16 GiB host), and where the host ran short the kernel could
  kill MySQL before it killed a run.
- **Why caps by default, and by the machine**: a bound that an operator may raise has a default
  (constitution, principle XII), and a cap that waits for an operator is missing on the day it is
  needed. No fixed number fits: 2 CPUs would slow a host of 32, and Docker does not start a
  container that may use more CPUs than the host has. So the start reads what Docker has
  (`docker info`), and the file's own numbers are for a stack that is started without it.
- **Which process the kernel ends**: at the cap, or on a host without memory, it ends the process
  with the most points: what that process holds, moved by its `oom_score_adj`. What a guest holds
  stands in a file that the sentry keeps, so the kernel cannot see which run holds the most, and the
  end of a process that only runs the guest's code frees nothing. Measured with the released image:
  under a cap of 1 GB, 40 programs of 20 MiB ended the service itself, the largest process. With every
  process of a run ahead of the service it stayed, but a program that grew to 900 MiB took seven of
  ten small ones with it. So the processes that hold a guest (the sentry and the gofer) start ahead
  of the service, at 800, and the watchdog, which knows what each run holds, moves them towards 1,000
  by the share of its limit. Measured with that, under 1.5 GB, with 14 small programs and one that
  grew to 900 MiB: the large one ended, the service and the 14 went on.
- **The service comes back**: supervisord gave the service up for good after four starts in a row
  that ended within a second, in a container that Docker saw running. It now starts it again without
  end, each time a second later.
- **Measured** (the released 1.95 image, gVisor systrap, a 4-CPU cloud guest): one run alone
  held 236 MiB and 50 tasks together with the idle service; 16 runs at once, each touching
  300 MiB, held 3.5 GiB and 744 tasks, about 45 tasks a run. With a 2 GiB cap and 12 runs of
  400 MiB, 9 finished and 3 were killed, and the service kept answering. With a process cap of
  256 no run started at all. So the default cap on processes leaves room for about 160 runs at
  once, and an operator who lowers it should keep about 50 tasks for each run that may overlap.
  The limits of one account do not bound all accounts together, so enough of them still reach it.
- **To change it**: set the three names in `.env` (`0` for no memory or CPU cap). `pdavid` adds the
  keys that the `sandbox` service of an older compose file lacks and keeps the values that it has, so
  a value of your own stays and a line that you remove comes back.
- **Read-only root filesystem**, evaluated and not switched on: the image starts and runs code
  with `read_only: true` when `/run` and `/var/log/supervisor` are tmpfs and `/tmp`, `/app/logs`
  and the coding workspaces are writable volumes (the start-up check reports gVisor and coding
  sessions ready). `/tmp` holds the runs' workspaces, up to 1 GiB each, so putting it in memory
  would count that against the memory cap, and a disk volume there outlives a restart. Switching
  it on needs a run of the coding tools and the computer shell against it first.

## Open questions

- What does production run today (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`), and can its host run
  rootless gVisor as the image is composed? Not inspected (T021). On an Ubuntu 24.04 runner the
  host needs the AppArmor profile of this repository or the restriction on user namespaces off, and
  the compose file needs `apparmor:unconfined` (D13); whether production's host and compose file
  have them is the question.
- What do Kata and Firecracker cost on a KVM host, and can the long-lived tier use them (T020)?
- Should `none` and Firejail be removed entirely once local development has another way to run the
  Code Interpreter and the computer shell?
- Does each deployment with a compose file of its own run Docker Engine 28.0 or later, and has it moved
  to the boundary of D15 (T029)?
- Which network should the computer shell get once the coding agent's egress proxy exists (T028), and
  which credential should the sandbox hold in place of the admin key (T027)? Answered (2026-12-27): `SANDBOX_SERVICE_KEY`, a shared secret, not an API key in the database, so that no route but the internal sandbox ones can accept it.
- Answered (T052, 2026-12-26): this context owns what one owner holds at a time, with defaults an
  operator may replace (8 programs, 4 computer shells, 10 GiB of saved run workspaces; INV-SBX-16).
  Are those the right numbers for the hosted deployment, and does the host need a bound over all
  owners together?
