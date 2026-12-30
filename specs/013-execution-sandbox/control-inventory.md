# Control inventory: Code Interpreter and computer shell isolation

Every control that stands between model-written code and the tenant, the host or the platform,
what provides it under each runtime, and what proves it. Since 2026-12-18 the computer shell starts
through the same runtime, so the controls of the first four tables hold for each shell as for each
execution, and the sandbox container itself is the second wall (the last two tables). "Yes" means the control is in place and
proved; "No" means the runtime does not provide it, and such a runtime (`none`, Firejail) is
refused unless the operator states the acknowledgement, which is how GAP-21 to GAP-24 were closed
(C09); "n/a" means it does not apply to that runtime. Invariant proofs are in `tests/invariants/test_sandbox.py`, probes in
`apps/core/tests/sandbox_isolation`. The threats the controls answer are in
[threat-model.md](threat-model.md).

## Before the code starts

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C01 | The code receives an allowlist of fifteen names and `LC_*`, never the service's environment | service | Yes | Yes | Yes | INV-SBX-01 |
| C02 | The guest has an environment of its own (its home, scratch and cache directories) | runtime | n/a | n/a | Yes | INV-SBX-01 |
| C03 | `runsc` itself starts with three variables | runtime | n/a | n/a | Yes | INV-SBX-01 |
| C04 | The runtime is chosen by `SANDBOX_RUNTIME`; unset selects gVisor, whatever `DISABLE_FIREJAIL` or the operating system say; an explicit name wins | service | Yes | Yes | Yes | INV-SBX-02; GAP-21 closed |
| C05 | An unknown runtime, an unacknowledged unsafe runtime, a malformed limit or a runtime that cannot start refuses every execution in fixed words, and a handler with no runtime refuses too; no fallback | service | Yes | Yes | Yes | INV-SBX-02 |
| C06 | The real Firejail option list is run once at start-up | runtime | n/a | Yes | n/a | INV-SBX-08 |
| C07 | The platform's generated configuration selects gVisor and never carries the acknowledgement or `DISABLE_FIREJAIL`; every compose file that starts the sandbox gives its container the privileges that were measured and nothing wider | tooling | n/a | n/a | Yes | INV-SBX-09, INV-SBX-11; GAP-21 closed |
| C08 | A script outside the workspace is not started | runtime | n/a | n/a | Yes | INV-SBX-03 |
| C09 | A runtime that does not separate tenants and hide the host is refused unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds its full sentence (`true`, `1` and `DISABLE_FIREJAIL` do not count) | service | Yes | Yes | n/a | INV-SBX-02, INV-SBX-04; GAP-22, GAP-23 closed |

## What the code can see and do

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C10 | A skeleton root with four tiny files and mount points, no host data | runtime | No | No | Yes | INV-SBX-03 |
| C11 | Interpreter and library files are mounted read-only and nothing else of the host | runtime | No | No | Yes | INV-SBX-03 |
| C12 | An operator's extra read-only path may not expose a forbidden root or anything below it | runtime | n/a | n/a | Yes | INV-SBX-03 |
| C13 | Scratch space (`/tmp`, `/dev/shm`) is private, memory-backed and size-limited | runtime | No | No | Yes | INV-SBX-04, INV-SBX-05 |
| C14 | The workspace is the only writable host path; per hashed owner and per run, mode 0700 | service and runtime | Directory convention only | Directory convention only | Mount boundary | INV-SBX-04; GAP-22 closed |
| C15 | The host's processes, files and the service's environment are not visible | runtime | No | Partly (processes, not files) | Yes | INV-SBX-04; GAP-23 closed |
| C16 | No capabilities, no new privileges | runtime | No | Yes (`--caps.drop=all`) | Yes | INV-SBX-03, INV-SBX-08 |
| C17 | Own pid, ipc, uts, mount and network namespaces | runtime | No | Not tested one by one (the probes for processes, mounts and the network are closed) | Yes | INV-SBX-03 |
| C18 | No network | runtime | No | Yes (`--net=none`) | Yes (`--network=none` and no network namespace sharing) | INV-SBX-03, INV-SBX-08 |
| C19 | A syscall filter | runtime | No | Yes (seccomp) | Yes (the sentry answers the calls) | INV-SBX-08, INV-SBX-03 |
| C20 | A runtime states what it guarantees and never more | runtime | Yes | Yes | Yes | INV-SBX-04, the probe-agreement test |
| C21 | A runtime that is not both `tenant_isolated` and `host_isolated` says `UNSAFE SANDBOX` in the log when the service starts and for every execution | service | Yes | Yes | n/a | INV-SBX-04 |

## While it runs

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C30 | Wall time, enforced while the code keeps printing | service | Yes (300 s default) | Yes (300 s default) | Yes (300 s default) | INV-SBX-06 |
| C31 | Output cap | service | Yes (16 MiB default) | Yes (16 MiB default) | Yes (16 MiB default) | INV-SBX-06 |
| C32 | Memory: address-space limit plus a watchdog charging what the sandbox holds | runtime and service | Watchdog only (1 GiB default) | Yes (1 GiB default) | Yes (1 GiB default) | INV-SBX-06 |
| C33 | Workspace size watchdog, links not followed | service | Yes (1 GiB default) | Yes (1 GiB default) | Yes (1 GiB default) | INV-SBX-06 |
| C34 | CPU time, processes, file size, open files | runtime | No (named at start-up) | Yes (rlimits, defaults set) | Yes (rlimits, defaults set) | INV-SBX-05 |
| C35 | Hardened default limits for every runtime | policy | Yes | Yes | Yes | INV-SBX-05; GAP-24 closed |
| C36 | A limit the runtime cannot enforce itself is named at start-up | service | Yes | Yes | Yes | INV-SBX-05 |
| C37 | A limit ends an execution and each command of a shell whatever its client does and whatever it prints; a client that does not read delays neither | service | Yes | Yes | Yes | INV-SBX-14; GAP-202 to GAP-204 closed |
| C38 | One owner holds a bounded share at once: 8 programs, 4 computer shells, 10 GiB of saved run workspaces, each a default that an operator may replace; another owner is served meanwhile | service | Yes | Yes | Yes | INV-SBX-16; GAP-206 closed |
| C39 | The program that runs is the program that was sent | service | Yes | Yes | Yes | INV-SBX-13; GAP-201 closed |

## When it ends

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C40 | The process and its group are killed while still running, then reaped, on every outcome | service | Yes | Yes | Yes | PI-14 |
| C41 | The runtime's own state (bundle, container) is cleaned once, and not at all when nothing started | service and runtime | n/a | n/a | Yes | PI-14, INV-SBX-03 |
| C42 | The one-off workspace is removed; a run's workspace is kept for its run | service | Yes | Yes | Yes | PI-14 |
| C43 | A hostile tree is removed completely and nothing it links to is touched; a failed removal is reported, not swallowed | service | Yes | Yes | Yes | INV-SBX-07 |
| C44 | The sweepers remove what a request could not, and the directory of a computer shell that ended with its server, ten minutes after its last change; the erasure drain refuses while a workspace is left | service | Yes | Yes | Yes | INV-SBX-07; GAP-252 closed |
| C45 | Only regular, non-link files are uploaded, as the owner | service | Yes | Yes | Yes | PI-14 |
| C46 | The client is told in fixed words, and the socket is closed | service | Yes | Yes | Yes | PI-14 |
| C47 | Detached background processes do not survive the execution | runtime | No (measured) | Killed after the idle timeout | Yes | threat-model R4 |
| C48 | What is not returned is named to the client with its reason, at most 100 files are returned, and no log line names a file | service | Yes | Yes | Yes | INV-SBX-15, INV-RUN-11; GAP-205, GAP-251 closed |
| C49 | An erasure's drain waits for the drained account's own work and for no other's; the model reads at most 30,000 characters of one output | service and Core | Yes | Yes | Yes | INV-SBX-12, INV-SBX-19; GAP-200 closed |

## For the operator

| # | Control | Layer | Proof |
|---|---|---|---|
| C50 | `python -m sandbox.cli.doctor` reports what the selected runtime can do on this host, runs a throwaway self-test and exits non-zero when it is not ready. When gVisor is not ready it names the container or host setting that applies (Docker's AppArmor profile, a seccomp filter, the host's restriction on user namespaces) and `--debug` prints the error lines of runsc's own logs | tooling | `apps/core/tests/unit/test_sandbox_doctor.py` |
| C51 | The image installs `runsc` by default (`INSTALL_GVISOR=true`), from a pinned release whose SHA-512 is checked before it is unpacked | image | INV-SBX-09 (the test parses the Dockerfile and the workflow's pin) and the CI job `image` |
| C52 | The workflow `sandbox-isolation` runs the probes with gVisor and Firejail installed, and builds the sandbox image, loads the repository's AppArmor profile and starts the image under the generated configuration (start-up check, probes, no fallback without the profile); both fail when a runtime is missing | CI | `SANDBOX_ISOLATION_REQUIRED=1`, the job `image` |
| C53 | The start-up log and the doctor say when the retired `DISABLE_FIREJAIL=true` still reaches the container, and that it no longer chooses anything, for generated code or for the computer shell | tooling | INV-SBX-02 (`test_the_retired_switch_is_reported_and_chooses_nothing`), `test_sandbox_doctor.py` |
| C54 | The sandbox container is started without Docker's AppArmor profile and seccomp filter, which stop runsc (measured), with every capability dropped but the four of the image's supervisor, and with nothing wider: not privileged, no other capability, no device, no host namespaces, no engine socket | image | INV-SBX-09 (`test_every_compose_file_gives_the_sandbox_container_the_privileges_that_were_measured`), M-SBX09-07 to M-SBX09-09, M-SBX09-12, M-SBX09-13, M-SBX09-32, M-SBX09-33, the job `image` |
| C55 | The AppArmor profile that lets runsc, and nothing else, create user namespaces on a host that restricts them (Ubuntu 24.04 and later); it names the binary the image installs, not the link in the PATH | host | INV-SBX-09 (`test_the_apparmor_profile_for_runsc_names_the_binary_that_the_image_installs`), M-SBX09-10, M-SBX09-11, the job `image` |

## The computer shell

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C60 | Each session starts `bash` through the runtime's seam, never beside it, so the shell gets what that runtime gives generated code: the allowlisted environment (C01) and, where the runtime provides them, the closed sandbox and no network (C10 to C19), the limits (C31 to C34) and the disposal (C40 to C43) | service and runtime | Yes (the runtime itself hides nothing) | Yes | Yes | INV-SBX-10 (`test_the_computer_shell_runs_in_the_configured_runtime_with_the_allowlisted_environment`), M-SBX10-01, M-SBX10-02, M-SBX10-06, M-SBX10-09; GAP-48 closed |
| C61 | In gVisor the shell is `bash` in the closed sandbox of generated code, and its commands reach it on its standard input | runtime | n/a | n/a | Yes | INV-SBX-10 (`test_the_gvisor_shell_is_bash_in_the_closed_sandbox_of_generated_code`), M-SBX10-07, M-SBX10-08 |
| C62 | An elevated shell, a configuration that the sandbox refuses and a runtime that failed its start-up check refuse the session in fixed words; no shell starts outside the runtime | service | Yes | Yes | Yes | INV-SBX-10 (`test_a_computer_shell_is_refused_rather_than_started_outside_the_sandbox`), M-SBX10-03 to M-SBX10-05 |
| C63 | However a session ends, the shell, what it started and the session's workspace are gone | service | Yes | Yes | Yes | INV-SBX-10 (`test_a_computer_shell_session_leaves_no_shell_and_no_workspace_behind`), M-SBX10-10, M-SBX10-11 |
| C64 | The image gives its user no way to root: no `sudo`, no sudoers rule, the service runs as `sandboxuser` | image | Yes | Yes | Yes | INV-SBX-10 (`test_the_sandbox_image_gives_its_user_no_way_to_root`), M-SBX10-12, M-SBX10-13 |
| C65 | No terminal: each command is an `eval` of its text with nothing to read on its standard input, so a syntax error ends that command and a command that reads its input gets an end of file | service | Yes | Yes | Yes | `apps/core/tests/unit/test_sandbox_computer_shell.py`, the shell probes |

## The container (the second wall)

| # | Control | Layer | Proof |
|---|---|---|---|
| C70 | Every compose file that starts the sandbox lists the names that the sandbox service reads and never hands it a whole configuration file; `SANDBOX_SERVICE_KEY` is the one credential among them, never the administrator's key, and the API takes it on its internal sandbox routes only | tooling | INV-SBX-11 (`test_the_sandbox_container_gets_only_the_settings_that_the_sandbox_reads`), M-SBX11-03 to M-SBX11-05; INV-SBX-17, M-SBX17-01 to M-SBX17-07 |
| C71 | The sandbox joins only a network that the API alone shares; it is internal (no route to another network or the internet) and its bridge has no gateway address on the host (the isolated gateway mode, Docker Engine 28.0 or later); where the kernel has IPv6 on, the bridge keeps the link-local IPv6 address that the kernel gives every interface, and the boundary check probes it from the sandbox | tooling | INV-SBX-11 (`test_the_sandbox_network_is_shared_only_with_the_api_and_has_no_way_out`), M-SBX11-01, M-SBX11-02, M-SBX11-06 to M-SBX11-09 |
| C72 | The sandbox container publishes no port and has no extra host entries; only the API reaches it | tooling | INV-SBX-11 (the same test) |
| C73 | The orchestration tooling reads a name listed without a value as unset, and no generated configuration writes `DISABLE_FIREJAIL` | tooling | `apps/core/tests/unit/test_docker_manager_cli.py`, INV-SBX-09 (`test_the_configuration_the_platform_generates_selects_an_isolating_runtime`) |
| C74 | On a real engine, for the development compose file and the platform's: canary values stand in for every credential and only the sandbox's arrives; from the sandbox container nothing answers but its own network, while the same targets answer from the stack's network (the controls) | CI | `apps/core/tests/sandbox_isolation/container_boundary.py`, the job `image` |
| C75 | The checks of C70 to C72 do not trust a list: every compose file and every generator of one that the repository ships is found by a search of the tree, and a file that those checks do not read may not define the sandbox service or its network, run the sandbox's image or put a service other than the API on that network | tooling | INV-SBX-11 (`test_every_compose_file_of_the_repository_is_checked_or_leaves_the_sandbox_alone`), M-SBX11-10 to M-SBX11-12 |
| C76 | A deployment that keeps a compose file of its own gets the change as an override file, the order, read-only checks that print names only, the rollback and the credentials to rotate; under constitution v1.7.0 the boundary is in place there only once those checks pass. The sandbox's doctor reports the boundary from inside the container (T032); an upgrade that checks it is planned (T031) | operator | [migration-plan.md](migration-plan.md), sections 9.2 to 9.5 (the override file's merge measured with Docker Compose 5.7.1) |
| C77 | What the service takes of the host for all its runs together is bounded: at most 8,192 processes, half the CPU weight of another service, the first place before the kernel's out-of-memory killer, and memory and CPU caps, worked out from the machine unless the deployment sets them | tooling | INV-SBX-20 (`test_every_compose_file_bounds_what_the_sandbox_service_takes_of_the_host`, `test_the_platform_caps_the_sandbox_service_by_the_machine`), M-SBX20-01 to M-SBX20-08; research D18 |
| C79 | Where memory runs out, runs end and not the service: the processes that hold a run stand ahead of the service in the kernel's order, further ahead the more of its limit the run holds, and a service that ended is started again however often | service | INV-SBX-20 (`test_every_run_goes_before_the_service_where_memory_runs_out`, `test_the_run_that_holds_the_most_of_its_limit_goes_first`, `test_the_service_is_started_again_however_often_it_ends`), M-SBX20-09 to M-SBX20-13; `test_what_a_run_holds_decides_when_the_kernel_ends_it` against real gVisor; GAP-255 closed |
| C78 | A browser watches a shell through the API's relay, with a viewer's ticket for one room, and sends it nothing; it never reaches the sandbox | service and Core | INV-SBX-18, M-SBX18-01 to M-SBX18-04 |

## Controls that are not provided

The regex blocklist of the handler is not counted (research D10). What one owner holds at once is
bounded (C38); rates, what an execution may cost and abuse detection are application policies outside
this context (threat-model R10). The
one credential of the sandbox container opens the API's internal sandbox routes only
(INV-SBX-17); a deployment whose own compose file passes the admin key holds that one until it is
replaced. The computer shell has no network at all rather than an allow-list
(T028).
