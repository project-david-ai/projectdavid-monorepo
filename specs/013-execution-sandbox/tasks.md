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
- [ ] T020 Measure the KVM-based options (gVisor on the `kvm` platform, Kata Containers, Firecracker) on a host with `/dev/kvm`, for the long-lived tier described in [architecture-note.md](architecture-note.md) [2026-12-26: still needed; the repository holds no KVM measurement]
- [ ] T021 Check what the production sandbox container runs (`DISABLE_FIREJAIL`, `SANDBOX_RUNTIME`), what its host kernel and user-namespace policy allow (run the doctor there before the upgrade), and, if it ran `none` until now, plan the credential rotation that the exposure calls for [2026-12-26: still needed; the operator's check, which nothing in the repository can show. Release builds were configured without gVisor from c4ca317 (2026-12-16) to 1f9fd12 (2026-12-17), one more thing to look for there]
- [X] T022 Release ordering, a check at the release: the platform's compose files pin the rolling minor tag of the sandbox image (`1.72`), built before this change (no `runsc`, none of the new code). The release flow moves that pin and publishes the image in one candidate, and publishes the platform package only after every image tag is verified (read in `tools/release/` and `.github/workflows/release.yml`; the dry run `pin_core_images.py --version 1.73.0 --check` moves `:1.72` to `:1.73` in both base compose files); nothing for this change to hand-edit. At the release, confirm that the candidate shows the pin move and that `core-verified` finds the new sandbox image before `publish-python` runs. A deployment with its own compose file moves its own tag (T021) [2026-12-26: obsolete; the release it waited for is past (both platform compose files pin 1.88, moved by the release flow). The registry was not inspected]
- [ ] T023 Run the real-image check (CI job `image`) where the x86_64 Ubuntu 24.04 GitHub-hosted runner does not reach: an `aarch64` runner (the digest is pinned, nothing was run), an SELinux host, rootless Docker, Docker Desktop [2026-12-26: still needed; the `image` job runs on x86_64 Ubuntu only and release builds are `linux/amd64` only]
- [ ] T024 Trim the sandbox container: gVisor needs `seccomp:unconfined` and `apparmor:unconfined` and neither `SYS_ADMIN` nor `/dev/fuse` (measured by the `image` job). The first half is done (2026-12-18, T026: the two are dropped). What is left: replace the two `unconfined` settings by profiles derived from Docker's defaults that allow what rootless runsc needs [the capabilities are done 2026-12-27: every shipped compose file drops all of them and takes back DAC_OVERRIDE, KILL, SETGID and SETUID, which the image's supervisor uses; measured with the image: the start-up check is ready, coding sessions start, the gVisor probes pass inside the container and it stops at once. The two profiles are still needed: they need a host with AppArmor to measure]
- [X] T027 Give the sandbox a credential of its own that the API accepts for its internal sandbox routes and nothing else, in place of `ADMIN_API_KEY` (those routes accept an admin key today, so the one credential that the sandbox container holds is wider than it needs; INV-SBX-11 then names the new credential) [done 2026-12-27: `SANDBOX_SERVICE_KEY`, accepted on the internal sandbox routes only and generated by the setup tools; the shipped compose files hand it to the sandbox in place of `ADMIN_API_KEY`, and a deployment that still passes that key works as before. To take it out of a compose file of your own: migration-plan.md, section 13 (INV-SBX-17, GAP-236)]
- [ ] T028 Give the computer shell the network of the coding agent's sandbox, now that the egress allow-list of [016-coding-agent](../016-coding-agent/tasks.md) (phase 2b) exists (2026-12-19): a socket of the egress proxy per shell session, opened for an owner whom the operator permits, which also changes the shell's "no network" in principle IX; until then the shell has no network and commands that download fail [2026-12-26: still needed; a shell is launched with no proxy socket; the constitution says the shell keeps no network, so it needs the maintainer's amendment first]
- [ ] T029 Roll T025 and T026 out to a deployment that runs a compose file of its own: the sandbox on an internal network with the isolated gateway mode that only the API shares (Docker Engine 28.0 or later), the listed names in place of the whole configuration file, no `SYS_ADMIN` and no `/dev/fuse`, and the new sandbox image; run the doctor and the read-only checks there and the boundary check on a staging host of the same kind (never where the stack serves), and rotate the credentials that the sandbox container held if it held the whole configuration file until now (the steps are in [migration-plan.md](migration-plan.md), section 9.2: the change as an override file loaded after the deployment's own, the image first through the deployment's own upgrade path, then the compose change; under constitution v1.7.0 the control is in place for that deployment only once the checks of section 9.3 pass there) [2026-12-26: still needed; an operator's step that the repository cannot show]
- [X] T030 Route the computer shell's viewer (`SHELL_SERVER_EXTERNAL_URL`) through the API or the reverse proxy: the development compose file no longer publishes the sandbox's port, so a browser outside the stack cannot reach the sandbox directly [done 2026-12-27: the API relays `/ws/computer` for a viewer's ticket and the shipped defaults of `SHELL_SERVER_EXTERNAL_URL` name the API or its proxy; a `.env` of an earlier release keeps its address until its operator changes it (INV-SBX-18, GAP-237)]
- [X] T031 Make the governed Core deployment (`tools/deploy/core-production.py`) check the sandbox's container boundary in the effective configuration that it already reads (`docker compose config --format json`, held in memory and never printed): the sandbox on a network of its own that is internal, has the isolated gateway mode and only the API shares, no `env_file`, no added capability or device and no port. The deployment changes only image pins and refuses any other change of the configuration, so a control that lives in the compose files never reaches the deployment that it upgrades (constitution v1.7.0, development workflow); with the check, an upgrade reports a missing boundary, and stops on one once the maintainer decides that the boundary is required [2026-12-26: still needed; `tools/deploy/core-production.py` checks no sandbox boundary, and the session that owns that file has it; the doctor of T032 makes the same checks from inside the container] [done 2026-12-27: the deployment reports each missing control before it changes anything, and goes on; `tools/tests/test_core_deployment.py`. Whether it stops is still the maintainer's decision]
- [X] T032 Let the doctor (`python -m sandbox.cli.doctor`) report the container boundary from inside the sandbox container, read-only and by names only: the names in the container's environment beyond the listed ones and the image's own, whether the platform's other services resolve there (they should not) and whether the container has a route beyond its own network, so that the checks of [migration-plan.md](migration-plan.md) section 9.3 take one command where the stack serves [done 2026-12-26: `python -m sandbox.cli.doctor` reports, by names only, settings beyond the listed ones, services of the platform that resolve and routes beyond the container's network; a test keeps its list of names equal to what the service reads]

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

## Phase 3: Convergence (2026-12-26)

The code of `dev` at e0e16e4 read against the spec, the plan and constitution 8.0.0. Paths are under
`apps/core/src/api/sandbox/` unless they say otherwise. "Probe" means that the behaviour was run;
"read" means that the whole path was read and not run.

- [X] T044 HIGH [US2] Let an account's drain wait for that account's work only. `services/account_drain.py:92` refuses while any socket or task of any owner exists, `routers/v1.py:229` adds every room (a viewer's idle socket, `v1.py:174`, is one), and the execute socket waits for its first frame with no timeout (`v1.py:87`), so one tenant holds every account's erasure at 409 for as long as it keeps a socket open, and a busy service holds it without anyone meaning to (read; `apps/core/tests/unit/test_sandbox_account_drain.py:50` pins the refusal). Count sockets, tasks and processes per owner, end or wait for the drained owner's own, and bound the wait for the first frame. Done when a test drains owner A while owner B holds a viewer socket and runs code, the drain succeeds and B's work is untouched, and while A's own work runs it does not (FR-018, FR-006; constitution II) [done 2026-12-26, GAP-200, INV-SBX-12: work is counted per owner (`services/account_drain.py`), viewers of the drained account are closed, nothing starts for it once its drain began, and the first frame has a 30 s limit; M-SBX12-01 to M-SBX12-07]
- [X] T045 HIGH [US4] Run the code that was sent. `services/code_execution_service.py:102-118` turns every `^` into `**` and removes every non-ASCII character from the whole program, string literals included: `print(5 ^ 3)` prints 125, `"café 東京"` becomes `"caf "`, the pattern `r"^ab"` becomes `r"**ab"`, and files that the program writes carry the altered text (probe). Strip only a surrounding Markdown fence; repair typographic quotes, if at all, only when the program does not parse as sent. Done when those three programs give Python's own results, with a test and a required mutant (FR-017, FR-010) [done 2026-12-26, GAP-201, INV-SBX-13: `services/code_execution_service.py` takes away a surrounding fence only and repairs only a program that does not parse; the `print()` wrapping is gone; M-SBX13-01 to M-SBX13-04]
- [X] T046 MEDIUM [US6] Apply the limits to the computer shell. `services/shell_session.py:309-317` counts output only while a command is pending, so what a background process prints afterwards is forwarded without a limit (probe: a cap of 1 MiB, 8,000,052 characters delivered); no wall-time limit is applied to a command, only the fixed idle timer (`:58-60`, `:570-574`; probe: a limit of 2 s, `sleep 5` ran to its end); each chunk becomes a task of its own with no backpressure (`:377`, `:390`); and the idle path harvests while the shell still runs (`:584-587`). Done when both probes stop at the limit with the limit's words, output that nobody reads cannot grow the service's memory, and the idle path stops the shell before it harvests, with tests and required mutants (FR-005, FR-012; INV-SBX-05, INV-SBX-06, INV-SBX-10) [done 2026-12-26, GAP-202, INV-SBX-14: a command ends at the wall-time limit, output counts from each command on, sends are awaited and bounded, the idle path stops the shell before the harvest; M-SBX14-01 to M-SBX14-05]
- [X] T047 MEDIUM [US2] End an execution at its wall-time limit whatever its client does. `services/code_execution_service.py:305-331` checks the deadline only between lines and sends with no timeout, so a client that stops reading keeps the program, the lock of its run's workspace and the sandbox busy (probe: a limit of 2 s, still running after 8 s). Done when a send that blocks cannot outlast the limit and the probe ends at it (FR-005; INV-SBX-05) [done 2026-12-26, GAP-203, INV-SBX-14: every send is bounded and a limit stops the program before the client is told; M-SBX14-06]
- [X] T048 MEDIUM [US4] Deliver a long line. `services/code_execution_service.py:314-316` reads output with `StreamReader.readline`, whose 64 KiB bound turns one longer line into `System Error`, though the output limit is 16 MiB (probe). Done when a line of 100 KiB without a line break arrives whole (FR-005, FR-010) [done 2026-12-26, GAP-204, INV-SBX-14: output is read in pieces, a line up to 128 KiB arrives in one message; M-SBX14-08]
- [X] T049 MEDIUM [US4] Remove or name the silent-output limit. `services/code_execution_service.py:307` and `:343` end any execution that prints nothing for 30 s and answer `System Error`; it is in no setting and no spec, and the 300 s wall limit is out of a quiet program's reach (probe: `time.sleep(40)` failed at 30.0 s). Done when such a program runs to its end, or the bound is one of the policy's limits with words of its own (FR-005) [done 2026-12-26, GAP-204, INV-SBX-14: the 30 s limit on silence is removed, the wall-time limit is the only one; M-SBX14-07]
- [X] T050 MEDIUM [US6] Say what was not returned. `services/shell_session.py:474-497` considers only the top of the workspace and skips a file over 50 MiB with a log line, `:520-522` logs a failed upload, and the workspace is then removed; `services/code_execution_service.py:365` skips subdirectories the same way. The client and the model are told nothing (probe: a 57 MiB file and `sub/inner.txt` vanished). Done when the client is told, by name, of every file that was not returned and why, or files in subdirectories are returned (FR-015) [done 2026-12-26, GAP-205, INV-SBX-15: every file that is not returned is named with its reason (`services/harvest.py`); M-SBX15-01, -02, -06, -07]
- [X] T051 MEDIUM [US2] Bound what an execution or a harvest uploads. `services/shell_session.py:524-527` uploads every file at once (probe: 401 uploads in flight) and `services/code_execution_service.py:365-400` uploads any number one after another, after the wall-time limit has ended. Done when the number of files and the uploads in flight are bounded and the client is told what was left (constitution IX, "output") [done 2026-12-26, GAP-205, INV-SBX-15: at most 100 files an execution or harvest, four uploads at a time in a shell; M-SBX15-03 to -05]
- [X] T052 MEDIUM [US2] Bound what one owner can hold at once. Neither route (`routers/v1.py:59`, `:147`) counts an owner's executions or shells, and run workspaces of up to 1 GiB each stay 24 hours with no total per owner; only coding sessions and workspaces are bounded (016). The threat model (R10) leaves it to an application policy that no context owns (read). Needs the maintainer's decision on the numbers and the owner of the rule. Done when a second tenant still gets a sandbox while the first one is at its bound [done 2026-12-26 with generous defaults that an operator may replace: 8 programs, 4 computer shells and 10 GiB of saved run workspaces for each owner (GAP-206; INV-SBX-16; M-SBX16-01 to -06)]
- [X] T053 MEDIUM [US6] Take the root-capable and unused programs out of the image. `apps/core/docker/sandbox/Dockerfile:56` installs Firejail, which its distribution package installs setuid root, in the default image whose runtime is gVisor, and `:70-75` installs `nmap`, `netcat`, `tcpdump`, `whois`, `traceroute` and `dnsutils`, which the service never runs (read; the setuid bit seen in the Ubuntu package, the image's Debian package not opened). Done when the CI job `image` finds no setuid or setgid file that the image's own build added, and no tool that nothing uses (FR-012, INV-SBX-10) [done 2026-12-26, GAP-207: the tools and `wget`, `iputils-ping`, `net-tools` and `iproute2` are gone, every setuid and setgid bit is taken away, Firejail needs `INSTALL_FIREJAIL=true`, and the CI job reads the built image; M-SBX10-30 to M-SBX10-34. The job itself has not run: no image was built here]
- [X] T054 MEDIUM [US3] Prove that a release build keeps gVisor. INV-SBX-09's test reads the Dockerfile's default (`tests/invariants/test_sandbox.py:2151-2157`) and no workflow, which is where 1f9fd12 had to remove `INSTALL_GVISOR=false` (`.github/workflows/release.yml`, `_core.yml`). Done when putting that argument back in either workflow fails the suite (FR-014) [done 2026-12-26: no workflow or action under `.github` may name `INSTALL_GVISOR` or `INSTALL_FIREJAIL`; M-SBX09-30 and M-SBX09-31 put the argument back in each workflow and are killed]
- [X] T055 LOW [US4] Remove `services/signed_url_service.py`, which nothing imports (Core signs the links), or say what it is for. Done when it is gone or a caller and a test exist [done 2026-12-26: removed; nothing imported it]

**Checkpoint (2026-12-26)**: the twelve invariants held as catalogued and no registered gap was open
(79 test functions, 146 cases; 140 required mutants). T044 to T055 were unbuilt or faulty work that
no invariant covered. They are built, the bounds of T052 as defaults an operator may replace:
INV-SBX-12 to INV-SBX-16 and GAP-200 to GAP-206 are new (104 test functions, 184 cases; 179
required mutants). T027 and T030 followed on 2026-12-27 (INV-SBX-17, INV-SBX-18; GAP-236,
GAP-237; 112 test functions, 192 cases; 190 required mutants).

## What the model reads of an execution (2026-12-29)

- [X] T056 MEDIUM [US4] Bound what the model reads of one execution's output, per FR-022: a program or command could put megabytes into the context of every later call (INV-SBX-19; proved in `tests/invariants/test_sandbox.py`) [done 2026-12-29: `services/tool_output.py`, used by both execution tools]

## What the service takes of the host (2026-12-29)

- [X] T057 MEDIUM [US2] Bound what the sandbox service takes of the host for its runs together, per
  FR-023: a process cap, half the CPU weight, first place before the out-of-memory killer, and hard
  memory and CPU caps as settings of the deployment, in every shipped compose file and the generator
  (INV-SBX-20; M-SBX20-01 to 04; research D18, with the measurements and the read-only filesystem
  evaluation) [done 2026-12-29]

## What a shell leaves behind, and what the log says of it (2026-12-30)

Found by comparing the spec with `dev` at 4607329a. The sweep of shells' directories was built on 2026-12-29
outside Spec Kit.

- [X] T058 MEDIUM [US2] Remove the directory of a computer shell that ended with its server, by a crash or a
  restart, per FR-006: until then it stayed on the host until the account was erased (GAP-252, INV-SBX-07
  restated). `services/run_workspaces.py::sweep_shell_workspaces`, `services/isolation/workspace.py::sweep_execution_dirs`
  and the sweeper of `main.py`: at the start and then every minute, ten minutes after the directory's last
  change, and only while nothing but coding sessions runs [built 2026-12-29; the rule, a test through the
  service's own sweeper and the required mutants M-SBX07-12 to -16 added 2026-12-30]
- [X] T059 LOW [US6] Keep the name of a file whose upload failed, and the words of the failure, out of the
  sandbox's log: `services/shell_session.py` says that an upload failed, in which session, and the class of the
  failure (GAP-251; 005, INV-RUN-11 restated; M-RUN11-28) [done 2026-12-30]

## The service's caps by default, and what goes when memory runs out (2026-12-30)

The maintainer asked that the two caps which T057 left off be on. Turning the memory cap on showed what
the kernel did at it (research D18, measured with the released image).

- [X] T060 MEDIUM [US2] Cap the sandbox service's memory and CPUs by default, per FR-023: the compose
  files and the generator name 8 GB and 2 CPUs, and `start_orchestration.py::_cap_sandbox_service`
  gives half of the machine's memory and three quarters of its CPUs where `.env` sets none
  (INV-SBX-20 restated; M-SBX20-03 re-anchored, M-SBX20-05 to -08; the platform's `docs/UPDATING.md`
  and [migration-plan.md](migration-plan.md) section 14) [done 2026-12-30]
- [X] T061 MEDIUM [US2] End runs and not the service where memory runs out (GAP-255):
  `isolation/gvisor.py` starts the processes that hold a run ahead of the service in the kernel's
  order, `isolation/watchdog.py::put_in_order` keeps the run that holds the most of its limit in
  front, and `docker/sandbox/supervisord.conf` starts the service again without end (INV-SBX-20
  restated; M-SBX20-09 to -13; `test_what_a_run_holds_decides_when_the_kernel_ends_it` against the
  real runtime) [done 2026-12-30]

## An installation of an earlier release (2027-01-02)

Playing an upgrade with the files of an earlier release showed that its sandbox ended at each start.

- [X] T062 MEDIUM [US1] Take the sandbox's container of an older installation to this release's privileges as a whole, per
  FR-008 (GAP-278, INV-SBX-09 restated): `runtime_exposure.py::_keep_privileges_together` replaces `cap_add`, `devices` and
  `security_opt` where they are what the releases until 2026-12-18 wrote, and adds no `cap_drop` beside an operator's own
  (the platform's `docs/UPDATING.md` and [migration-plan.md](migration-plan.md), section 15); M-SBX09-34 to -36 [done
  2027-01-02]
