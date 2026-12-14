# Quickstart: the execution sandbox

How to prove it, check a host, switch it on and measure it. Setup for the invariant suite is in
[001 quickstart](../001-platform-baseline/quickstart.md).

## 1. The proofs that run everywhere (seconds)

```bash
cd tests/invariants
python -m pytest test_sandbox.py                       # 82 passed, 4 xfailed (the open gaps)
python -m pytest test_registry.py                      # catalogue, tests, kill list and specs agree
python mutation/run_kill_list.py --context sandbox     # 77 mutants, about 45 s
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
runtime is the negative control: it must leak, which proves that the probes can see a leak. The
workflow `.github/workflows/sandbox-isolation.yml` runs this with both runtimes installed.

## 3. Check a host before switching

```bash
python -m sandbox.cli.doctor --runtime gvisor     # add --json for machines
```

It reports the kernel, user-namespace restrictions, cgroup delegation, the platform and what the
runtime enforces, runs one throwaway sandbox as a self-test, and exits non-zero when the runtime is
not ready.

## 4. Switch it on (opt-in; the default is unchanged)

```bash
# build the sandbox image with the pinned gVisor release (checked against a SHA-512)
docker build --build-arg INSTALL_GVISOR=true -f apps/core/docker/sandbox/Dockerfile apps/core

# in the sandbox service's environment
SANDBOX_RUNTIME=gvisor
SANDBOX_LIMIT_MEMORY_MB=2048        # optional: any of the nine limits (0 removes one on purpose)
```

An unknown value, a malformed limit or a runtime that cannot start makes the service refuse every
execution in fixed words instead of running unsandboxed. To go back, unset `SANDBOX_RUNTIME` (or set
it to `firejail`) and restart the service.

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
