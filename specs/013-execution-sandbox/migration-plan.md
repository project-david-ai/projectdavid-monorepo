# Migration plan: from today's sandbox to a hardened one

The story forbids replacing production before the hardened sandbox is accepted, so the path is
incremental and every step can be undone with a configuration change. The mechanism is the
runtime seam ([plan.md](plan.md)); the rule that governs each step is that **the default does not
change until a maintainer accepts the step's criteria**. Steps 0 and 1 are done by this change;
steps 2 to 6 are proposals for the maintainer, with the figures from [benchmarks.md](benchmarks.md)
and [cost-model.md](cost-model.md).

## Step 0: make the existing path honest (done, default unchanged)

- The Firejail wrapper could not start any code (GAP-20); it now starts, is checked once at start-up,
  and a broken Firejail refuses work instead of running unsandboxed.
- Disposal that hostile code could block (GAP-25) cannot be blocked any more, in the handler, the
  sweepers and the erasure drain.
- Environment allowlist, fixed words, process-group kill, one ending for every outcome (PI-14).
- No default changes: with `SANDBOX_RUNTIME` unset the choice is still `DISABLE_FIREJAIL=true` to
  `none`, otherwise Firejail; the legacy runtimes still have no limits.

## Step 1: ship the hardened runtime dark (done, opt-in)

- gVisor behind `SANDBOX_RUNTIME=gvisor`, hardened limits by default for that runtime only.
- The image installs `runsc` only with `--build-arg INSTALL_GVISOR=true` (pinned release and
  SHA-512); nothing changes for an image built without it.
- Tests: the invariants run in every CI run, the real-runtime probes and the benchmark harness run
  on demand and in the workflow `sandbox-isolation`.

## Step 2: look before switching (needs the maintainer, no code)

1. Check what the production sandbox container sets today (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`).
   If it is `none`, generated code runs there with the privileges of the service (GAP-21), and the
   credentials that service holds should be treated as exposed to any tenant's code: rotate them
   once the hardened runtime is in place, not before, so the rotation is not undone by the next
   run.
2. Run `python -m sandbox.cli.doctor --runtime gvisor` in the sandbox container on
   each host class. It reports user-namespace restrictions, cgroup delegation and the platform, and
   runs a throwaway self-test.
3. Run `tools/sandbox-bench/bench.py` on that hardware with a sample of real programs, to replace
   the compatibility set and the assumed inputs of the cost model.

## Step 3: canary

- Run `SANDBOX_RUNTIME=gvisor` on a staging deployment, then on a small share of production
  sandbox replicas (the choice of which replicas is a deployment decision outside this change).
- Compare against the other replicas: the rate of executions that end in an error, p50 and p95 time
  to first output, executions stopped by a limit, executions stopped by the memory watchdog that a
  tenant would not expect.
- Tune `SANDBOX_LIMIT_*` from the observations. There is no report-only mode for limits yet; a
  limit that is set is enforced, so tune on the canary, not on the fleet.

## Step 4: flip the default for new installations (closes GAP-21)

Acceptance criteria, proposed (the maintainer owns the thresholds):

| # | Criterion | Evidence |
|---|---|---|
| A1 | The doctor reports `ready` on every host class in use | doctor output |
| A2 | The `sandbox-isolation` workflow is green with both runtimes installed | workflow run |
| A3 | The tenants' own programs pass: the compatibility set plus a sample of real programs | benchmark harness |
| A4 | Over seven days of canary the error rate is within half a percentage point of the other replicas, and no execution within its limits was stopped by the watchdog | canary metrics |
| A5 | p95 total time of a trivial execution is below 0.25 s (measured here: 0.081 s) | canary metrics |
| A6 | Rollback was exercised: `SANDBOX_RUNTIME` set back and the service restarted, no data migration | the exercise |
| A7 | A security review of the gVisor privileges the container needs | review |

Then the generated configuration (the `.env` examples, the CLI defaults, the orchestration tooling)
selects `SANDBOX_RUNTIME=gvisor`, `none` stays for local development only and the start-up warning
that says so stays. INV-SBX-09 turns from violated to enforced and its strict expected failure turns
into a pass, which forces the catalogue to change in the same pull request.

## Step 5: retire or harden the legacy runtimes (closes GAP-22, GAP-23, GAP-24)

Once nothing in production selects them: either remove `none` and Firejail from the selectable
runtimes for multi-tenant deployments, or give each execution its own user and private mounts and
the hardened limits. The choice is the maintainer's: removing a selectable runtime changes behaviour
for operators who chose it, and starting the legacy runtimes with limits can stop a program that
runs today.

## Step 6: separate the execution workers from the control plane

The sandbox service still holds the credentials it uses to upload artifacts and to authenticate. The
guest never sees them (INV-SBX-01), but the process that holds them runs on the same host as the
guest. Proposed, not done: (a) use only the scoped, per-run upload tokens, so the sandbox holds no
long-lived platform key; (b) run the sandbox on hosts that have no route to the database or to
Core's internal interfaces beyond the two calls it needs; (c) give the host's role no permissions
beyond those calls. This is the point at which the worker pool becomes a fleet that can be scaled to
demand independently of the rest.

## Step 7: a tier for long-lived agents

The AWS agent runtime has two tiers ([architecture-note.md](architecture-note.md)): Firecracker
microVMs for short-lived agents (up to 8 hours) and EC2 instances for long-lived ones (up to 14
days). The sandbox layer stays inside both. For the instance tier, where several agents share an
instance and its filesystem, a microVM-based `SandboxRuntime` (Kata or Firecracker, on hosts with
KVM) would give each execution its own guest kernel. That needs the measurements of T020 first.

## Rollback

Every step before the default flip is a configuration change: set `SANDBOX_RUNTIME` back (or unset
it) and restart the sandbox service. No data migrates, no schema changes, the WebSocket protocol is
the same under every runtime. A deployment that flipped the default can pin
`SANDBOX_RUNTIME=firejail` or `none` explicitly; an explicit name always wins (INV-SBX-02).
