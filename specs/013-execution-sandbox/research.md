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
   probes that assert the isolated outcome and are strict expected failures where a runtime is
   known to be open).
6. **Kill**: each enforced invariant has required mutants (77), run as an unprivileged user as CI
   does. Five mutants that survived or ran a test out of memory on the first run led to
   stronger tests (M-SBX03-14, M-SBX05-08, M-SBX06-03, M-SBX06-06 and M-PI14-08).

## Decisions

### D1. One seam, three runtimes, chosen by configuration

- **Decision**: a `SandboxRuntime` interface (`launch`, `preflight`, declared guarantees) with
  `none`, `firejail` and `gvisor` behind it; `SANDBOX_RUNTIME` selects, the legacy rule
  (`DISABLE_FIREJAIL`) applies when it is unset.
- **Rationale**: the story forbids replacing production before acceptance and asks that the
  existing interfaces survive. A seam lets the hardened runtime ship dark, be measured and be
  switched per deployment, and it is where a microVM runtime would plug in later.
- **Alternatives**: replace Firejail in place (a flag day, no rollback); a separate service for
  hardened execution (a new network hop and a second deployment before there is a measurement).

### D2. gVisor on the `systrap` platform is the first hardened runtime

| Option | Boundary | Needs `/dev/kvm` | Evidence in this work | Verdict |
|---|---|---|---|---|
| Plain container with a seccomp profile | shared host kernel | no | not evaluated | the baseline gVisor improves on, not an option |
| Firejail (as used) | shared host kernel, namespaces and seccomp, one uid | no | measured: 37 ms start, 28 of 28 programs; repaired launch; tenants and host visible (GAP-22, GAP-23) | keep as legacy, not a multi-tenant boundary |
| **gVisor `systrap`** | user-space kernel (the sentry) answers the code's system calls; a small set of host calls reaches the host | no | measured: 71 ms start, 28 of 28 programs, 2.4 times the CPU of the set, probes closed | **chosen** |
| gVisor `kvm` platform | the same sentry, running in a VM context | yes | not measurable here | revisit with D9 |
| Kata Containers | a guest kernel per sandbox in a lightweight VM (QEMU, Cloud Hypervisor or Firecracker) | yes | documentation only | second tier where KVM exists |
| Firecracker microVMs started by the platform | a guest kernel per sandbox, minimal device model | yes | documentation only; the AWS agent runtimes use it | second tier, see [architecture-note.md](architecture-note.md) |
| AgentCore Code Interpreter (managed) | an isolated microVM sandbox run by AWS | no | vendor documentation and price list only | a buy option for a later step; it moves execution and files out of the platform |
| Lambda MicroVMs (Firecracker, up to 8 hours) | an isolated microVM | no | vendor announcement only | as above |

- **Decision**: gVisor `systrap`, first as opt-in.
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

- **Decision**: an unknown runtime name, a malformed limit or a runtime whose start-up check fails
  is recorded as `failed`, and every execution is refused in fixed words; no execution starts on
  a weaker runtime. (INV-SBX-02, INV-SBX-08)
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

### D5. Limits: strict, hardened by default where the runtime is, polled where it must be

- **Decision**: nine limits, `SANDBOX_LIMIT_*` overrides, `0` or `unlimited` to remove one on
  purpose, anything malformed is a configuration error. The legacy runtimes keep no limits (parity).
  Memory and workspace size are polled by a host-side watchdog; memory is charged by proportional
  share. (INV-SBX-05, INV-SBX-06)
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
  host's filesystem view, not a tenant boundary (GAP-22, GAP-23).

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

## Open questions

- What does production run today (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`)? Not inspected (T021).
- What do Kata and Firecracker cost on a KVM host, and can the long-lived tier use them (T020)?
- Should the legacy runtimes be retired for multi-tenant use (GAP-22, GAP-23, T016, T017)?
