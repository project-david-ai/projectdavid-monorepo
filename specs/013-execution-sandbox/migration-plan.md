# Upgrade guide: generated code now runs in gVisor by default

This change flips the Code Interpreter's default. A sandbox service that starts with no runtime
chosen now runs every execution in its own gVisor sandbox (`SANDBOX_RUNTIME` unset means `gvisor`),
and the two runtimes that do not separate tenants or hide the host, `none` and Firejail as used, are
refused unless an operator writes down that the code may reach the host. A host that cannot run gVisor
**refuses executions; it never falls back** (INV-SBX-02). This guide says what a deployer must do
before the upgrade, how to see that it worked, how to go back, and what was measured and what was
not. The design is in [plan.md](plan.md) and [research.md](research.md) (D12), the risks in
[threat-model.md](threat-model.md), the figures in [benchmarks.md](benchmarks.md).

Nothing in this change is merged, released or deployed by the change itself. The release that carries
it needs a published sandbox image (T022 in [tasks.md](tasks.md)); until then a deployment that takes
the new defaults and keeps the old image refuses executions, by design, and the doctor says why.

## 1. What changes for a deployment

| You run today | After the upgrade |
|---|---|
| The generated `.env` (`DISABLE_FIREJAIL=true`): the service ran code with its own privileges, **no isolation** | gVisor. `DISABLE_FIREJAIL` no longer chooses anything for generated code; the new `.env` names `SANDBOX_RUNTIME=gvisor`. If gVisor cannot start, executions are refused |
| `DISABLE_FIREJAIL=false` or unset on Linux: Firejail, which could not start any code before this change (GAP-20) | gVisor, same as above |
| `SANDBOX_RUNTIME=gvisor` already | No change except the hardened limits below applying to every runtime |
| `SANDBOX_RUNTIME=none` or `firejail` on purpose | **Refused at start-up** unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds the acknowledgement sentence ([data-model.md](data-model.md)). Local development only: both runtimes share the host and the other tenants |
| No limits for `none` and Firejail | The hardened limits apply to every runtime: 300 s wall time, 300 s CPU, 1 GiB memory, 256 processes, 256 MiB per written file, 1024 open files, 256 MiB `/tmp`, 1 GiB workspace, 16 MiB output. The service's existing 30 s limit on silent output is unchanged. A program that needs more raises the matching `SANDBOX_LIMIT_*` |
| Docker Desktop on Windows or macOS | The question is the kernel of Docker's VM: run the doctor (section 2.5) |

The WebSocket protocol, the database and the tenants' data do not change. There is no data
migration.

## 2. Before you upgrade

### 2.1 Find out what you run today (read-only)

On the host of the sandbox container (`sandbox_api` in the generated compose project), print only the
names that choose the runtime, never the whole environment, which holds credentials:

```
docker inspect sandbox_api --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep -E '^(DISABLE_FIREJAIL|SANDBOX_RUNTIME|SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE|SANDBOX_LIMIT_[A-Z_]+)='
```

If `DISABLE_FIREJAIL=true` and no `SANDBOX_RUNTIME`, tenants' code has been running with the service's
privileges (GAP-21 before this change). See section 2.6.

### 2.2 An image that has `runsc`

The platform compose file pins a published image, `thanosprime/projectdavid-core-sandbox:1.72`, that
was built before this change and has no `runsc`. Use an image built from this change: the default
build installs gVisor (`INSTALL_GVISOR=true`, release 20261207.4, checked against a pinned SHA-512
before it is unpacked); `--build-arg INSTALL_GVISOR=false` builds an image that refuses every
execution under the new default and is only for a deployment that sets the acknowledgement. The
release that carries this change must move the pin (T022).

### 2.3 The container's settings

The sandbox service needs the settings the generated compose files now carry (the dev example, the
platform compose and its packaged copy, the generated one). They are checked by INV-SBX-09:

```yaml
  sandbox:
    cap_add:
      - SYS_ADMIN
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined      # new in this change
    devices:
      - /dev/fuse
```

**A deployment that already exists keeps its own compose file: add the `apparmor:unconfined` line
there.** Each setting was tried in the real image on a GitHub-hosted runner (Ubuntu 24.04, kernel
7.0.0-azure, Docker, cgroup v2, x86_64); the `image` job of the workflow `sandbox-isolation` prints each
result with runsc's own error lines. "Profile" is the AppArmor profile of section 2.4.

| Container settings | Host restricts user namespaces (the default) | Host restriction off |
|---|---|---|
| Docker's default AppArmor profile, with `SYS_ADMIN`, `seccomp:unconfined` and `/dev/fuse` (**the compose file before this change**) | **fails**: `error setting up chroot: error converting mounts: mount(...) failed: permission denied`, in runsc's sandbox and gofer processes. The profile has `deny mount` | **fails**, the same |
| `apparmor:unconfined`, `seccomp:unconfined`, `SYS_ADMIN`, `/dev/fuse` (**the compose file now**) | **fails** without the profile: `re-executing self: fork/exec /proc/self/exe: permission denied`; **ready** with the profile loaded | **ready** |
| The same without `SYS_ADMIN` and `/dev/fuse` | the same as the row above | **ready** |
| Docker's default seccomp filter (the other settings as in the row above) | **fails**, with the profile loaded and with the restriction off alike: `pivot_root failed ... operation not permitted` with `SYS_ADMIN`, `fork/exec /proc/self/exe: operation not permitted` without it. The filter refuses what runsc does | **fails**, the same |
| `systempaths=unconfined` instead of `apparmor:unconfined` | no help: the mount error remains | no help |
| `privileged: true` | not needed; ready only with the restriction off; INV-SBX-09 refuses it | |

What gVisor needs from the container is therefore **`seccomp:unconfined` and `apparmor:unconfined`**.
It does not need `SYS_ADMIN` or `/dev/fuse` (measured). They are kept because the computer shell
still uses Firejail in the same container (T019); the sandbox service runs as `sandboxuser`, not as
root, and runsc runs rootless, so the capabilities in the container's bounding set are not effective
for the service. Trimming them, and replacing the two `unconfined` settings by profiles derived from
Docker's defaults that allow what rootless runsc needs, is T024.

### 2.4 The host

| Requirement | Why | How to check |
|---|---|---|
| Linux, x86_64 (measured). aarch64 has a pinned digest and was **not run** | the `systrap` platform needs no KVM and no special device | `uname -m` |
| Unprivileged user namespaces allowed: `user.max_user_namespaces` above 0 | rootless runsc creates one per execution | `cat /proc/sys/user/max_user_namespaces` |
| **Ubuntu 24.04 and later** (and any host with `kernel.apparmor_restrict_unprivileged_userns` at `1`): the AppArmor profile of this repository loaded, or the value set to `0` | the default (`1`) lets only programs that have an AppArmor profile create a usable user namespace, and the sandbox container is unconfined | `cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns` |
| `/dev/kvm` is **not** needed (`systrap`). `SANDBOX_GVISOR_PLATFORM=ptrace` is the fallback where `systrap` does not run: slower (starts in 91 ms against 71 ms here, and much slower for programs that make many system calls) | | |

**Install the profile** (the narrow route, measured: the doctor is ready with it loaded, under the
restriction, and fails without it). It allows user namespaces for the image's own `runsc` and for
nothing else; the host needs no `/opt/gvisor`, because AppArmor matches the path inside the container:

```
sudo install -m 0644 apps/core/docker/sandbox/apparmor/sandbox-runsc /etc/apparmor.d/sandbox-runsc
sudo apparmor_parser -r -W /etc/apparmor.d/sandbox-runsc
```

Files in `/etc/apparmor.d` are loaded again at every boot. AppArmor attaches a profile by the real path
of the program, not by a link: the image links `/usr/local/bin/runsc` to `/opt/gvisor/runsc`, and the
profile names the second (INV-SBX-09 checks that the two agree).

**Or switch the restriction off for the host**, now and after a reboot:

```
sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
echo 'kernel.apparmor_restrict_unprivileged_userns = 0' | sudo tee /etc/sysctl.d/60-sandbox-userns.conf
```

That setting is host-wide: it lets every unprivileged program on the host create user namespaces with
capabilities inside them, which is the exposure the restriction exists to reduce. Prefer the profile.

### 2.5 Run the doctor before the switch

It starts one throwaway sandbox, proves that the host file, the host network and the service's
environment are invisible from inside, and prints the limits and the host facts. Exit status 0 means
ready.

```
docker exec --user sandboxuser sandbox_api python -m sandbox.cli.doctor
docker exec --user sandboxuser sandbox_api python -m sandbox.cli.doctor --debug   # when it is not ready
```

On a candidate host, before any change to the deployment, the same command runs from the new image with
the settings of section 2.3: `docker run --rm --user sandboxuser --cap-add SYS_ADMIN --security-opt
seccomp:unconfined --security-opt apparmor=unconfined --device /dev/fuse <image> python -m
sandbox.cli.doctor`. When it is not ready, the report says which setting of the container or the host
applies (`hint:` lines), and `--debug` adds the error lines of runsc's own logs for the stage that
failed.

### 2.6 If it ran with no isolation until now

Treat every credential that the service's environment held as exposed to any tenant's code that ran in
that period, and rotate them **after** the gVisor runtime is serving, so the rotation is not undone by
the next execution. What the exposure was is in the maintainer's private findings, not in this
repository. T021 is the check of what production runs; it needs the operator.

## 3. Rollout

1. **Staging.** Take the new image and the new compose file; run the doctor; run the probes
   (`apps/core/tests/sandbox_isolation`, with `SANDBOX_ISOLATION_REQUIRED=1`) and a sample of real
   programs through the Code Interpreter. `tools/sandbox-bench/bench.py` measures the same on the
   target hardware.
2. **Canary.** One sandbox replica on the new image; the others stay as they are. Compare the rate of
   executions that end in an error, p50 and p95 time to first output, executions stopped by a limit and
   executions stopped by the memory watchdog that a tenant would not expect.
3. **Fleet.** Tune `SANDBOX_LIMIT_*` from the canary (a limit that is set is enforced; there is no
   report-only mode), then roll the rest.

Cost to expect (measured on one guest, see [benchmarks.md](benchmarks.md)): about 71 ms to start an
execution against 37 ms for Firejail and 9 ms for no isolation, about 130 MiB more memory for a
library-heavy program (numpy: 156 MiB against 27 MiB), and about 2.2 times the CPU time per
library-heavy execution (**estimated** in [cost-model.md](cost-model.md), not measured end to end).

## 4. What a refusal looks like

A tenant sees one fixed sentence and no detail: `Execution sandbox unavailable. Contact the operator.`
Nothing is left behind (no process, no workspace). The operator sees, in the sandbox log at start-up and
on every refused execution:

- `Sandbox runtime gvisor is unavailable and every execution is refused: <the reason>. Run 'python -m
  sandbox.cli.doctor' in the sandbox container to see why.`
- `Sandbox runtime configuration is invalid: <the reason>` when `SANDBOX_RUNTIME` names a runtime that
  does not exist, a limit is not a number, or an unsafe runtime is chosen without the acknowledgement.
- `DISABLE_FIREJAIL=true no longer turns the sandbox off for generated code (it only affects the
  computer shell). Generated code runs in the gvisor runtime; SANDBOX_RUNTIME chooses it.` when the old
  switch is still set.

## 5. Rollback

1. **Fix the cause.** The doctor names it (section 2.5). Most causes are one of the three settings in
   sections 2.3 and 2.4.
2. **A development or single-tenant deployment** may choose the old behaviour on purpose:
   `SANDBOX_RUNTIME=none` together with `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` set to the acknowledgement
   sentence, then restart the sandbox service. Start-up and every execution log `UNSAFE SANDBOX`. Do
   not do this where one tenant's code can reach another's.
3. **Emergency.** Pin the previous image and the previous `.env`. This brings back the exposure of
   section 2.6; it is a decision of the person who owns the deployment, not a default.

No data migrates in either direction.

## 6. Measured and inferred

| Statement | Status |
|---|---|
| Startup, compatibility (28 of 28 programs), memory and density figures | **Measured**, one Firecracker guest (4 vCPU, 2.3 GHz, no `/dev/kvm`), see [benchmarks.md](benchmarks.md). The `none` and Firejail rows were measured before the hardened limits applied to them and were not repeated |
| gVisor starts unprivileged on a GitHub-hosted Ubuntu 24.04 runner (kernel 7.0.0-azure) once the user-namespace restriction is off, and the probes pass (57 passed, 13 expected failures that document `none` and Firejail) | **Measured**, workflow `sandbox-isolation`, job `real runtimes` |
| The sandbox image builds with gVisor and the digest check, and the table in section 2.3 | **Measured**, job `image` |
| In the image, under the compose file's settings and with the profile of section 2.4 loaded and the restriction left on: the start-up check is ready and the runtime is gVisor; the retired switch chooses nothing; an unsafe runtime is refused; the gVisor probes pass; and with the profile taken away the start-up check fails and says so (no fallback) | **Measured** by the gates of job `image` (the run of this branch) |
| aarch64; the `kvm` platform; SELinux hosts; rootless Docker; Docker Desktop; kernels and Docker versions other than the runner's | **Not run**. The aarch64 digest is pinned only. A host that does not use AppArmor has no `apparmor:unconfined` to ignore and no restriction to lift: expected to need nothing more, not measured |
| Which runtime production runs today and what its host allows | **Not verified**: no production access was used (T021) |
| About 2.2 times the CPU per library-heavy execution, the crossover against a managed sandbox at about 1.6 million executions a month | **Estimated** ([cost-model.md](cost-model.md)) |

## 7. The acceptance criteria, now

The criteria that this change proposed for the default flip (A1 to A7) are split into what the
change verified and what each deployment must verify before it relies on the default.

| # | Criterion | In this change | In a deployment |
|---|---|---|---|
| A1 | The doctor reports `ready` | on the CI runner, in the image, under the compose settings | on every host class in use (section 2.5) |
| A2 | The `sandbox-isolation` workflow is green with both runtimes | yes: probes on the host and in the image | not applicable |
| A3 | The tenants' own programs pass | the compatibility set and the probes | a sample of real programs on the canary |
| A4 | Error rate within half a point of the old replicas over seven days, and no execution within its limits stopped by the watchdog | not measurable here | the canary |
| A5 | p95 total time of a trivial execution below 0.25 s | 0.081 s measured on one guest | the canary |
| A6 | Rollback exercised: runtime or image set back and the service restarted | the rollback is a configuration change; no data migration | exercise it once on staging |
| A7 | A security review of the privileges that the container needs | section 2.3 states them and INV-SBX-09 pins them | the maintainer's review, before the release |

## 8. After this change

- **The computer shell** (T019) still wraps its commands in Firejail and still reads
  `DISABLE_FIREJAIL`; the generated configuration keeps `DISABLE_FIREJAIL=true` for it. It is a different
  entry point, outside this change.
- **Trim the container** once the computer shell no longer shares it: drop `SYS_ADMIN` and `/dev/fuse`, and
  replace `apparmor:unconfined` by a profile derived from Docker's default that allows what rootless runsc
  needs (T019).
- **Separate the execution workers from the control plane.** The sandbox service still holds the
  credentials it uses to upload artifacts and to authenticate. The guest never sees them (INV-SBX-01),
  but the process that holds them runs on the same host as the guest. Use only scoped per-run upload
  tokens, run the sandbox on hosts with no route to the database or to Core's internal interfaces
  beyond the calls it needs, and give the host's role no more.
- **A tier for long-lived agents.** The AWS agent runtime has Firecracker microVMs for short-lived agents
  (up to 8 hours) and EC2 instances for long-lived ones (up to 14 days)
  ([architecture-note.md](architecture-note.md)). For the instance tier, a microVM-based `SandboxRuntime`
  (Kata or Firecracker on hosts with KVM) would give each execution its own guest kernel; it needs the
  measurements of T020 first.
- **Retire `none` and Firejail** from the selectable runtimes once no deployment sets the
  acknowledgement.
