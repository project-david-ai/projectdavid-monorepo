# Tasks: Execution sandbox (Code Interpreter and computer shell isolation)

**Input**: Design documents from `/specs/013-execution-sandbox/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: this context is new: it was not part of the baseline. Phase 1 records what this
change delivered (done). Phase 2 (Convergence) holds one task per gap of this context; all eight
are closed. Four of them (GAP-21 to GAP-24) were first left open on purpose, because closing them
changes the default behaviour of the platform and the story forbade that before acceptance; on
2026-12-14 the maintainer decided that open gaps of that severity made no sense and asked for the
default to change, so they were closed in the same pull request. On 2026-12-18 the maintainer asked
for the computer shell and the sandbox container to be brought inside the context and fixed in one
pull request (GAP-48, GAP-49; T025, T026). The same work is ordered across
contexts in [001 tasks](../001-platform-baseline/tasks.md) under the id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Delivered with this change (done)

- [X] T001 Catalogue the context `sandbox` with INV-SBX-01 to INV-SBX-09 and PI-14 in `tests/invariants/invariants.yaml`
- [X] T002 [US3] The isolation seam in `apps/core/src/api/sandbox/services/isolation/`: `SandboxRuntime`, the three runtimes, the choice by `SANDBOX_RUNTIME`, the start-up check that records `failed` and refuses every execution, no fallback (INV-SBX-02)
- [X] T003 [P] [US1] The allowlisted environment and the closed gVisor specification (INV-SBX-01, INV-SBX-03)
- [X] T004 [P] [US2] The nine limits, the host watchdog with proportional-share memory, strict parsing of `SANDBOX_LIMIT_*`, fd-based workspace disposal, the handler's one ending for every outcome (INV-SBX-05, INV-SBX-06, INV-SBX-07, PI-14)
- [X] T005 [US3] The doctor (`python -m sandbox.cli.doctor`), the gVisor install in `apps/core/docker/sandbox/Dockerfile` (on by default since T015), the `SANDBOX_*` settings in the three `.env.example` files, the corrected sandbox sections of the two `SECURITY.md`
- [X] T006 [P] [US1] The proofs in `tests/invariants/test_sandbox.py`: 66 test functions, 130 cases, none an expected failure (the first version had 56 functions and 89 cases, 4 of them strict expected failures for the open gaps)
- [X] T007 [P] [US1] The probes against the real runtimes in `apps/core/tests/sandbox_isolation` and the unit tests `apps/core/tests/unit/test_sandbox_*.py`
- [X] T008 Required mutants M-SBX01-01 to M-SBX09-11 and M-PI14-01 to M-PI14-11 (98) in `tests/invariants/mutation/kill_list.yaml` (77 in the first version, 21 added when GAP-21 to GAP-24 were closed and the default was run in the real image)
- [X] T009 [P] [US4] The benchmark and compatibility harness `tools/sandbox-bench` and its measurements in [benchmarks.md](benchmarks.md)
- [X] T010 [P] [US5] [research.md](research.md), [threat-model.md](threat-model.md), [control-inventory.md](control-inventory.md), [cost-model.md](cost-model.md), [migration-plan.md](migration-plan.md), [architecture-note.md](architecture-note.md)
- [X] T011 The workflow `.github/workflows/sandbox-isolation.yml` that runs the real-runtime probes with gVisor and Firejail installed [its first run on a GitHub runner (2026-12-14) found a defect that the measuring machine hid: the runtime looked `runsc` up on the service's PATH but started it with the fixed PATH of runsc's own environment, so a `runsc` anywhere but `/usr/local/bin` was found by the start-up check and not by the launch; the Firejail probes passed there (31 passed, 13 expected failures). Fixed by starting runsc by the path that the check found (`GVisorRuntime._command`, three unit tests), and the self-test now reports a `runsc` that cannot be started as unavailable instead of crashing the doctor]
- [X] T012 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 66 test functions, 6 gaps registered and closed, 98 of 98
mutants killed, registry green.

## Phase 2: Convergence (remediation of registered gaps)

### Closed

- [X] T013 [US3] GAP-20 (medium): make the Firejail option list start (`--net=none`, no `--env`), run the real list once at start-up, refuse executions when it is rejected [done in `apps/core`, 2026-12-14: M-SBX08-01 to M-SBX08-06] (INV-SBX-08) (001: T052)
- [X] T014 [US2] GAP-25 (medium): remove a workspace that code made hostile (no permission bits, links, a tree deeper than the recursion limit) in the handler, the sweepers and the erasure drain, and report a removal that fails [done in `apps/core`, 2026-12-14: `workspace.remove_tree`, M-SBX07-01 to M-SBX07-08] (INV-SBX-07) (001: T053)
- [X] T015 [US1] GAP-21 (critical): make gVisor the default and generate it [done in `apps/core` and `packages/platform`, 2026-12-14: `DEFAULT_RUNTIME = "gvisor"` in `selection.py` (the retired `DISABLE_FIREJAIL` switch and the operating system choose nothing for the Code Interpreter), `SANDBOX_RUNTIME=gvisor` in the three `.env` examples, `docker_manager.py` and `start_orchestration.py`, the sandbox image installs the pinned, digest-checked `runsc` by default (`INSTALL_GVISOR=true`), every compose file is checked for the privileges that were measured, and the CI job `image` builds the image and starts it under the generated configuration; M-SBX02-01 to M-SBX02-03 and M-SBX09-01 to M-SBX09-08; the deployer's steps and the rollback are in [migration-plan.md](migration-plan.md)] (INV-SBX-09, INV-SBX-02) (001: T054)
- [X] T016 [US1] GAP-22 (high): stop the runtimes that share one uid, one `/tmp` and the workspaces of every tenant (`none`, Firejail) from being selectable by default or by a generated configuration [done in `apps/core`, 2026-12-14: they are refused unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds its full sentence, which no generated configuration contains; the sentence cannot be satisfied by `true`, `1` or the retired `DISABLE_FIREJAIL`; M-SBX02-10, M-SBX02-11, M-SBX04-06] (INV-SBX-04, INV-SBX-02) (001: T054)
- [X] T017 [US1] GAP-23 (high): keep the host's files, processes and the service's environment from generated code [done in `apps/core`, 2026-12-14: the runtimes that show the host are behind the same acknowledgement, say `UNSAFE SANDBOX` in the log at start-up and for every execution, and a refused configuration leaves the handler with no runtime, so the execution is refused in fixed words and nothing is started or left on disk; gVisor hides the host, shown by the probes; M-SBX02-12, M-SBX02-13, M-SBX04-07 to M-SBX04-09] (INV-SBX-04, INV-SBX-02) (001: T054)
- [X] T018 [US2] GAP-24 (medium): start every runtime with the hardened limits [done in `apps/core`, 2026-12-14: `LEGACY_LIMITS` is gone, every runtime starts from `HARDENED_LIMITS`, an operator can still raise or remove a limit, the limits that `none` and Firejail cannot enforce are named at start-up, and the probes show that the defaults reach Firejail and gVisor; M-SBX05-09, M-SBX05-10] (INV-SBX-05) (001: T054)
- [X] T025 [US6] GAP-48 (critical): run the computer shell in the sandbox of generated code [done in `apps/core`, 2026-12-18: each session starts `bash` through the configured runtime (`LaunchRequest.shell`; gVisor by default, in the closed sandbox of INV-SBX-03 with no network) with the allowlisted environment of INV-SBX-01 and a workspace of its own; commands reach the shell on its standard input with no terminal; a session is refused in fixed words when it asks for an elevated shell, when the configuration is refused or when the runtime failed its start-up check; the shell and its workspace are disposed of however the session ends; `sudo`, the sudoers rule and the shell's own Firejail call and network rules are gone from the image; M-SBX10-01 to M-SBX10-13, the unit tests `apps/core/tests/unit/test_sandbox_computer_shell.py` and the shell probes `apps/core/tests/sandbox_isolation/test_computer_shell.py` for the three runtimes] (INV-SBX-10) (001: T087)
- [X] T026 [US6] GAP-49 (high): give the sandbox container only what the sandbox reads and a network that only the API shares [done in `apps/core` and `packages/platform`, 2026-12-18: every compose file that the platform ships puts the sandbox on `sandbox_network` (internal, with the isolated gateway mode, shared only with the API), lists the twenty names that the sandbox reads in place of `env_file: .env` (`ADMIN_API_KEY` the one credential), publishes no port of it and drops `SYS_ADMIN` and `/dev/fuse`; the orchestration tooling no longer writes `DISABLE_FIREJAIL` and reads a name listed without a value as unset; M-SBX09-12, M-SBX09-13, M-SBX11-01 to M-SBX11-09; the CI job `image` runs `apps/core/tests/sandbox_isolation/container_boundary.py` for the development compose file and the one that the platform package starts] (INV-SBX-11, INV-SBX-09) (001: T088)

### Follow-ups that are not registered gaps

- [X] T019 The computer shell (`shell_session.py`) wraps its commands in its own Firejail call that still reads `DISABLE_FIREJAIL`; bring it behind the same seam [done 2026-12-18 by T025, which registered it as GAP-48; the generated configuration no longer carries `DISABLE_FIREJAIL`]
- [ ] T020 Measure the KVM-based options (gVisor on the `kvm` platform, Kata Containers, Firecracker) on a host with `/dev/kvm`, for the long-lived tier described in [architecture-note.md](architecture-note.md)
- [ ] T021 Check what the production sandbox container runs (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`), what its host kernel and user-namespace policy allow (run the doctor there before the upgrade), and, if it ran `none` until now, plan the credential rotation that the exposure calls for
- [ ] T022 Release ordering, a check at the release: the platform's compose files pin the rolling minor tag of the sandbox image (`1.72`), built before this change (no `runsc`, none of the new code). The release flow moves that pin and publishes the image in one candidate, and publishes the platform package only after every image tag is verified (read in `tools/release/` and `.github/workflows/release.yml`; the dry run `pin_core_images.py --version 1.73.0 --check` moves `:1.72` to `:1.73` in both base compose files); nothing for this change to hand-edit. At the release, confirm that the candidate shows the pin move and that `core-verified` finds the new sandbox image before `publish-python` runs. A deployment with its own compose file moves its own tag (T021)
- [ ] T023 Run the real-image check (CI job `image`) where the x86_64 Ubuntu 24.04 GitHub-hosted runner does not reach: an `aarch64` runner (the digest is pinned, nothing was run), an SELinux host, rootless Docker, Docker Desktop
- [ ] T024 Trim the sandbox container: gVisor needs `seccomp:unconfined` and `apparmor:unconfined` and neither `SYS_ADMIN` nor `/dev/fuse` (measured by the `image` job). The first half is done (2026-12-18, T026: the two are dropped). What is left: replace the two `unconfined` settings by profiles derived from Docker's defaults that allow what rootless runsc needs, and drop the capabilities that nothing in the container uses (INV-SBX-09 pins the settings, so the change is one catalogue entry and one test)
- [ ] T027 Give the sandbox a credential of its own that the API accepts for its internal sandbox routes and nothing else, in place of `ADMIN_API_KEY` (those routes accept an admin key today, so the one credential that the sandbox container holds is wider than it needs; INV-SBX-11 then names the new credential)
- [ ] T028 Give the computer shell the network of the coding agent's sandbox, now that the egress allow-list of [016-coding-agent](../016-coding-agent/tasks.md) (phase 2b) exists (2026-12-19): a socket of the egress proxy per shell session, opened for an owner whom the operator permits, which also changes the shell's "no network" in principle IX; until then the shell has no network and commands that download fail
- [ ] T029 Roll T025 and T026 out to a deployment that runs a compose file of its own: the sandbox on an internal network with the isolated gateway mode that only the API shares (Docker Engine 28.0 or later), the listed names in place of the whole configuration file, no `SYS_ADMIN` and no `/dev/fuse`, and the new sandbox image; run the doctor and the read-only checks there and the boundary check on a staging host of the same kind (never where the stack serves), and rotate the credentials that the sandbox container held if it held the whole configuration file until now (the steps are in [migration-plan.md](migration-plan.md), section 9.2: the change as an override file loaded after the deployment's own, the image first through the deployment's own upgrade path, then the compose change; under constitution v1.7.0 the control is in place for that deployment only once the checks of section 9.3 pass there)
- [ ] T030 Route the computer shell's viewer (`SHELL_SERVER_EXTERNAL_URL`) through the API or the reverse proxy: the development compose file no longer publishes the sandbox's port, so a browser outside the stack cannot reach the sandbox directly
- [ ] T031 Make the governed Core deployment (`tools/deploy/core-production.py`) check the sandbox's container boundary in the effective configuration that it already reads (`docker compose config --format json`, held in memory and never printed): the sandbox on a network of its own that is internal, has the isolated gateway mode and only the API shares, no `env_file`, no added capability or device and no port. The deployment changes only image pins and refuses any other change of the configuration, so a control that lives in the compose files never reaches the deployment that it upgrades (constitution v1.7.0, development workflow); with the check, an upgrade reports a missing boundary, and stops on one once the maintainer decides that the boundary is required
- [ ] T032 Let the doctor (`python -m sandbox.cli.doctor`) report the container boundary from inside the sandbox container, read-only and by names only: the names in the container's environment beyond the listed ones and the image's own, whether the platform's other services resolve there (they should not) and whether the container has a route beyond its own network, so that the checks of [migration-plan.md](migration-plan.md) section 9.3 take one command where the stack serves

**Checkpoint (2026-12-14)**: all ten invariants are enforced; GAP-20 to GAP-25 are closed and none
is encoded as an expected failure. The remaining work is the follow-ups above.

**Checkpoint (2026-12-18, computer shell and container)**: all twelve invariants (INV-SBX-01 to
INV-SBX-11, PI-14) are enforced, proved by 73 test functions (139 cases), none an expected failure;
GAP-48 and GAP-49 are closed, so all eight gaps of the context are; 122 of 122 sandbox mutants are
killed (the 24 new ones: M-SBX09-12, M-SBX09-13, M-SBX10-01 to M-SBX10-13, M-SBX11-01 to
M-SBX11-09). T019 is done and the first half of T024. Behaviour that changed: the computer shell has
no network, an elevated shell is refused, and the development compose file publishes no port of the
sandbox.

**Checkpoint (2026-12-18, constitution v1.7.0)**: INV-SBX-11 also finds every compose file and every
generator of one in the repository by itself, so a file added later cannot escape its checks (74 test
functions, 140 cases); 125 of 125 sandbox mutants are killed (M-SBX11-10 to M-SBX11-12 are new).
Section 9.2 of the migration plan gives a deployment with a compose file of its own the change as an
override file, the order, the checks, the rollback and the credentials (T029); T031 and T032 would
make the check part of the upgrade and of the doctor.

## Dependencies and execution order

- T013 to T018 are done. T015 to T018 were one decision (what the legacy runtimes become) and were
  made together.
- T019 to T024 are independent of the gaps. T022 is a check at the release of this change, T021 gates its
  rollout to a deployment. T019 is done by T025; the first half of T024 by T026.
- T027 to T030 follow T025 and T026. T029 gates their rollout to a deployment with a compose file of
  its own, as T021 does for the default runtime; T028 waits for the coding agent's egress proxy.
- T031 and T032 follow T029's first rollout and are independent of each other. T031 changes the
  governed deployment, so whether a missing boundary stops an upgrade is the maintainer's decision.

## Phase 2b of the coding agent (spec 016)

- [X] T033 Record the coding session's egress socket in this context: the session's directory of the egress proxy mounted alone and read-only at `/run/egress`, `--host-uds=open` for sessions with network only (`isolation/gvisor.py`, `isolation/base.py`), the sandbox container's read-only mount of the proxy's sockets and its listed `CODING_EGRESS_RUN_DIR`, and the sandbox container's one way out in FR-013 (016: T032, T035, T037; INV-COD-14) [done 2026-12-19: plan.md, spec.md and migration-plan.md section 10; no invariant of this context changes]

## Phase 2c of the coding agent (spec 016)

- [X] T034 Record the coding session's git socket in this context: the session's directory of the git proxy mounted alone and read-only at `/run/git`, `--host-uds=open` for sessions with network or git only (`isolation/gvisor.py`, `isolation/base.py`), the clone of a workspace in a one-off execution through a fetch-only socket, the sandbox container's read-only mount of the git proxy's sockets volume and its one listed name (`CODING_GIT_RUN_DIR`), and the migration plan's section 11; this context's invariants and mutants are unchanged (016: T067, T070) [done 2026-12-19]

## Phase 2a follow-ups of the coding agent (spec 016)

- [X] T035 Let the Code Interpreter's sweepers run beside live coding sessions: the sweeps of run workspaces and of leftover executions count the processes of live coding sessions as idle (`sweep_beside_coding_sessions` in `services/run_workspaces.py`), whose sandboxes mount only coding workspaces, and still wait for any other process, a Computer shell's included; INV-SBX-07 restated and proved by `test_the_code_interpreters_sweeps_run_beside_live_coding_sessions_only` with the mutants M-SBX07-09 to M-SBX07-11 (016: T053, research D73) [done 2026-12-19]

## Egress sockets opened by Core (spec 016 T059)

- [X] T036 Record that the sandbox service no longer opens a coding session's egress socket: Core opens it on the proxy's control socket for Core, in a volume that the sandbox container never mounts, and the admission's answer names it; the service mounts that socket's directory by its name only (`services/core_artifacts.py`, `services/coding/service.py`) and on its own control socket only reads refusals and closes sockets (`services/coding/egress.py`) (016: T059; INV-COD-14) [done 2026-12-19: plan.md and migration-plan.md section 10; no invariant of this context changes]

## The operator's private origins (spec 016 T058)

- [X] T037 Record that the egress proxy's sockets may also reach the operator's private origins (constitution 5.0.0): the sandbox container, its mounts and its network are unchanged; the proxy's rules let through exactly the origins' networks ahead of the refusing rules, proven on a real kernel in a network namespace (`apps/core/tests/sandbox_isolation/test_egress_rules.py`, in the probes job) (016: T058; INV-COD-15) [done 2026-12-19: spec.md, plan.md and migration-plan.md section 10; no invariant of this context changes]

## Explorer sub-runs (spec 016 T081)

- [X] T039 Record that a coding session may be an explorer's: the sandbox service keys it by the explorer's own Run beside the workspace's session, mounts the workspace read-only, gives it no network and no git whatever the admission's answer says, counts it under the Run that it explores for in its owner's session limit (at most 8 for one Run), and treats the workspace as in use while any session mounts it (`services/coding/service.py`, `services/coding/session.py`); the sandbox container, its mounts and its network are unchanged (016: T081; INV-COD-28) [done 2026-12-20: no invariant of this context changes]

## The owner's network credentials (spec 016 T047)

- [X] T040 Record that the egress proxy may add the owner's credential to a download (constitution 6.0.0): the sandbox container, its mounts and its network are unchanged; Core hands the credential to the proxy on the proxy's control socket, which the container never mounts, and the admission answer to the sandbox service (`network`, `hosts`, `socket`) names no host that has a credential and no value, so the session cannot hold or read one (016: T047; INV-COD-29, INV-COD-30) [done 2026-12-20: spec.md and plan.md; no invariant of this context changes]

## The operator's git host (spec 016 T072)

- [X] T038 Record that a coding session's git may name the deployment's git host when it is a GHE.com subdomain or a GitHub Enterprise Server: the admission answer and the clone request carry the host, which the sandbox service checks as an exact host name before the session's git configuration and the clone use it (`services/coding/git.py::valid_host`, `routers/coding.py`, `services/coding/service.py`, `services/coding/transfer_guest.py`); the sandbox container, its mounts and its network are unchanged, and the git proxy's rules let through exactly a server's listed networks (016: T072; INV-COD-26) [done 2026-12-19: spec.md, plan.md and migration-plan.md section 11; no invariant of this context changes]

## The outbound gateway (spec 017)

- [X] T041 Record that the coding proxies' shared code moved: the wall in a plane's own network namespace, the private origins and the host names now live in `outbound/`, the shared core of the outbound planes, which the coding egress proxy, the git proxy and the agent egress plane import, and no plane imports another (INV-ARC-04); the sandbox container, its mounts, its network and the proxies' sockets are unchanged, and the catalogue's code locations of INV-COD-14, INV-COD-15, INV-COD-19 and INV-COD-20 followed the move (017: T006, T007) [done 2026-12-20: no invariant of this context changes]

## What a sandbox holds (found with the check of a coding Run's work, spec 016)

- [X] T042 [US2] Charge a gVisor sandbox for the memory that it really holds: the watchdog asks the file in which the runtime keeps its programs' memory how much it holds, and adds what each process holds for itself (`services/isolation/watchdog.py::guest_bytes`, `::tree_charged_bytes`); a runtime without such a file is charged as before; GAP-101 registered and closed, INV-SBX-06 restated. One test function in `test_sandbox.py`, six required mutants (M-SBX06-12 to -17), and two probes for every runtime in `apps/core/tests/sandbox_isolation/test_limits.py`: shared memory past the limit is stopped, and a program that holds three quarters of it is left alone (001: T168) [done 2026-12-23]
- [X] T043 [US2] Look at the memory of every sandbox every half second (GAP-131; INV-SBX-06 restated; 016: T162): the watchdog polls memory and the size of the workspace apart, each at its own interval (`services/isolation/watchdog.py`). A coding session's was looked at every five seconds, after each walk through its workspace, and the sandboxes that fill a workspace or pack one had no watchdog. One test function in `test_sandbox.py`, two in `test_coding_agent.py`, seven required mutants (M-SBX06-18 to -22, M-COD03-07 and -08) (001: T180) [done 2026-12-23]
