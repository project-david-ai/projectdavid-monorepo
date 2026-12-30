# Quickstart: the execution sandbox

How to prove it, check a host and a compose file, switch it on and measure it. Setup for the
invariant suite is in [001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_sandbox.py                       # 199 passed, none expected to fail
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context sandbox     # 216 mutants (179 took about ten minutes)
```

Run the kill list as an unprivileged user, as CI does: one mutant (M-SBX07-02) removes the step that
makes a directory without permission bits accessible, and a user that is root never needs it.
No real credential is involved: the tests use canary values only.

## 2. The probes against the real runtimes

```bash
# Firejail and gVisor installed; a scratch directory outside /tmp, /var and the home directory
export SANDBOX_ISOLATION_BASE=/srv/sandbox-isolation
SANDBOX_ISOLATION_REQUIRED=1 python -m pytest apps/core/tests/sandbox_isolation -q
```

The suite includes the computer shell's probes (`test_computer_shell.py`): the same questions asked
of a shell that each runtime starts. Run it as an ordinary user with a clean environment, for example
`env -i PATH=/usr/bin:/bin HOME=... python -m pytest ...`: Firejail refused both the `nobody` user and
an environment of 256 variables or more in these runs.

Without `SANDBOX_ISOLATION_REQUIRED=1` a runtime that is not installed skips its probes. The `none`
runtime is the negative control: it must leak, which proves that the probes can see a leak (its
probes, like Firejail's, are expected failures that say which property the runtime lacks). The
workflow `.github/workflows/sandbox-isolation.yml` runs this with both runtimes installed, and a
second job builds the sandbox image, loads the repository's AppArmor profile for runsc (section 3)
and starts the image under the generated configuration: the start-up check, the gVisor probes, and a
check that without the profile it refuses instead of falling back. It also prints which container
and host settings gVisor starts under, and runsc's own error lines for the ones it does not.

## 3. Check a host before switching

```bash
python -m sandbox.cli.doctor                      # the default runtime; add --json for machines
```

It reports the kernel, user-namespace restrictions, cgroup delegation, the platform and what the
runtime enforces, runs one throwaway sandbox as a self-test, and exits non-zero when the runtime is
not ready. When gVisor is not ready it names the setting that applies (`hint:` lines: Docker's
AppArmor profile or seccomp filter, the host's restriction on user namespaces) and `--debug` keeps
runsc's own logs of the self-test and prints their error lines.

On a host that restricts unprivileged user namespaces (Ubuntu 24.04 and later), install the profile
that lets runsc create them before the first start; it is the narrow alternative to switching the
restriction off for the whole host (the reasons and the measurements are in
[migration-plan.md](migration-plan.md), section 2.4):

```bash
sudo install -m 0644 apps/core/docker/sandbox/apparmor/sandbox-runsc /etc/apparmor.d/sandbox-runsc
sudo apparmor_parser -r -W /etc/apparmor.d/sandbox-runsc
docker exec --user sandboxuser sandbox_api python -m sandbox.cli.doctor --debug
```

## 3a. Check the container's boundary (CI or a test machine)

The compose files give the sandbox container only the settings that the sandbox reads and a network
that only the API shares (INV-SBX-11). The boundary check shows that a real Docker engine (28.0 or
later) does what they say, as the CI job `image` runs it:

```bash
cd apps/core
cp .env.example .env                       # the configuration a new installation gets
export COMPOSE_FILE=docker-compose.dev.example.yml COMPOSE_PROJECT_NAME=sbxci
docker compose build sandbox
python tests/sandbox_isolation/container_boundary.py environment   # canaries: only ADMIN_API_KEY arrives
python tests/sandbox_isolation/container_boundary.py network       # nothing answers but its own network
```

`--file`, `--env-file`, `--sandbox-image` and `--project-name` check another compose file, such as
the one the platform package starts. The check starts containers, a listener on the host and a
stand-in API of its own, and takes its compose project down at the end, so it refuses to start when
that project already has containers. Never run it on a host where the stack serves: the read-only
checks for such a host are in [migration-plan.md](migration-plan.md), section 9.3.

## 4. Run it, and go back

gVisor is the default: there is nothing to switch on. The sandbox image installs the pinned release
(checked against a SHA-512) and the generated `.env` says `SANDBOX_RUNTIME=gvisor`.

```bash
# build the sandbox image (INSTALL_GVISOR defaults to true; runsc lands in /opt/gvisor, linked from /usr/local/bin)
docker build -f apps/core/docker/sandbox/Dockerfile apps/core

# in the sandbox service's environment (already in the generated .env)
SANDBOX_RUNTIME=gvisor
SANDBOX_LIMIT_MEMORY_MB=2048        # optional: any of the nine limits (0 removes one on purpose)
```

For local development on a machine that cannot run gVisor, name the runtime and acknowledge what it
does not guard (never on a shared deployment; no generated file contains this line):

```bash
SANDBOX_RUNTIME=none
SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE=generated-code-can-reach-the-host-and-other-tenants
```

An unknown value, an unacknowledged unsafe runtime, a malformed limit or a runtime that cannot
start makes the service refuse every execution in fixed words instead of running unsandboxed, and
`python -m sandbox.cli.doctor` says why. `DISABLE_FIREJAIL=true` no longer selects anything, for
the Code Interpreter or for the computer shell, which runs in the same runtime and is refused in the
same way. What a deployer checks before the upgrade, and how to go back, is in
[migration-plan.md](migration-plan.md).

## 5. Measure it

```bash
python tools/sandbox-bench/bench.py all --out results/ --base /srv/sbx-bench
```

The harness records the machine next to every result, so a number can be traced to the hardware
that produced it. Compare with [benchmarks.md](benchmarks.md) and redo the arithmetic of
[cost-model.md](cost-model.md) with your own figures.

## Where things are

| What | Where |
|---|---|
| The seam, the runtimes, the limits | `apps/core/src/api/sandbox/services/isolation/` |
| The handler | `apps/core/src/api/sandbox/services/code_execution_service.py` |
| The computer shell | `apps/core/src/api/sandbox/services/shell_session.py` |
| The routes, admission and artifacts | `apps/core/src/api/sandbox/routers/v1.py`; Core's `routers/sandbox_auth_router.py` and `routers/files_router.py` ([data-model.md](data-model.md)) |
| The compose files that start the sandbox | `apps/core/docker-compose.dev.example.yml`, `packages/platform/docker-compose.yml` and its packaged copy, the generator `apps/core/src/api/entities_api/cli/generate_docker_compose.py` |
| The container's boundary check | `apps/core/tests/sandbox_isolation/container_boundary.py` |
| Invariant proofs | `tests/invariants/test_sandbox.py` |
| What a shell that ended with its server left behind | swept by the server (INV-SBX-07); its log says `Residual shell workspace sweep: removed=N failed=N` when there was anything |
| Real-runtime probes | `apps/core/tests/sandbox_isolation/` |
| Unit tests | `apps/core/tests/unit/test_sandbox_*.py` |
| Required mutants | `tests/invariants/mutation/kill_list*.yaml` (`M-SBX*`, `M-PI14-*`) |
| Decisions and evidence | [research.md](research.md), [threat-model.md](threat-model.md), [control-inventory.md](control-inventory.md) |
