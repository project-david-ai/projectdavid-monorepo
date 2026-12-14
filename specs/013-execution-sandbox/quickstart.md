# Quickstart: the execution sandbox

How to prove it, check a host, switch it on and measure it. Setup for the invariant suite is in
[001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_sandbox.py                       # 130 passed, none expected to fail
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context sandbox     # 98 mutants, about 60 s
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
`python -m sandbox.cli.doctor` says why. `DISABLE_FIREJAIL=true` no longer selects anything for
the Code Interpreter. What a deployer checks before the upgrade, and how to go back, is in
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
| Invariant proofs | `tests/invariants/test_sandbox.py` |
| Real-runtime probes | `apps/core/tests/sandbox_isolation/` |
| Unit tests | `apps/core/tests/unit/test_sandbox_*.py` |
| Required mutants | `tests/invariants/mutation/kill_list.yaml` (`M-SBX*`, `M-PI14-*`) |
| Decisions and evidence | [research.md](research.md), [threat-model.md](threat-model.md), [control-inventory.md](control-inventory.md) |
