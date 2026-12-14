# Tasks: Execution sandbox (Code Interpreter isolation)

**Input**: Design documents from `/specs/013-execution-sandbox/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: this context is new: it was not part of the baseline. Phase 1 records what this
change delivered (done). Phase 2 (Convergence) holds one task per gap of this context: the two gaps
that the change closed, and the four that stay open on purpose because closing them changes the
default behaviour of the platform, which the story forbids before acceptance. The same work is
ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under the id given as
"001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US5)

## Phase 1: Delivered with this change (done)

- [X] T001 Catalogue the context `sandbox` with INV-SBX-01 to INV-SBX-09 and PI-14 in `tests/invariants/invariants.yaml`
- [X] T002 [US3] The isolation seam in `apps/core/src/api/sandbox/services/isolation/`: `SandboxRuntime`, the three runtimes, the choice by `SANDBOX_RUNTIME`, the start-up check that records `failed` and refuses every execution, no fallback (INV-SBX-02)
- [X] T003 [P] [US1] The allowlisted environment and the closed gVisor specification (INV-SBX-01, INV-SBX-03)
- [X] T004 [P] [US2] The nine limits, the host watchdog with proportional-share memory, strict parsing of `SANDBOX_LIMIT_*`, fd-based workspace disposal, the handler's one ending for every outcome (INV-SBX-05, INV-SBX-06, INV-SBX-07, PI-14)
- [X] T005 [US3] The doctor (`python -m sandbox.cli.doctor`), the opt-in gVisor install in `apps/core/docker/sandbox/Dockerfile`, the commented `SANDBOX_*` settings in the three `.env.example` files, the corrected sandbox sections of the two `SECURITY.md`
- [X] T006 [P] [US1] The proofs in `tests/invariants/test_sandbox.py`: 56 test functions, 89 cases, 4 of them strict expected failures for the open gaps
- [X] T007 [P] [US1] The probes against the real runtimes in `apps/core/tests/sandbox_isolation` and the unit tests `apps/core/tests/unit/test_sandbox_*.py`
- [X] T008 Required mutants M-SBX01-01 to M-SBX08-06 and M-PI14-01 to M-PI14-11 (77) in `tests/invariants/mutation/kill_list.yaml`
- [X] T009 [P] [US4] The benchmark and compatibility harness `tools/sandbox-bench` and its measurements in [benchmarks.md](benchmarks.md)
- [X] T010 [P] [US5] [research.md](research.md), [threat-model.md](threat-model.md), [control-inventory.md](control-inventory.md), [cost-model.md](cost-model.md), [migration-plan.md](migration-plan.md), [architecture-note.md](architecture-note.md)
- [X] T011 The workflow `.github/workflows/sandbox-isolation.yml` that runs the real-runtime probes with gVisor and Firejail installed [its first run on a GitHub runner (2026-12-14) found a defect that the measuring machine hid: the runtime looked `runsc` up on the service's PATH but started it with the fixed PATH of runsc's own environment, so a `runsc` anywhere but `/usr/local/bin` was found by the start-up check and not by the launch; the Firejail probes passed there (31 passed, 13 expected failures). Fixed by starting runsc by the path that the check found (`GVisorRuntime._command`, three unit tests), and the self-test now reports a `runsc` that cannot be started as unavailable instead of crashing the doctor]
- [X] T012 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 56 test functions, 6 gaps registered (2 closed, 4 open and
encoded as strict expected failures), 77 of 77 mutants killed, registry green.

## Phase 2: Convergence (remediation of registered gaps)

### Closed

- [X] T013 [US3] GAP-20 (medium): make the Firejail option list start (`--net=none`, no `--env`), run the real list once at start-up, refuse executions when it is rejected [done in `apps/core`, 2026-12-14: M-SBX08-01 to M-SBX08-06] (INV-SBX-08) (001: T052)
- [X] T014 [US2] GAP-25 (medium): remove a workspace that code made hostile (no permission bits, links, a tree deeper than the recursion limit) in the handler, the sweepers and the erasure drain, and report a removal that fails [done in `apps/core`, 2026-12-14: `workspace.remove_tree`, M-SBX07-01 to M-SBX07-08] (INV-SBX-07) (001: T053)

### Open by decision (the story forbids replacing production before acceptance)

- [ ] T015 [US1] GAP-21 (critical): generate `SANDBOX_RUNTIME=gvisor` (or make gVisor the default) in the `.env` examples, the CLI defaults and the orchestration tooling, and keep `none` for local development only [needs the maintainer: the acceptance criteria and the rollback are in [migration-plan.md](migration-plan.md); a first step that changes no default is to check what production runs] (INV-SBX-09) (001: T054)
- [ ] T016 [US1] GAP-22 (high): stop the legacy runtimes that remain selectable (`none`, Firejail) from sharing one uid, one `/tmp` and the workspaces of every tenant: retire them for multi-tenant use, or give each execution its own user and private mounts [needs the maintainer: removing a selectable runtime changes behaviour for operators who chose it] (INV-SBX-04) (001: T054)
- [ ] T017 [US1] GAP-23 (high): keep the host's files, processes and the service's environment from the code under the legacy runtimes [needs the maintainer: the same decision as GAP-22] (INV-SBX-04) (001: T054)
- [ ] T018 [US2] GAP-24 (medium): start the legacy runtimes with the hardened limits instead of none [needs the maintainer: a default limit can stop a program that runs today, so it needs a period in which the limit is reported and not enforced] (INV-SBX-05) (001: T054)

### Follow-ups that are not registered gaps

- [ ] T019 The computer shell (`shell_session.py`) wraps its commands in its own Firejail call that still reads `DISABLE_FIREJAIL`; bring it behind the same seam
- [ ] T020 Measure the KVM-based options (gVisor on the `kvm` platform, Kata Containers, Firecracker) on a host with `/dev/kvm`, for the long-lived tier described in [architecture-note.md](architecture-note.md)
- [ ] T021 Check what the production sandbox container runs (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`) and, if it runs `none`, plan the credential rotation that the exposure calls for

**Checkpoint (2026-12-14)**: INV-SBX-01 to INV-SBX-03, INV-SBX-06 to INV-SBX-08 and PI-14 are
enforced; INV-SBX-04 and INV-SBX-05 are partial (the legacy runtimes) and INV-SBX-09 is violated
(the generated configuration); GAP-20 and GAP-25 are closed; GAP-21 to GAP-24 are open by decision
and are encoded as four strict expected failures.

## Dependencies and execution order

- T013 and T014 are done and independent of each other.
- T015 depends on the acceptance criteria of the migration plan; T016 to T018 are one decision
  (what the legacy runtimes become) and are best made together with T015.
- T019 to T021 are independent of the gaps.
