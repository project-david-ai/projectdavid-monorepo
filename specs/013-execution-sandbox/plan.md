# Implementation Plan: Execution sandbox (Code Interpreter isolation)

**Branch**: `013-execution-sandbox` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/013-execution-sandbox/spec.md`

## Summary

Put one seam between the Code Interpreter's execution handler and the way untrusted code is
confined, so that the isolation runtime is a configuration choice that is checked at start-up and
never weakened silently. Three runtimes sit behind it: `none` (development), `firejail` (the legacy
wrapper, repaired so that it can start) and `gvisor` (opt-in, hardened by default). Make the rules
of the sandbox executable: 10 invariants (9 on the three aggregates, 1 process), proved by 53 test
functions and guarded by 77 required mutants, with two gaps closed and four registered. Nothing
replaces production: the default selection and the legacy runtimes' lack of limits are unchanged
(GAP-21 to GAP-24) until the maintainer accepts the migration plan. The shared method is recorded
in [001 research](../001-platform-baseline/research.md); the runtime evaluation is
[research.md](research.md).

## Technical Context

**Language/Version**: Python 3.11 for the sandbox service and the suite; gVisor `runsc` release
20261207.4 (Apache-2.0) as the opt-in binary

**Primary Dependencies**: `apps/core/src/api/sandbox/services/isolation/` (`base`, `policy`,
`environment`, `selection`, `watchdog`, `workspace`, `legacy`, `gvisor`), the operator tool
`apps/core/src/api/sandbox/cli/doctor.py`, `code_execution_service.py`, `core_artifacts.py`,
`run_workspaces.py`, `account_drain.py`; the `firejail` and `runsc` binaries on the host, neither
needed by the offline suite

**Storage**: files only: one workspace directory per execution under `account_executions/`, one
runtime state directory per service user for gVisor (rootfs skeletons, bundles, `runsc` state)

**Testing**: pytest (`tests/invariants/test_sandbox.py`, offline and fast), probes against the real
runtimes (`apps/core/tests/sandbox_isolation`, skipped where a runtime is absent, required in CI by
`SANDBOX_ISOLATION_REQUIRED=1`), unit tests (`apps/core/tests/unit/test_sandbox_*.py`), the benchmark harness
(`tools/sandbox-bench`), the required kill list (`python mutation/run_kill_list.py --context
sandbox`)

**Target Platform**: Linux for the hardened runtime (x86_64 measured, aarch64 pinned and untested);
the sandbox service container

**Project Type**: service inside a web application

**Performance Goals**: a trivial execution under gVisor in under 0.1 s (measured 0.071 s p50 on the
benchmark machine); the context's 89 invariant cases in about 5 s and its 77 mutants in about 45 s

**Constraints**: preserve the WebSocket protocol and the file infrastructure; no dedicated compute
per tenant; no permanent VM per customer; no production replacement before acceptance; no real
credential in a test (canary values only)

**Scale/Scope**: 3 aggregates, 3 runtimes, 9 limits, 10 invariants, 6 gaps (2 closed, 4 open), 77
mutants

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.1.0, which this work amends (see the Sync Impact Report in that file).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes for gVisor; open for the legacy runtimes | INV-SBX-04 partial: GAP-22 (high) and GAP-23 (high) |
| II Erasure fenced and durable | Passes | INV-SBX-07: the erasure drain removes hostile trees and refuses while a workspace is left |
| III Aggregates own their invariants | Passes | the runtime, the limits and the workspace are decided in the isolation seam, not in the handler |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes; the generated configuration does not | INV-SBX-01 (allowlist) and PI-14 (fixed words) enforced; GAP-21 (critical) open |
| VI Outbound access policy-gated | Not applicable here | the sandbox has no network (principle IX); the outbound policy governs the platform's own fetches |
| VII One published language | Passes | the WebSocket frames are unchanged |
| VIII Invariants are executable | Passes | 10 of 10 invariants proved (2 partial, 1 violated with registered gaps), 77 of 77 mutants killed |
| IX Untrusted code in a disposable least-privilege sandbox | Partial | INV-SBX-01 to 09 and PI-14; GAP-21 to GAP-24 open by decision |

Principle IX is new with this work. No existing principle covers the isolation of code that a model
writes: VI governs the platform's own outbound fetches, and I to V govern what the service layer
checks, none of which applies to code that acts on the operating system directly. The amendment is
justified in the constitution's Sync Impact Report.

## Project Structure

### Documentation (this feature)

```text
specs/013-execution-sandbox/
├── spec.md                  # what the sandbox promises
├── plan.md                  # this file
├── research.md              # runtime evaluation and decisions
├── data-model.md            # ExecutionSandbox, SandboxWorkspace, IsolationPolicy, configuration
├── threat-model.md          # actors, assets, trust boundaries, threats, what is not covered
├── control-inventory.md     # every control, by runtime, with its proof
├── benchmarks.md            # measured latency, memory, density, compatibility
├── benchmarks/              # the raw JSON of those measurements
├── cost-model.md            # what it costs; measured, vendor-published and estimated inputs
├── migration-plan.md        # incremental path, acceptance criteria, rollback
├── architecture-note.md     # the sandbox relative to AgentCore microVMs and EC2 instances
├── quickstart.md            # how to run it, check it and benchmark it
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

### Source Code (repository root)

```text
apps/core/src/api/sandbox/services/isolation/   # the seam: base, policy, environment, selection, watchdog, workspace, legacy, gvisor
apps/core/src/api/sandbox/cli/doctor.py         # operator tool: what the selected runtime can do on this host
apps/core/src/api/sandbox/services/code_execution_service.py   # the handler: environment, limits, disposal, fixed words
apps/core/src/api/sandbox/services/{core_artifacts,run_workspaces,account_drain}.py   # workspaces, sweepers, erasure drain
apps/core/docker/sandbox/Dockerfile             # opt-in gVisor install (INSTALL_GVISOR=true), pinned digest
apps/core/tests/unit/test_sandbox_*.py          # unit tests of the seam, the gVisor specification and workspace disposal
apps/core/tests/sandbox_isolation/              # probes against the real runtimes
tools/sandbox-bench/                            # benchmark and compatibility harness
.github/workflows/sandbox-isolation.yml         # runs the real-runtime probes with gVisor and Firejail installed
tests/invariants/test_sandbox.py                # the proofs
tests/invariants/mutation/kill_list.yaml        # M-SBX01-01 to M-SBX08-06 and M-PI14-01 to M-PI14-11
```

**Structure Decision**: the isolation code lives in one package beside the handler, so that the
handler depends on a small interface (`SandboxRuntime.launch`) and a runtime can be replaced or
added (a microVM runtime, see [architecture-note.md](architecture-note.md)) without touching it.
The proofs live in the shared suite under `tests/invariants/`; the probes that need a real runtime
live with the sandbox's own tests so that they run where `runsc` and Firejail can be installed.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Edits under `apps/core` although the root `AGENTS.md` still says `apps/` and `packages/` are not edited | the legacy repositories are archived and this monorepo is the source of truth since the cutover; earlier convergence work (the gap-closure and the empty-turn fix) edited these directories the same way. The rule in `AGENTS.md` and the matching line in the constitution's workflow section are stale and are left for the maintainer to correct |
| A new workflow `sandbox-isolation.yml` instead of a job in `ci.yml` | a change to `ci.yml` runs every package's CI including all core image builds; the probes need `runsc` and Firejail installed and a sysctl, which no other job needs |
| A new principle IX in the constitution | see the Constitution Check above |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
