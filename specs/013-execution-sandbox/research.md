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
  polled by a host-side watchdog; memory is charged by proportional share. (INV-SBX-05,
  INV-SBX-06)
- **Rationale**: a typo must not turn into an unlimited sandbox. gVisor has no aggregate memory cap
  inside the sentry and no disk quota for a bind mount, so those two are enforced from outside.
  Summing resident sizes charges a dozen processes several times for the same pages (1 363 MiB read
  for a guest that held 490 MiB), which would kill sandboxes that are within their limit.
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
  `none` (measured); Firejail holds the execution until its idle timeout and then kills the group;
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
- **Not changed**: the computer shell still reads `DISABLE_FIREJAIL` (T019), so the generated
  configuration keeps that variable, commented as being for the computer shell only.

### D13. The container's settings were measured in the real image, not assumed

- **Decision**: the sandbox container runs with `seccomp:unconfined` and `apparmor:unconfined`
  (and, until T019 and T024, the `SYS_ADMIN` and `/dev/fuse` that the computer shell's Firejail
  needs), and the repository ships an AppArmor profile that lets runsc, and nothing else, create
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
  more tightly than "unconfined" (the right end state, T024; it needs the computer shell separated
  first and was not attempted).
- **Cost**: the container has fewer protections than Docker's defaults (threat-model R12). They are
  the ones gVisor's own sentry replaces for generated code, and the service runs as an unprivileged
  user, but an escape from gVisor would land in a container with them off.

## Open questions

- What does production run today (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`), and can its host run
  rootless gVisor as the image is composed? Not inspected (T021). On an Ubuntu 24.04 runner the
  host needs the AppArmor profile of this repository or the restriction on user namespaces off, and
  the compose file needs `apparmor:unconfined` (D13); whether production's host and compose file
  have them is the question.
- What do Kata and Firecracker cost on a KVM host, and can the long-lived tier use them (T020)?
- Should `none` and Firejail be removed entirely once local development has another way to run the
  Code Interpreter, and the computer shell moved behind the seam (T019)?
