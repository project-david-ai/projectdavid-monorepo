# Upgrade guide: generated code now runs in gVisor by default

This change flips the Code Interpreter's default. A sandbox service that starts with no runtime
chosen now runs every execution in its own gVisor sandbox (`SANDBOX_RUNTIME` unset means `gvisor`),
and the two runtimes that do not separate tenants or hide the host, `none` and Firejail as used, are
refused unless an operator writes down that the code may reach the host. A host that cannot run gVisor
**refuses executions; it never falls back** (INV-SBX-02). This guide says what a deployer must do
before the upgrade, how to see that it worked, how to go back, and what was measured and what was
not. The design is in [plan.md](plan.md) and [research.md](research.md) (D12), the risks in
[threat-model.md](threat-model.md), the figures in [benchmarks.md](benchmarks.md).

Nothing in this change is merged, released or deployed by the change itself. The new code reaches a
deployment only inside a sandbox image built from it, and the release publishes that image (T022 in
[tasks.md](tasks.md)). Until a deployment pulls it, the image it runs keeps its old behaviour: that
image knows nothing of `SANDBOX_RUNTIME` and, with the generated `DISABLE_FIREJAIL=true`, still runs
code with no isolation (GAP-21 as it was). Deploying the new image is what changes that.

A later change (2026-12-18) brings the computer shell into the same runtime and gives the sandbox
container only the settings it reads and a network that only the API shares. It changes the compose
files, so a deployment that keeps a compose file of its own has steps to take: they are in
[section 9](#9-the-computer-shell-and-the-container-boundary-2026-12-18). Sections 1 to 8 describe the
change of 2026-12-14 and are updated only where the later one changes what they say.

## 1. What changes for a deployment

| You run today | After the upgrade |
|---|---|
| The generated `.env` (`DISABLE_FIREJAIL=true`): the service ran code with its own privileges, **no isolation** | gVisor. `DISABLE_FIREJAIL` no longer chooses anything for generated code; the new `.env` names `SANDBOX_RUNTIME=gvisor`. If gVisor cannot start, executions are refused |
| `DISABLE_FIREJAIL=false` or unset on Linux: Firejail, which could not start any code before this change (GAP-20) | gVisor, same as above |
| `SANDBOX_RUNTIME=gvisor` already | No change except the hardened limits below applying to every runtime |
| `SANDBOX_RUNTIME=none` or `firejail` on purpose | **Refused at start-up** unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds the acknowledgement sentence ([data-model.md](data-model.md)). Local development only: both runtimes share the host and the other tenants |
| No limits for `none` and Firejail | The hardened limits apply to every runtime: 300 s wall time, 300 s CPU, 1 GiB memory, 256 processes, 256 MiB per written file, 1024 open files, 256 MiB `/tmp`, 1 GiB workspace, 16 MiB output. The service's existing 30 s limit on silent output is unchanged. A program that needs more raises the matching `SANDBOX_LIMIT_*` |
| Docker Desktop on Windows or macOS | The question is the kernel of Docker's VM: run the doctor (section 2.5) |

**An installation that keeps its old `.env`** (`DISABLE_FIREJAIL=true`, no `SANDBOX_RUNTIME`) and pulls
the new image gets gVisor without any edit to the file. The line may stay: it chooses nothing any more
(since the change of section 9, not even how the computer shell runs), and the sandbox log says so. The Code Interpreter then runs in gVisor if the container's and the host's settings allow it
(sections 2.3 and 2.4). If they do not, **every execution is refused** with the fixed sentence of
section 4 until they do; it never falls back to running without isolation. The compose file of an
existing installation is its own and does not change by itself, so apply those settings and run the
doctor (section 2.5) **before** the new image replaces the old one on a host that serves tenants.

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

The platform compose file pins the rolling minor tag of a published image,
`thanosprime/projectdavid-core-sandbox:1.72`, that was built before this change: it has no `runsc`
and none of the new code. Use an image built from this change. The default build installs gVisor
(`INSTALL_GVISOR=true`, release 20261207.4, checked against a pinned SHA-512 before it is unpacked);
`--build-arg INSTALL_GVISOR=false` builds an image that refuses every execution under the new
default and is only for a deployment that sets the acknowledgement.

The release publishes the image and moves the platform's pin in one flow, which an engineering pull
request does not do by hand (versions are generated by the release candidate, and a pin to a tag that
does not exist yet would break `docker compose pull` on `dev`). The candidate that is prepared after
CI on `dev` carries the Core version, the platform version and the pin change together
(`tools/release/reconcile_platform.py`, which uses `tools/release/pin_core_images.py`); a person
merges it; `core-images` pushes the changed images; `core-verified` looks up every exact and rolling
tag on Docker Hub; and only then `publish-python` publishes the platform package that holds the new
pin (`.github/workflows/release.yml`, read and not run with this change). A dry run of the pin tool
for a minor release of Core (`pin_core_images.py --version 1.73.0 --check`) moves `:1.72` to `:1.73`
in both base compose files. A deployment that keeps its own compose file pins its own tag (an exact
patch tag in some): it must move that tag to an image built from this change and add the settings of
section 2.3 (T021, T022).

### 2.3 The container's settings

The sandbox service needs the settings the generated compose files now carry (the dev example, the
platform compose and its packaged copy, the generated one). They are checked by INV-SBX-09:

```yaml
  sandbox:
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined      # new on 2026-12-14
    # no cap_add and no devices since 2026-12-18 (section 9)
```

**A deployment that already exists keeps its own compose file: add the `apparmor:unconfined` line
there.** Each setting was tried in the real image on a GitHub-hosted runner (Ubuntu 24.04, kernel
7.0.0-azure, Docker, cgroup v2, x86_64); the `image` job of the workflow `sandbox-isolation` prints each
result with runsc's own error lines. "Profile" is the AppArmor profile of section 2.4.

| Container settings | Host restricts user namespaces (the default) | Host restriction off |
|---|---|---|
| Docker's default AppArmor profile, with `SYS_ADMIN`, `seccomp:unconfined` and `/dev/fuse` (**the compose file before 2026-12-14**) | **fails**: `error setting up chroot: error converting mounts: mount(...) failed: permission denied`, in runsc's sandbox and gofer processes. The profile has `deny mount` | **fails**, the same |
| `apparmor:unconfined`, `seccomp:unconfined`, `SYS_ADMIN`, `/dev/fuse` (**the compose file of 2026-12-14**) | **fails** without the profile: `re-executing self: fork/exec /proc/self/exe: permission denied`; **ready** with the profile loaded | **ready** |
| The same without `SYS_ADMIN` and `/dev/fuse` (**the compose file since 2026-12-18**) | the same as the row above | **ready** |
| Docker's default seccomp filter (the other settings as in the row above) | **fails**, with the profile loaded and with the restriction off alike: `pivot_root failed ... operation not permitted` with `SYS_ADMIN`, `fork/exec /proc/self/exe: operation not permitted` without it. The filter refuses what runsc does | **fails**, the same |
| `systempaths=unconfined` instead of `apparmor:unconfined` | no help: the mount error remains | no help |
| `privileged: true` | not needed; ready only with the restriction off; INV-SBX-09 refuses it | |

What gVisor needs from the container is therefore **`seccomp:unconfined` and `apparmor:unconfined`**.
It does not need `SYS_ADMIN` or `/dev/fuse` (measured). They were kept while the computer shell still
used Firejail in the same container (T019); since that shell runs in the runtime (2026-12-18, section
9) the compose files add neither. The sandbox service runs as `sandboxuser`, not as root, and runsc
runs rootless. Replacing the two `unconfined` settings by profiles derived from Docker's defaults that
allow what rootless runsc needs is what remains of T024.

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
the settings of section 2.3: `docker run --rm --user sandboxuser --security-opt
seccomp:unconfined --security-opt apparmor=unconfined <image> python -m sandbox.cli.doctor`. When it
is not ready, the report says which setting of the container or the host applies (`hint:` lines), and
`--debug` adds the error lines of runsc's own logs for the stage that failed.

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
- `DISABLE_FIREJAIL=true no longer chooses anything: generated code and the computer shell run in the
  gvisor runtime, which SANDBOX_RUNTIME chooses.` when the old switch still reaches the container (the
  compose files of this repository no longer pass it; a compose file that hands over the whole `.env`
  does).

The computer shell refuses in the same way (section 9): its client reads `Computer shell unavailable.
Contact the operator.` when the runtime is refused or failed its check, and `Elevated computer shells
are not available.` when it asks for an elevated shell. No shell starts outside the runtime.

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

- **The computer shell** (T019): done on 2026-12-18 by T025 (section 9). It runs in the runtime of
  generated code and `DISABLE_FIREJAIL` chooses nothing.
- **Trim the container** (T024): `SYS_ADMIN` and `/dev/fuse` are gone (2026-12-18, T026). Still to do:
  replace `seccomp:unconfined` and `apparmor:unconfined` by profiles derived from Docker's defaults that
  allow what rootless runsc needs.
- **Separate the execution workers from the control plane.** Since 2026-12-18 the sandbox container
  holds one credential, `ADMIN_API_KEY`, and reaches only the API (T026). The guest never sees it
  (INV-SBX-01), but the process that holds it runs on the same host as the guest, and the key is wider
  than the sandbox's calls need: a credential that the API accepts for its internal sandbox routes and
  nothing else is T027. Running the sandbox on hosts of its own, with no route to Core's internal
  interfaces beyond the calls it needs, remains.
- **A tier for long-lived agents.** The AWS agent runtime has Firecracker microVMs for short-lived agents
  (up to 8 hours) and EC2 instances for long-lived ones (up to 14 days)
  ([architecture-note.md](architecture-note.md)). For the instance tier, a microVM-based `SandboxRuntime`
  (Kata or Firecracker on hosts with KVM) would give each execution its own guest kernel; it needs the
  measurements of T020 first.
- **Retire `none` and Firejail** from the selectable runtimes once no deployment sets the
  acknowledgement.

## 9. The computer shell and the container boundary (2026-12-18)

The computer tool's shell runs commands that a model wrote, so it is code of the kind that principle
IX of the constitution covers. Until this change it ran `bash` in the sandbox container itself,
outside the runtime of section 1, and that container held the whole configuration file and shared
the stack's network with every other service (GAP-48, GAP-49). Since this change there are two
walls: the runtime around each shell (INV-SBX-10), and a container that holds only what the sandbox
service reads and reaches only the API (INV-SBX-11).

### 9.1 What changes

| Before | Since this change |
|---|---|
| The shell ran in the sandbox container, in Firejail unless `DISABLE_FIREJAIL=true` (which the generated configuration set), with the service's environment and the container's network | The shell runs in the runtime of generated code, gVisor by default: a workspace of its own, the allowlisted environment, no network and the hardened limits; when the session ends, the shell and everything it started are removed (INV-SBX-10) |
| An elevated shell on request (`sudo` in the image) | Refused in fixed words; the image has no `sudo` and no sudoers rule |
| The compose files handed the sandbox container the whole `.env` (`env_file`) | The twenty names that the sandbox service reads, listed without values; `ADMIN_API_KEY` is the one credential among them |
| The sandbox container shared `my_custom_network` with the database, the cache, the vector store, the file share and the other services | It joins only `sandbox_network`, which the API alone shares: internal (no route to another network or to the internet), and its bridge has no gateway address on the host (the isolated gateway mode) |
| The development compose file published the sandbox's port 8000 on the host | No port: the API is the only way in |
| `cap_add: SYS_ADMIN`, `devices: /dev/fuse` and a start after the database | None of them |

What a tenant notices: a command that needs the network (a package install, a download, a clone)
fails in the shell, until the egress allow-list of the coding agent gives the shell a network of its
own (T028). An agent that asks for an elevated shell reads `Elevated computer shells are not
available.`, and one whose shell cannot start in the runtime reads `Computer shell unavailable.
Contact the operator.` (section 4). Files left in the workspace are uploaded as before.

What a developer notices: with the development compose file, a browser on the host no longer reaches
the sandbox's port, where the shell viewer's `SHELL_SERVER_EXTERNAL_URL` pointed by default.
Since 2026-12-27 the API relays the viewer (T030): set `SHELL_SERVER_EXTERNAL_URL` to the API's
address or its proxy's, ending in `/ws/computer` (`ws://localhost:9000/ws/computer` for the
development compose file, `ws://localhost/ws/computer` behind the platform's proxy; `wss://` where
the proxy serves TLS).

### 9.2 A deployment with a compose file of its own

The compose files of this repository carry the change. A deployment that keeps a compose file of its
own makes the same changes to it, together with an image built from this change (T029):

```yaml
services:
  api:
    networks:
      - my_custom_network          # the network it already has
      - sandbox_network
  sandbox:
    image: <a sandbox image built from this change>
    cap_drop:
      - ALL
    cap_add:                       # the image's supervisor's, and no other
      - DAC_OVERRIDE
      - KILL
      - SETGID
      - SETUID
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined
    # No env_file. Copy the environment list of the sandbox service in
    # packages/platform/docker-compose.yml as it is: names only, no values.
    environment:
      - SANDBOX_SERVICE_KEY # in .env first, section 13
      - SANDBOX_API_BASE_URL
      - SANDBOX_RUNTIME
      # ... and the rest of that list
    networks:
      - sandbox_network            # and no other
    # No devices, no ports and no dependency on the database.

networks:
  sandbox_network:
    driver: bridge
    internal: true
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: isolated
      com.docker.network.bridge.gateway_mode_ipv6: isolated
```

- **Docker Engine 28.0 or later.** The isolated gateway mode arrived in 28.0 and needs an internal
  network. Read in the engine's source and release notes, not run: Engine 27 knows the option but not
  the mode and refuses to create the network (`unknown gateway mode`), so nothing starts; Engine 26
  and older do not know the option and ignore it, so the bridge keeps its address on the host and the
  host's own services stay reachable from the sandbox. Check the bridge (section 9.3) rather than
  trust the version.
- **The API's address.** The sandbox calls the API at `SANDBOX_API_BASE_URL` (by default
  `http://fastapi_cosmic_catalyst:9000`, the API's container name in these compose files). The name
  must resolve on `sandbox_network`, so it names the API's container or service, never an address of
  the host.
- **Nothing else calls the sandbox.** The reverse proxy of these compose files sends `/ws/` to the
  API, which opens the sandbox's sockets itself.

The order: build or pull the image; change the compose file; `docker compose up -d api sandbox`
recreates the two containers (the API restarts once, to join the new network); run the doctor
(section 2.5); then the checks of section 9.3.

**As an override file.** A deployment does not have to edit the compose file that it keeps. Compose
merges the files it is given in order, and reads `docker-compose.override.yml` after
`docker-compose.yml` by default; its tags `!reset` (drop what an earlier file set) and `!override`
(replace it instead of merging) state the change without the earlier file's text (`!override` needs
Docker Compose 2.24.4 or later):

```yaml
services:
  api:
    networks:
      - sandbox_network            # added to the networks it already has
  sandbox:
    env_file: !reset []
    environment: !override
      # The environment list of the sandbox service in packages/platform/docker-compose.yml,
      # names only, as it is.
      - ADMIN_API_KEY
      - SANDBOX_API_BASE_URL
      # ... and the rest of that list
    networks: !override
      - sandbox_network
    cap_drop: !override
      - ALL
    cap_add: !override
      - DAC_OVERRIDE
      - KILL
      - SETGID
      - SETUID
    devices: !reset []
    ports: !reset []
    depends_on: !reset []

networks:
  sandbox_network:
    driver: bridge
    internal: true
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: isolated
      com.docker.network.bridge.gateway_mode_ipv6: isolated
```

Where the override file already has an entry for the API, `networks` goes into that entry: a mapping
holds a key once. A name listed without a value takes its value from the project's `.env` file, so
the container gets the listed names and nothing else of that file (measured, section 9.6). Mind that
`docker compose config` prints every value it resolves, credentials included: where the stack serves,
validate with `docker compose config --quiet` and read the merged result as names (section 9.3).

**A deployment upgraded by image pins only.** A tool that upgrades a deployment by changing its image
pins and nothing else never brings this change. The governed Core deployment of this repository
(`tools/deploy/core-production.py`) is such a tool: it refuses any other change of the effective
configuration, so the change is made once, by hand, by the person who owns the deployment, and later
upgrades keep it because they change only the pins. Each such upgrade reports what the boundary
lacks (T031). The order there:

1. The new sandbox image through that tool, as for any release. From then on the shell runs in the
   runtime (INV-SBX-10), while the container still holds what it held.
2. The compose change, then `docker compose up -d --no-deps api sandbox` with the project name and
   files that the tool uses; the API restarts once.
3. The doctor (section 2.5) and the checks of section 9.3.
4. The credentials of section 9.4.

The change can also come before the new image: an image from before this change, given the new
settings, runs the code interpreter as before, but its computer shell cannot start, because it asks
Firejail for a network namespace and the new settings drop the capability that Firejail needs for one
(inferred from that image's code, not run). That closes the container's exposure before a release
carries the new image, at the cost of the computer shell until then; it is the decision of the person
who owns the deployment.

### 9.3 Checks

Where the stack serves, use only checks that read, and print names, never values. The doctor of
section 2.5 (`docker compose exec sandbox python -m sandbox.cli.doctor`) reports the boundary from
inside the container: the settings in it beyond the listed ones and the image's own, which of the
platform's other services resolve there and whether a route leads beyond its network; a `CHECK`
line says that it found something. The checks from outside are:

```
# Before the containers change: the merged configuration, as names (never print the output of
# `docker compose config` itself, which holds every resolved value).
docker compose config --format json | python3 -c 'import json, sys
s = json.load(sys.stdin)["services"]
print(sorted(s["sandbox"].get("environment") or {}), sorted(s["sandbox"]["networks"]), sorted(s["api"]["networks"]))
print({k: s["sandbox"].get(k) for k in ("env_file", "cap_add", "devices", "ports", "depends_on")})'
# The names the container holds: the listed ones and those the image sets.
docker inspect sandbox_api --format '{{range .Config.Env}}{{println .}}{{end}}' | cut -d= -f1 | sort
# The networks it joins: sandbox_network alone.
docker inspect sandbox_api --format '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}'
# Internal, with the isolated gateway mode.
docker network inspect <project>_sandbox_network --format '{{.Internal}} {{json .Options}}'
# The bridge has no IPv4 address on the host: no "inet" line (an "inet6 fe80::" line, the
# link-local address that a kernel with IPv6 on gives every interface, can remain).
ip -4 addr show dev "br-$(docker network inspect <project>_sandbox_network --format '{{.Id}}' | cut -c1-12)"
```

The boundary check of the CI job `image` (`apps/core/tests/sandbox_isolation/container_boundary.py`)
goes further: it puts canary values in place of every credential, starts containers, a listener on
the host and a stand-in API of its own, and takes its compose project down at the end. Run it on a
staging host of the same kind, **never on a host where the stack serves**. It refuses to start when
its compose project already has containers, and the fixed container names of the compose files
clash with a running stack anyway.

### 9.4 Credentials

A sandbox container that held the whole configuration file, with a shell outside the runtime (the
arrangement of this repository's compose files and generated configuration before this change),
let a shell command read every credential in that file and connect to the services on the shared
network. Where a deployment ran that arrangement, treat those credentials as exposed for the period
it served tenants: the database's, the cache's, the vector store's and the file share's, the signing
secrets, `ADMIN_API_KEY` and any provider key in the file. Rotate them **after** the new containers
serve, so the rotation is not exposed again. Whether a deployment ran it is for its operator to
check (T029).

### 9.5 Rollback

Going back means restoring the compose file, or the override file, from its copy and running
`docker compose up -d --no-deps api sandbox` again. The new image can stay: with the old settings it
is what the first step of the order in section 9.2 runs (the shell stays in the runtime, and the
container holds again what it held). An old image with the new settings cannot start its computer
shell (section 9.2). Going back brings back the exposure of section 9.4, so, as in section 5, it is a
decision of the person who owns the deployment. There is no switch that gives the shell a network:
that is T028.

### 9.6 Measured and inferred

| Statement | Status |
|---|---|
| The real-runtime suite (`apps/core/tests/sandbox_isolation`, now with the shell probes): in gVisor the shell has no network, none of the service's settings, no view of the host or of another workspace and no way to root; the expected failures document what Firejail and `none` do not hide | **Measured** on one Firecracker guest with all three runtimes (70 passed, 17 expected failures). The CI job `real runtimes` runs the same suite on every change |
| `internal: true` alone: no route to another network, to a published port or to the internet, and no outside name resolves; but a service of the host that listens on every address answers through the bridge's gateway address | **Measured**, Docker Engine 29.9.3 on one Firecracker guest (IPv6 off in its kernel) |
| With the isolated gateway mode the bridge has no address on the host, and that service does not answer | **Measured**, the same engine |
| On a kernel with IPv6 on, the bridge has no IPv4 address but keeps the link-local IPv6 address that the kernel gives every interface | **Measured** by the CI job `image` (Ubuntu 24.04 runner), 2026-12-18 |
| Nothing answers from the sandbox through that link-local address: Docker 26.0.2 and later turn IPv6 off on a container's interface in a network without IPv6 (its fix for CVE-2024-32473) | **Inferred** from Docker's advisory; the boundary check probes the address from the sandbox in the CI job `image` |
| The boundary check holds for the development compose file and for the platform's, and fails on four seeded regressions (a whole env file, a credential's name added to the list, the gateway mode taken away, the stack's shared network) | **Measured** on the same engine with a stand-in image; with the real image by the CI job `image` |
| The override file of section 9.2 gives the sandbox what the shipped compose files give it: no `env_file`, the listed names with their values from `.env` and nothing else of it, `sandbox_network` alone, no added capability, device, port or dependency; the API on both networks. `!reset` works whether the earlier file set the key or not, and on its string, list and mapping forms | **Measured** with Docker Compose 5.7.1 (`docker compose config` on stand-in projects with canary values) |
| Engine 27 refuses the isolated gateway mode and Engine 26 and older ignore it | **Inferred** from the engine's source and release notes, not run |
| The new image runs with the old container settings (the shell in the runtime); an image from before this change runs the code interpreter with the new settings but cannot start its shell | **Inferred** from the code of both images, not run |
| Docker Engine before 28.0, rootless Docker, Docker Desktop, a network with IPv6 turned on (`enable_ipv6`) | **Not run** |
| What a deployment with a compose file of its own runs | **Not verified** (T029 needs its operator) |

## 10. The coding sessions' egress proxy (2026-12-19)

Phase 2b of the coding agent ([016](../016-coding-agent/contracts/egress-and-abuse.md)) adds one
service to every compose file that the platform ships, `coding-egress`, which runs Core's code from
the API image on a network of its own, and gives the sandbox container one read-only mount of the
proxy's sockets (`coding_egress:/run/coding-egress:ro`) and one listed name
(`CODING_EGRESS_RUN_DIR`). The sandbox container stays on `sandbox_network` with nothing else; its
one way out is those sockets, through which only HTTPS downloads from public addresses pass, for the
coding sessions whose Run turns the allow-list on. Network is off until the operator turns it on.
The exact change for a deployment with a compose file of its own, its read-only checks, the
credentials (none to rotate) and the rollback are in
[016 clients-and-self-hosting.md](../016-coding-agent/contracts/clients-and-self-hosting.md),
section 4. An upgraded stack of the platform package needs the sandbox's mount by hand, because the
launcher's reconciliation adds no item to a list of an existing service (016 research E45). Since
016 T059 the API also mounts the proxy's control socket for Core
(`coding_egress_control:/run/coding-egress-control`), which the sandbox never does: Core opens each
session's socket there, and a stack whose API lacks that mount gives its sessions no network. Since
016 T058 the proxy's environment list also names `CODING_EGRESS_PRIVATE_ORIGINS` and
`CODING_EGRESS_PRIVATE_CA_FILE`, both empty by default, so a deployment that sets neither changes
nothing; one that lists private origins sets the first in `.env` (the API reads it as well) and puts
the CA file's mount and any internal name (`extra_hosts`) on the proxy in its own override. Its
read-only check is the proxy's start-up line that counts the private networks it reaches; its
rollback is to empty the setting and restart the API and the proxy.

## 11. The coding sessions' git proxy (2026-12-19)

Phase 2c of the coding agent ([016](../016-coding-agent/contracts/git-push.md)) adds one more
service to every compose file that the platform ships, `coding-git`, which runs Core's code from the
API image on a network of its own, and gives the sandbox container one read-only mount of the git
proxy's sockets (`coding_git:/run/coding-git:ro`) and one listed name (`CODING_GIT_RUN_DIR`). The
API mounts the proxy's control socket (`coding_git_control:/run/coding-git-control`), which the
sandbox never does. The sandbox container stays on `sandbox_network` with nothing else; its second
way out is those sockets, through which only each coding session's git traffic with its own
repository passes. Git is off until the operator registers a GitHub App, mounts its key and client
secret into the API alone and turns git on. The exact change for a deployment with a compose file of
its own, its read-only checks, the credentials (the app's key and client secret, which the operator
creates and can rotate in the app's settings) and the rollback are in
[016 clients-and-self-hosting.md](../016-coding-agent/contracts/clients-and-self-hosting.md),
section 4. An upgraded stack of the platform package needs the API's and the sandbox's mounts by
hand, as for section 10 (016 research E45). Since 016 T072 the git proxy's environment list also
names `CODING_GIT_GITHUB_URL`, `CODING_GIT_GITHUB_NETWORKS` and `CODING_GIT_GITHUB_CA_FILE`, all
empty by default, so a deployment that sets none keeps github.com and changes nothing; one whose
git host is a GHE.com subdomain or a GitHub Enterprise Server sets them in `.env` (the API reads
them as well) and puts the CA file's mount on the API and the git proxy, and any internal name
(`extra_hosts`), in its own override. Its read-only check is the git proxy's start-up line that
counts the server's networks it reaches; its rollback is to empty the settings and restart the API
and the git proxy, after which the links and bindings made on that host count for nothing.

## 12. The image holds no setuid program and no network tool (2026-12-26)

The sandbox image no longer installs Firejail (its package installs it setuid root), `nmap`,
`netcat`, `tcpdump`, `whois`, `traceroute`, `dnsutils`, `iputils-ping`, `net-tools`, `iproute2` or
`wget`, and no file in it keeps a setuid or setgid bit, the base image's `su` and `mount` among
them. Nothing that the service does uses them; `curl` stays. No compose file, setting or
credential changes, so a deployment has nothing to do but take the new image.

- **Who notices.** A development set-up that runs `SANDBOX_RUNTIME=firejail` behind the unsafe
  acknowledgement: the published image has no Firejail, so every execution is refused ("The
  firejail binary is not installed."). Build the image with
  `docker compose build --build-arg INSTALL_FIREJAIL=true sandbox`, or leave the runtime at
  gVisor. A script that someone runs inside the container by hand with one of the removed tools.
- **Read-only checks.** `docker compose exec sandbox printenv SANDBOX_RUNTIME` (empty or `gvisor`:
  nothing to do) and `docker compose exec sandbox python -m sandbox.cli.doctor`, which must report
  the runtime ready, as before.
- **Rollback.** Pin the sandbox image of the previous release.

## 13. The sandbox's own key (2026-12-27)

Nothing has to be done for a deployment to keep working: one whose compose file passes
`ADMIN_API_KEY` to the sandbox goes on as before, and so does one whose setup tool adds
`SANDBOX_SERVICE_KEY` to `.env` and to a compose file of its own. To take the administrator's key
out of the sandbox container (GAP-236), with a compose file of your own:

1. Upgrade the API and the sandbox images together, or the API first: an API of an earlier release
   does not take the new key.
2. Set `SANDBOX_SERVICE_KEY` in `.env` to 32 characters or more (`openssl rand -hex 32`); the API
   ignores a shorter one. The API reads it from `.env`.
3. In the sandbox service's `environment`, replace `- ADMIN_API_KEY` with `- SANDBOX_SERVICE_KEY`
   and run `docker compose up -d --no-deps api sandbox`.
4. Run `python -m sandbox.cli.doctor` in the sandbox container: it must not report a platform API
   key.
5. Rotate the administrator's key if the sandbox container held it while it served tenants.

A compose file that the platform ships passes `SANDBOX_SERVICE_KEY` only. A `.env` that you keep by
hand needs that setting before such a file replaces yours. To go back, restore the compose file.

## 14. What the service takes of its host (2026-12-30)

The shipped `sandbox` service has caps for all its runs together (research D18). A stack that `pdavid`
starts gets them at its next start, worked out from the machine. For a deployment with a compose file
of its own:

1. Take the sandbox image of this release first. With an earlier one, the kernel may end the service
   itself at the memory cap, and after a few quick ends the service stays down.
2. In the `sandbox` service:

   ```yaml
   cpu_shares: 512
   oom_score_adj: 500
   pids_limit: ${SANDBOX_SERVICE_PIDS_LIMIT:-8192}
   mem_limit: ${SANDBOX_SERVICE_MEMORY_LIMIT:-8g}
   cpus: ${SANDBOX_SERVICE_CPUS:-2}
   ```

   Set `SANDBOX_SERVICE_MEMORY_LIMIT` to about half of the machine's memory and `SANDBOX_SERVICE_CPUS`
   to about three quarters of its CPUs, never more than it has: Docker then does not start the
   container. A coding session may hold 2 GiB and a run of the Code Interpreter 1 GiB.
3. `docker compose up -d --no-deps sandbox`. It ends the runs and coding sessions at work.

- **Read-only checks.** The first line shows the five values, the last two in bytes and in billionths
  of a CPU (0 is no cap); the second what the runs use; the third says `true` once the kernel has
  ended a run at the cap. Where that happens in ordinary use, raise the cap or the host's memory.

  ```bash
  docker inspect sandbox_api --format '{{.HostConfig.CpuShares}} {{.HostConfig.OomScoreAdj}} {{.HostConfig.PidsLimit}} {{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}'
  docker stats --no-stream sandbox_api
  docker inspect sandbox_api --format '{{.State.OOMKilled}}'
  ```
- **Credentials.** None changes.
- **Rollback.** Set the memory and CPU names to `0`, or take the lines out, and start the service again.

## 15. The capabilities of the container, for a file from before 2026-12-18 (2027-01-02)

The container was given `SYS_ADMIN`, `/dev/fuse` and `seccomp:unconfined` until 2026-12-18. Since 2026-12-27 it has every
capability dropped but the four that the image's supervisor needs (section 9). `pdavid` takes an installation there by itself
where its file still says what was shipped. For a deployment with a compose file of its own:

1. In the `sandbox` service, take out `devices`, and write all of these together. Never `cap_drop` without `cap_add`: the
   supervisor then cannot start the service.

   ```yaml
   cap_drop: [ALL]
   cap_add: [DAC_OVERRIDE, KILL, SETGID, SETUID]
   security_opt: [seccomp:unconfined, apparmor:unconfined]
   ```
2. `docker compose up -d --no-deps sandbox`. It ends the runs and coding sessions at work.

- **Read-only checks.** The first line shows the four capabilities, `[ALL]`, no device and the two options; the second
  prints that the runtime is ready.

  ```bash
  docker inspect sandbox_api --format '{{.HostConfig.CapAdd}} {{.HostConfig.CapDrop}} {{.HostConfig.Devices}} {{.HostConfig.SecurityOpt}}'
  docker logs sandbox_api 2>&1 | grep 'Sandbox runtime ready'
  ```
- **Credentials.** None changes.
- **Rollback.** Put the lines of before back and start the service again.
