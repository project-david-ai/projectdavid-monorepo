# Data model: Execution sandbox

Derived from `apps/core/src/api/sandbox/services/` (the handler and the `isolation` package).
Invariant ids refer to [contracts/invariants.md](contracts/invariants.md). Nothing here is
persisted in the database: the sandbox service keeps files and processes only.

## Aggregates

### ExecutionSandbox

One disposable sandbox for one execution of one script, or for one computer shell session. Started
by an isolation runtime (`SandboxRuntime.launch`), ended by the handler
(`StreamingCodeExecutionHandler`) or by the session (`PersistentShellSession`).

| Part | Meaning | Rule |
|---|---|---|
| runtime | `gvisor` (the default), or `none` and `firejail`, which are selectable only behind the acknowledgement | chosen by configuration; one that is refused or unavailable leaves no runtime, and every execution is refused (INV-SBX-02) |
| environment | the variables the code can read | an allowlist of fifteen names and `LC_*`; for gVisor a guest environment of its own; `runsc` itself gets three variables (INV-SBX-01) |
| launched process | the front-end process in its own session and process group | killed with its group on every end while it still runs, reaped, its runtime state cleaned once (PI-14) |
| limits | the nine limits of the execution | see IsolationPolicy (INV-SBX-05, INV-SBX-06) |
| specification (gVisor) | an OCI bundle written to a private directory `bundles/sbx-<random>` (0700, `config.json` 0600) | read-only skeleton root, read-only interpreter files, `/proc`, tmpfs `/dev`, `/dev/shm`, `/tmp`, the workspace read-write; no capability, no new privilege, own pid, ipc, uts, mount and network namespaces, `runsc --network=none` (INV-SBX-03) |
| program | the script (`python3 -u` on it), or for a shell session `bash --noprofile --norc` reading the commands on its standard input (`LaunchRequest.shell`) | the same runtime, environment, specification and limits for both; a shell gets no terminal, no network and no elevated mode, and is refused when the configuration is refused or the runtime failed its check (INV-SBX-10) |
| declared guarantees | `isolating`, `tenant_isolated`, `host_isolated` | never more than the runtime gives: gVisor `T,T,T`, Firejail `T,F,F`, `none` `F,F,F`; a runtime that is not `tenant_isolated` and `host_isolated` is unsafe and says so in the log at start-up and for every execution (INV-SBX-04) |

Lifecycle: `prepared` (script written into the workspace) to `running` (launched, watchdog polling,
output streamed) to `ended` (killed if still running, reaped, runtime state cleaned, workspace
disposed of or kept for its run, files uploaded, socket closed). A sandbox that cannot be prepared
or started goes straight to `ended` with a fixed message (PI-14). A shell session runs from its
first command until the shell exits, the client leaves, the idle timer fires or a limit stops it;
then the shell's process group is killed, its pipes are closed and its workspace is removed
(INV-SBX-10).

### SandboxWorkspace

The one host directory an execution may write.

| Part | Meaning | Rule |
|---|---|---|
| path | `<base>/account_executions/<sha256(owner)>/execution-XXXX` for a one-off execution, `<...>/run-<sha256(run)>/files` for a run | derived from server-side identifiers, never from the request; directories 0700; two owners or two runs never share a path (INV-SBX-04) |
| contents | the script, the files the code writes, files the runtime itself adds (`workspace_noise`, for Firejail's shell skeleton) | only regular files that are not links are uploaded, and as the owner; noise is not uploaded (PI-14) |
| size | measured by the watchdog without following links | past the workspace limit the sandbox is killed (INV-SBX-06) |
| disposal | `remove_tree`: file-descriptor based, no recursion, links unlinked and never followed, directories made accessible first, failure reported and not raised | used by the handler, `sweep_stale_executions`, `sweep_idle_workspaces` and the erasure drain; a removal that fails is found again by the sweepers; erasure is refused while a workspace is left (INV-SBX-07) |
| retention | one-off workspaces are removed at the end of the request (one that a failed request left behind is swept after 10 minutes), a run's workspace is kept for that run and swept after 24 hours without use | PI-14 |

### IsolationPolicy (value object)

The runtime that is selected and the limits that apply to it, derived from the environment of the
service when it starts, and the boundary of the container that the service runs in.

| Setting | Meaning | Rule |
|---|---|---|
| `SANDBOX_RUNTIME` | `gvisor`, `none` or `firejail` | unset or blank: `gvisor`; an explicit name wins; an unknown name is a configuration error (INV-SBX-02) |
| `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` | the acknowledgement, for local development only | `none` and `firejail` are refused (a configuration error, so every execution is refused) unless this holds exactly `generated-code-can-reach-the-host-and-other-tenants` after trimming and lowercasing; `true`, `1`, a partial sentence and `DISABLE_FIREJAIL` do not count, and no generated configuration sets it (INV-SBX-02, INV-SBX-04, INV-SBX-09) |
| `DISABLE_FIREJAIL` | retired | selects nothing, for generated code or for the computer shell; when it is `true` the start-up log and the doctor say what it no longer does, and the generated configuration no longer writes it |
| `SANDBOX_LIMIT_*` | one variable per limit | a positive integer replaces the limit, `0`, `unlimited` or `none` removes it on purpose, blank is ignored, anything else is a configuration error, never an unlimited sandbox (INV-SBX-05) |
| `SANDBOX_GVISOR_PLATFORM` | `systrap` (default), `ptrace` or `kvm` | other values are a configuration error. `kvm` needs `/dev/kvm` and was not run (T020) |
| `SANDBOX_GVISOR_DEBUG_LOG` | an absolute directory | off by default (the logs are large). When set, runsc writes its own debug logs there; `python -m sandbox.cli.doctor --debug` sets it for one self-test and prints the error lines of every stage. A relative path is a configuration error |
| `SANDBOX_GVISOR_RUNSC`, `_STATE_DIR`, `_CGROUPS`, `_RO_PATHS`, `_PYTHONPATH` | the binary, a private state directory owned by the service user, whether the host delegates a cgroup, extra read-only paths, the guest's `PYTHONPATH` | read-only paths must be absolute, exist, and not expose a forbidden root or anything below it (INV-SBX-03) |

Limits, their hardened defaults (gVisor) and what enforces each:

| Limit | Variable | Default (every runtime) | `none` | Firejail | gVisor |
|---|---|---|---|---|---|
| Wall time | `SANDBOX_LIMIT_WALL_SECONDS` | 300 s | handler | handler | handler |
| CPU time | `SANDBOX_LIMIT_CPU_SECONDS` | 300 s | not enforced | `RLIMIT_CPU` | `RLIMIT_CPU` in the sentry |
| Memory | `SANDBOX_LIMIT_MEMORY_MB` | 1 GiB | watchdog (soft) | address space plus watchdog | address space plus watchdog |
| Processes | `SANDBOX_LIMIT_PROCESSES` | 256 | not enforced | `RLIMIT_NPROC` | `RLIMIT_NPROC` in the sentry |
| File size | `SANDBOX_LIMIT_FILE_SIZE_MB` | 256 MiB | not enforced | `RLIMIT_FSIZE` | `RLIMIT_FSIZE` in the sentry |
| Open files | `SANDBOX_LIMIT_OPEN_FILES` | 1024 | not enforced | `RLIMIT_NOFILE` | `RLIMIT_NOFILE` in the sentry |
| Scratch space | `SANDBOX_LIMIT_TMP_MB` | 256 MiB | not enforced | not enforced | tmpfs size |
| Workspace | `SANDBOX_LIMIT_WORKSPACE_MB` | 1 GiB | watchdog (soft) | watchdog (soft) | watchdog (soft) |
| Output | `SANDBOX_LIMIT_OUTPUT_MB` | 16 MiB | handler | handler | handler |

Every runtime starts from these defaults (GAP-24 closed; the former unlimited defaults of the
legacy runtimes no longer exist), and an operator can still raise or remove a limit with its
variable. A limit that a runtime cannot enforce itself is named in the startup log (INV-SBX-05):
for `none` they are CPU time, processes, file size, open files and scratch space, for Firejail
scratch space, for gVisor none. A gVisor sandbox is charged for what the file in memory holds in which
the runtime keeps everything that its programs hold, and for what each of its processes holds for
itself; the process tree of another runtime by proportional share of its anonymous and shared pages
(INV-SBX-06). The "soft" limits are polled every half second; the size of a coding session's workspace every five, because
that is a walk through all of its files, and the memory meanwhile.

The container that the compose files start the service in is part of the policy (INV-SBX-11,
INV-SBX-09):

| Part | Rule |
|---|---|
| network | `sandbox_network` only: a bridge network that only the API also joins, `internal: true` (no route to another network or the internet) and the isolated gateway mode (its bridge has no gateway address on the host, so no service of the host answers either; Docker Engine 28.0 or later); no published port |
| settings | the twenty names that the service reads, listed without values (`ADMIN_API_KEY`, `SANDBOX_API_BASE_URL`, `SANDBOX_RUNTIME`, `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE`, seven `SANDBOX_GVISOR_*` and nine `SANDBOX_LIMIT_*`), each taken from the configuration file or left unset; never the whole file. `ADMIN_API_KEY` is the one credential: the service calls the API's internal sandbox routes with it (a narrower credential is T027) |
| privileges | `seccomp:unconfined` and `apparmor:unconfined`, which gVisor needs, and nothing wider: no added capability, no device, not privileged, no host namespace, no engine socket |
| image | the service and every shell run as the unprivileged `sandboxuser`; no `sudo` and no sudoers rule (INV-SBX-10) |

## What the client is told

The WebSocket frames are unchanged: output lines, `process_complete` with the exit code, `complete`
with the uploaded files, or `{"error": ...}` with one of these fixed messages (never the text of a
failure, a path or a traceback):

| Situation | Message |
|---|---|
| The sandbox is failed or refused: an unavailable runtime, an unacknowledged unsafe runtime, an unknown name, a malformed limit (INV-SBX-02, PI-14) | `Execution sandbox unavailable. Contact the operator.` |
| A limit stopped the execution (INV-SBX-06) | `Execution stopped: it ran longer than N seconds.` / `... it printed more than N MiB.` / `... it used more than N MiB of memory.` / `... its files grew past N MiB.` |
| Anything else that went wrong (PI-14) | `System Error: the execution failed unexpectedly.` |
| An artifact could not be uploaded | `Artifact upload failed: <file names>` |
| The code matched the blocklist (not a boundary) | `Security violation: Forbidden import or command detected.` |
| A computer shell cannot start: a refused configuration, a runtime that failed its check or failed to launch (INV-SBX-10) | `Computer shell unavailable. Contact the operator.` |
| A computer shell was asked for with elevated rights (INV-SBX-10) | `Elevated computer shells are not available.` |
| The shell exited or was stopped | `The shell ended.` (a limit that stopped it is named, as for an execution) |

## Relationships to other contexts

- [005 run execution](../005-run-execution/spec.md): the run's code interpreter tool calls this
  service; PI-14 spans the two contexts.
- [002 identity access](../002-identity-access/spec.md): account erasure drains the account's
  workspaces through `drain_account` and is refused while one is left (INV-SBX-07).
- [008 knowledge](../008-knowledge/spec.md): artifacts are uploaded as the owner's files through
  Core's internal endpoint.
- [009 tool integration](../009-tool-integration/spec.md): generated code has no network; the
  outbound policy of principle VI governs the platform's own fetches, not this code.
- [011 distribution](../011-distribution-licensing/spec.md): the image installs the gVisor binary
  by default (`INSTALL_GVISOR=true`), pinned by release and SHA-512; an image built with
  `INSTALL_GVISOR=false` has no `runsc` and refuses executions under the default configuration.
