# Implementation Plan: Execution sandbox (Code Interpreter and computer shell isolation)

**Branch**: `013-execution-sandbox` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/013-execution-sandbox/spec.md`

## Summary

Put one seam between the Code Interpreter's execution handler and the way untrusted code is
confined, so that the isolation runtime is a configuration choice that is checked at start-up and
never weakened silently. Three runtimes sit behind it: `gvisor`, the default and the only runtime
that separates tenants and hides the host, hardened by default; `firejail`, the legacy wrapper,
repaired so that it can start; and `none`. The last two do not separate tenants or hide the host, so
generated code runs in them only behind an explicit, loudly named acknowledgement meant for local
development. Make the rules of the sandbox executable: 21 invariants (20 on the three aggregates, 1
process), proved by 122 test functions and guarded by 219 required mutants, with every registered gap
of the context closed (GAP-20 to GAP-25, GAP-48, GAP-49, GAP-101, GAP-131, GAP-200 to GAP-207, GAP-236, GAP-237, GAP-252, GAP-255, GAP-278). The computer shell runs through the same seam
(INV-SBX-10), and the container of the sandbox service holds only the settings that the service
reads and shares a network with the API alone (INV-SBX-11); both were added on 2026-12-18 at the
maintainer's request. The default changed in this work (on the maintainer's decision
of 2026-12-14): the generated configuration and the sandbox image select and ship gVisor, every
runtime starts from the hardened limits, and a host that cannot run gVisor refuses executions
instead of running them unisolated. What a deployer does to upgrade, and how to roll back, is in
[migration-plan.md](migration-plan.md). The shared method is recorded in
[001 research](../001-platform-baseline/research.md); the runtime evaluation is
[research.md](research.md).

## Technical Context

**Language/Version**: Python 3.11 for the sandbox service and the suite; gVisor `runsc` release
20261207.4 (Apache-2.0), installed in the sandbox image by default (`INSTALL_GVISOR=true`)

**Primary Dependencies**: `apps/core/src/api/sandbox/services/isolation/` (`base`, `policy`,
`environment`, `selection`, `watchdog`, `workspace`, `legacy`, `gvisor`), the operator tool
`apps/core/src/api/sandbox/cli/doctor.py`, `code_execution_service.py`, `core_artifacts.py`,
`run_workspaces.py`, `account_drain.py`; the `runsc` binary (in the image) and, for the development
runtimes only, `firejail` on the host; neither binary is needed by the offline suite

**Storage**: files only: one workspace directory per execution under `account_executions/`, one
runtime state directory per service user for gVisor (rootfs skeletons, bundles, `runsc` state)

**Testing**: pytest (`tests/invariants/test_sandbox.py`, offline and fast), probes against the real
runtimes (`apps/core/tests/sandbox_isolation`, skipped where a runtime is absent, required in CI by
`SANDBOX_ISOLATION_REQUIRED=1`), unit tests (`apps/core/tests/unit/test_sandbox_*.py`), the benchmark harness
(`tools/sandbox-bench`), the required kill list (`python mutation/run_kill_list.py --context
sandbox`), and the CI job `image` of the workflow `sandbox-isolation`, which builds the sandbox
image from the repository, loads the AppArmor profile that the repository ships for runsc and starts
the image under the generated configuration (start-up check, probes, and a refusal without the
profile)

**Target Platform**: Linux for the hardened runtime (x86_64 measured, aarch64 pinned and untested);
the sandbox service container

**Project Type**: service inside a web application

**Performance Goals**: a trivial execution under gVisor in under 0.1 s (measured 0.071 s p50 on the
benchmark machine); the context's 203 invariant cases in about two minutes and its 216 mutants in
about two (79 s was measured for 125 of them, as an unprivileged user on four cores).

**Constraints**: preserve the WebSocket protocol and the file infrastructure; no dedicated compute
per tenant; no permanent VM per customer; a runtime that cannot start refuses executions and never
falls back to a weaker one; no real credential in a test (canary values only)

**Scale/Scope**: 3 aggregates, 3 runtimes, 9 limits, 21 invariants, 22 gaps (all closed), 216
mutants; two surfaces run untrusted code through the seam (the Code Interpreter and the computer
shell)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.2.0, which this work amends (see the Sync Impact Report in that file); rechecked against
v1.6.0, which the computer shell and container work of 2026-12-18 amends, against v1.7.0,
which adds a rule to the development workflow for controls that live in deployment configuration,
against v2.0.0 (2026-12-19), which names the coding session of spec 016 in principle IX, and
against v3.0.0 (the same day), which gives that session the egress proxy's socket and names the
sandbox container's one way out, against v4.0.0 (the same day), which gives a session the git
proxy's socket and names the container's second way out, against v5.0.0 (the same day), which
lets the egress proxy's sockets reach the operator's private origins too, and against v6.0.0
(2026-12-20), which lets the egress proxy add the owner's own credential to a download from the
host that it was stored for. Rechecked on 2026-12-26 against v8.0.0: principles II, V and IX are
unchanged since v6.0.0, and the code of `dev` at e0e16e4 was read again; the shortfalls found were
made tasks of [tasks.md](tasks.md), Phase 3, and are built since. Rechecked on 2026-12-30 against v8.3.0,
with the bounds of an output and of the service's share of its host (principle XII, since v8.1.0) and the
removal of what a shell left behind (principle II); it passes.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-SBX-04: every runtime that can be selected without the acknowledgement separates tenants; GAP-22 and GAP-23 closed |
| II Erasure fenced and durable | Passes | INV-SBX-07: the erasure drain removes hostile trees and refuses while a workspace is left, and what a shell left behind goes without an erasure (GAP-252 closed); INV-SBX-12: it waits for the drained account's own work only (GAP-200 closed) |
| III Aggregates own their invariants | Passes | the runtime, the limits and the workspace are decided in the isolation seam, not in the handler |
| IV Evidence append-only and verifiable | Not applicable | no evidence records |
| V Secrets never leave, errors say nothing | Passes | INV-SBX-01 (allowlist), PI-14 (fixed words), INV-SBX-09 (the generated configuration selects an isolating runtime; GAP-21 closed), INV-SBX-10 (the computer shell gets the allowlist too) and INV-SBX-11 (the container holds only what the sandbox reads) enforced |
| VI Outbound access policy-gated | Not applicable here | the sandbox has no network (principle IX); the outbound policy governs the platform's own fetches |
| VII One published language | Passes | the WebSocket frames are unchanged |
| VIII Invariants are executable | Passes | 21 of 21 invariants proved, 216 required mutants, each killed on the day that it was added: 179 on 2026-12-26, the 11 of INV-SBX-17 and INV-SBX-18 on 2026-12-27, those of INV-SBX-19 and INV-SBX-20 on 2026-12-29, five of INV-SBX-07 and nine of INV-SBX-20 on 2026-12-30. A release build's arguments are read from the workflows (FR-014, T054) |
| IX Untrusted code in a disposable least-privilege sandbox | Passes | INV-SBX-01 to 11, 14, 15 and 17 and PI-14 hold as catalogued and the registered gaps are closed (a shell's limits, a client that does not read, uploads: T046, T047, T051). Hardening still open: the two `unconfined` profiles (T024) |
| XII What a caller sizes has a bound | Passes | INV-SBX-14, INV-SBX-16 (one owner's programs, shells and saved workspaces), INV-SBX-19 (what the model reads of an output) and INV-SBX-20 (the service's share of its host, with a default for each bound; GAP-255 closed) |

Version 1.6.0 adds two rules to IX: the computer shell's commands run in the same sandbox, with no
elevated shell, and the sandbox's container holds only what the service reads and shares a network
only with the API.

Version 1.7.0 adds a rule to the development workflow, and this work meets it: a control that lives
in deployment configuration reaches every compose file that the repository ships, with a check that
finds those files by itself (INV-SBX-11 searches the tree since then, M-SBX11-10 to M-SBX11-12), and
a deployment that keeps a compose file of its own gets the exact change, read-only checks, the
rollback and the credentials to rotate from the migration plan (sections 9.2 to 9.5); the control is
in place there only once those checks pass.

Version 2.0.0 changes IX for the coding session of [016](../016-coding-agent/plan.md): a sandbox of
this context's seam that lives for one attempt of an Agent Mode Run instead of one execution, under
gVisor only (`launch_session`, which every other runtime refuses), with the allowlisted
environment, no network and bounded limits; its rules are the coding context's (INV-COD-02,
INV-COD-05, PI-16). The Code Interpreter's one-off execution and the computer shell are unchanged,
and so are this context's invariants and mutants; the erasure drain now closes the owner's coding
sessions first and runs beside the other owners' sessions (016 research D41).

Version 3.0.0 changes IX for that session's network ([016](../016-coding-agent/contracts/egress-and-abuse.md)):
a session whose Run turns the allow-list on gets one socket of the platform's egress proxy, its
session's directory mounted alone and read-only at `/run/egress`, and gVisor's `--host-uds=open`,
which only such sessions get; the runtime's own network stays off. The sandbox container gains the
proxy's sockets volume, read-only, and one listed name (`CODING_EGRESS_RUN_DIR`), and stays on its
internal network: its one way out is those sockets, through which only HTTPS downloads from public
addresses pass (INV-COD-14 in the context `coding`; the search of INV-SBX-11 for compose files is
shared with it). The Code Interpreter's one-off execution and the computer shell keep no network
(T028), and this context's invariants and mutants are unchanged. Since T036 (016 T059) the sandbox
service no longer opens a session's socket: Core opens it on a control socket in a volume that the
sandbox container never mounts, and the service mounts the socket that the admission names, by its
name only, and on its own control socket only reads refusals and closes sockets.

Version 4.0.0 changes IX for that session's pushes ([016](../016-coding-agent/contracts/git-push.md)):
a session whose Run asks for git, and whose workspace is the clone of a repository that its owner
bound, gets one socket of the platform's git proxy, its session's directory mounted alone and
read-only at `/run/git`, beside the egress socket or without it, and gVisor's `--host-uds=open`;
the runtime's own network stays off. A workspace is cloned in a one-off execution whose only way
out is a socket of the git proxy that can only fetch. The sandbox container gains the git proxy's
sockets volume, read-only, and one listed name (`CODING_GIT_RUN_DIR`), and never mounts the proxy's
control socket or the files of the operator's app: its second way out is those sockets, through
which only each session's git traffic with its own repository passes, within bounds (INV-COD-19 and
INV-COD-23 in the context `coding`; the search of INV-SBX-11 for compose files is shared with them).
This context's invariants and mutants are unchanged.

Version 5.0.0 changes IX's sentence on the container for the operator's private origins (016 T058):
the egress proxy's sockets also forward HTTPS downloads from an origin that the operator listed with
its own private networks, at addresses inside those networks only. The sandbox container, its mounts
and its network do not change; the proxy's own rules let through exactly those networks, ahead of the
rules that refuse every other private range (INV-COD-15 in the context `coding`, proven on a real
kernel by `apps/core/tests/sandbox_isolation/test_egress_rules.py`). This context's invariants and
mutants are unchanged.

The operator's git host (016 T072, the same day) needs no amendment: the sandbox container, its
mounts and its network do not change. The sandbox service carries the deployment's git host from
Core's admission answer and clone request to the session's git configuration and the clone (an
exact host name, checked again by the service), and the git proxy's own rules let through exactly
the networks that the operator listed for a GitHub Enterprise Server, ahead of the rules that
refuse every other private range (INV-COD-26 in the context `coding`). This context's invariants
and mutants are unchanged.

Version 6.0.0 changes IX's sentence on the egress proxy for the owner's network credentials (016
T047): the proxy may add the one credential that a session's owner stored for the exact host of a
tunnel, after every check. The sandbox container, its mounts and its network do not change, and the
credential never reaches it: Core hands the credential to the proxy on the proxy's own control
socket, which the container never mounts, and the answer that Core gives the sandbox service names
no host that has one (INV-COD-29 and INV-COD-30 in the context `coding`). This context's invariants
and mutants are unchanged.

Principle IX is new with this work and was widened when the gaps were closed (constitution
v1.2.0): the default runtime is the isolating one, a runtime that does not isolate runs generated
code only behind an explicit acknowledgement, and every runtime is bounded by default. No existing
principle covers the isolation of code that a model writes: VI governs the platform's own outbound
fetches, and I to V govern what the service layer checks, none of which applies to code that acts
on the operating system directly. The amendments are justified in the constitution's Sync Impact
Report.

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
├── migration-plan.md        # upgrade guide: what a deployer does, acceptance criteria, rollback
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
apps/core/src/api/sandbox/cli/doctor.py         # operator tool: what the runtime can do on this host, which setting stops it, runsc's logs (--debug)
apps/core/src/api/sandbox/services/code_execution_service.py   # the handler: environment, limits, disposal, fixed words
apps/core/src/api/sandbox/services/shell_session.py   # the computer shell: one bash per session through the same runtime (INV-SBX-10)
apps/core/src/api/sandbox/services/{core_artifacts,run_workspaces,account_drain}.py   # workspaces, sweepers (a run's, a one-off execution's, a shell's), erasure drain
apps/core/src/api/entities_api/services/tool_output.py   # what the model reads of one output (INV-SBX-19)
apps/core/src/api/sandbox/routers/v1.py         # the execute, computer and account-drain routes; services/room_manager.py, one shell per room
apps/core/src/api/entities_api/routers/{sandbox_auth_router,files_router}.py   # admission, the tokens and the artifact routes (data-model.md)
apps/core/docker/sandbox/Dockerfile             # gVisor install (INSTALL_GVISOR=true by default), pinned digest; no network tool, no setuid or setgid file; Firejail only with INSTALL_FIREJAIL=true (FR-012)
apps/core/docker/sandbox/supervisord.conf       # starts the service, again however often it ends (INV-SBX-20)
apps/core/docker/sandbox/apparmor/sandbox-runsc # host AppArmor profile: user namespaces for the image's runsc and nothing else
apps/core/docker-compose.dev.example.yml, packages/platform/docker-compose.yml (and its packaged copy), apps/core/src/api/entities_api/cli/generate_docker_compose.py   # the sandbox container's measured settings, its own network and its listed settings (INV-SBX-11)
apps/core/.env.example, apps/core/env.example, packages/platform/projectdavid_platform/.env.example   # SANDBOX_RUNTIME=gvisor
apps/core/src/api/entities_api/cli/docker_manager.py, packages/platform/projectdavid_platform/start_orchestration.py   # the generated defaults; the platform's start also caps the service by the machine (INV-SBX-20)
apps/core/tests/unit/test_sandbox_*.py          # unit tests of the seam, the gVisor specification and workspace disposal
apps/core/tests/sandbox_isolation/              # probes against the real runtimes, the computer shell's included, and container_boundary.py (the container on a real Docker engine)
tools/sandbox-bench/                            # benchmark and compatibility harness
.github/workflows/sandbox-isolation.yml         # the real-runtime probes, and the sandbox image under the generated configuration with the shipped AppArmor profile
tests/invariants/test_sandbox.py                # the proofs
tests/invariants/mutation/kill_list*.yaml       # M-SBX01-01 to M-SBX20-13 and M-PI14-01 to M-PI14-11
```

**Structure Decision**: the isolation code lives in one package beside the handler, so that the
handler depends on a small interface (`SandboxRuntime.launch`) and a runtime can be replaced or
added (a microVM runtime, see [architecture-note.md](architecture-note.md)) without touching it.
The proofs live in the shared suite under `tests/invariants/`; the probes that need a real runtime
live with the sandbox's own tests so that they run where `runsc` and Firejail can be installed.

## Complexity Tracking

| Departure | Why it is needed |
|---|---|
| Edits under `apps/core` and `packages/platform` although the root `AGENTS.md` still says `apps/` and `packages/` are not edited | the legacy repositories are archived and this monorepo is the source of truth since the cutover; earlier convergence work (the gap-closure and the empty-turn fix) edited these directories the same way. The rule in `AGENTS.md` and the matching line in the constitution's workflow section are stale and are left for the maintainer to correct |
| A new workflow `sandbox-isolation.yml` instead of a job in `ci.yml` | a change to `ci.yml` runs every package's CI including all core image builds; the probes need `runsc` and Firejail installed and a sysctl, which no other job needs |
| A new principle IX in the constitution, widened once | see the Constitution Check above |
| The computer shell lost its network and its elevated mode, and the development compose file its published sandbox port, in the pull request that closed GAP-48 and GAP-49 | the maintainer asked for the exposure to be fixed at once (2026-12-18); downloads come back with the coding agent's egress allow-list (T028); the viewer came back through the API's relay (T030, 2026-12-27) |
| The default behaviour changed in one pull request, not in steps | the first version of this work kept the default and left GAP-21 to GAP-24 open by decision; the maintainer then decided (2026-12-14) that open gaps of that severity made no sense and asked for the default to change. The upgrade guide and the rollback are therefore part of the change |

Beyond those, the shared decisions in [001 plan](../001-platform-baseline/plan.md#complexity-tracking)
apply.
