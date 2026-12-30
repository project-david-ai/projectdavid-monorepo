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
| output read by the model | what the engine puts into the tool message of an execution (`services/tool_output.py`) | at most 30,000 characters: start and end, the middle counted out; the client's stream is whole (FR-022, INV-SBX-19) |
| limits | the nine limits of the execution | see IsolationPolicy (INV-SBX-05, INV-SBX-06) |
| specification (gVisor) | an OCI bundle written to a private directory `bundles/sbx-<random>` (0700, `config.json` 0600) | read-only skeleton root, read-only interpreter files, `/proc`, tmpfs `/dev`, `/dev/shm`, `/tmp`, the workspace read-write; no capability, no new privilege, own pid, ipc, uts, mount and network namespaces, `runsc --network=none` (INV-SBX-03) |
| program | the script (`python3 -u` on it, holding the program as sent below the standard imports, INV-SBX-13), or for a shell session `bash --noprofile --norc` reading the commands on its standard input (`LaunchRequest.shell`) | the same runtime, environment, specification and limits for both; a shell gets no terminal, no network and no elevated mode, and is refused when the configuration is refused or the runtime failed its check (INV-SBX-10) |
| declared guarantees | `isolating`, `tenant_isolated`, `host_isolated` | never more than the runtime gives: gVisor `T,T,T`, Firejail `T,F,F`, `none` `F,F,F`; a runtime that is not `tenant_isolated` and `host_isolated` is unsafe and says so in the log at start-up and for every execution (INV-SBX-04) |

Lifecycle: `prepared` (script written into the workspace) to `running` (launched, watchdog polling,
output streamed) to `ended` (killed if still running, reaped, runtime state cleaned, workspace
disposed of or kept for its run, files uploaded, socket closed). A sandbox that cannot be prepared
or started goes straight to `ended` with a fixed message (PI-14). A shell session runs from its
first command until the shell exits, the client leaves, the idle timer fires (300 s after the last
command or harvest request, also while a command runs) or a limit stops it; then the shell's process
group is killed, its pipes are closed and its workspace is removed (INV-SBX-10). A second executor
connection to the same room ends the first session before it starts.

What the handler does to the code before it runs it (INV-SBX-13): it takes away a Markdown fence
around the whole program and adds the standard imports (`asyncio`, `math`, `time`, `os`,
`datetime`) above it, after a docstring and `from __future__` imports. A program that does not
parse as sent may lose an indentation common to all of it, and typographic quotes then become
plain ones, only if the result parses. A syntax error is answered, with the program's own line
numbers, before anything runs.

### SandboxWorkspace

The one host directory an execution may write.

| Part | Meaning | Rule |
|---|---|---|
| path | `<base>/account_executions/<sha256(owner)>/execution-XXXX` for a one-off execution, `<...>/run-<sha256(run)>/files` for a run, `/app/sessions/<sha256(owner)>/execution-XXXX` for a computer shell | derived from server-side identifiers, never from the request; directories 0700; two owners or two runs never share a path (INV-SBX-04) |
| contents | the script, the files the code writes, files the runtime itself adds (`workspace_noise`, for Firejail's shell skeleton) | only regular files that are not links, at the top of the workspace, are uploaded, and as the owner; noise is not uploaded (PI-14). What a computer shell leaves behind is under "Uploads and harvests" below |
| size | measured by the watchdog without following links | past the workspace limit the sandbox is killed (INV-SBX-06) |
| disposal | `remove_tree`: file-descriptor based, no recursion, links unlinked and never followed, directories made accessible first, failure reported and not raised | used by the handler, the shell session, `sweep_stale_executions`, `sweep_shell_workspaces`, `sweep_idle_workspaces` and the erasure drain; a removal that fails is found again by the sweepers; erasure is refused while a workspace is left (INV-SBX-07) |
| per owner | at most 8 programs and 4 computer shells at a time; no program of a run starts while the owner's execution workspaces hold 10 GiB (INV-SBX-16) | `SANDBOX_EXECUTIONS_PER_OWNER`, `SANDBOX_SHELLS_PER_OWNER`, `SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER`; a value that is no positive integer leaves the default |
| retention | one-off workspaces are removed at the end of the request (one that a failed request left behind is swept after 10 minutes), a run's workspace is kept for that run and swept after 24 hours without use; a shell's directory is removed when the shell ends, and one that a crash or a restart left 10 minutes after its last change (`SHELL_RETENTION_SECONDS`, twice the idle timer; swept at the start of the service and every minute, only while nothing but coding sessions runs) | PI-14, INV-SBX-07 |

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
| Wall time (note 1) | `SANDBOX_LIMIT_WALL_SECONDS` | 300 s | handler | handler | handler |
| CPU time | `SANDBOX_LIMIT_CPU_SECONDS` | 300 s | not enforced | `RLIMIT_CPU` | `RLIMIT_CPU` in the sentry |
| Memory | `SANDBOX_LIMIT_MEMORY_MB` | 1 GiB | watchdog (soft) | address space plus watchdog | address space plus watchdog |
| Processes | `SANDBOX_LIMIT_PROCESSES` | 256 | not enforced | `RLIMIT_NPROC` | `RLIMIT_NPROC` in the sentry |
| File size | `SANDBOX_LIMIT_FILE_SIZE_MB` | 256 MiB | not enforced | `RLIMIT_FSIZE` | `RLIMIT_FSIZE` in the sentry |
| Open files | `SANDBOX_LIMIT_OPEN_FILES` | 1024 | not enforced | `RLIMIT_NOFILE` | `RLIMIT_NOFILE` in the sentry |
| Scratch space | `SANDBOX_LIMIT_TMP_MB` | 256 MiB | not enforced | not enforced | tmpfs size |
| Workspace | `SANDBOX_LIMIT_WORKSPACE_MB` | 1 GiB | watchdog (soft) | watchdog (soft) | watchdog (soft) |
| Output (note 2) | `SANDBOX_LIMIT_OUTPUT_MB` | 16 MiB | handler | handler | handler |

1. Of an execution, or of each command of a computer shell; an idle timer of 300 s also ends a
   shell. A client that does not read delays neither: every message to it is waited for a bounded
   time (INV-SBX-14).
2. Counted per execution; in a computer shell from each command on, what background processes print
   after it included (INV-SBX-14).

There is no other limit on silence or on the length of a line: a line longer than 128 KiB arrives
in several messages.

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
| settings | the names that the service reads, listed without values: twenty-three of this context (`SANDBOX_SERVICE_KEY`, `SANDBOX_API_BASE_URL`, `SANDBOX_RUNTIME`, `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE`, seven `SANDBOX_GVISOR_*`, nine `SANDBOX_LIMIT_*` and the three `*_PER_OWNER` bounds) and the `CODING_*` names of [016](../016-coding-agent/spec.md), each taken from the configuration file or left unset; never the whole file. `SANDBOX_SERVICE_KEY` is the one credential: the API accepts it on its internal sandbox routes and nowhere else (INV-SBX-17); the service also reads `ADMIN_API_KEY`, which an older compose file passes in its place |
| privileges | `seccomp:unconfined` and `apparmor:unconfined`, which gVisor needs; every capability dropped but DAC_OVERRIDE, KILL, SETGID and SETUID, the image's supervisor's; nothing wider: no other capability, no device, not privileged, no host namespace, no engine socket |
| share of the host | at most 8,192 processes (`SANDBOX_SERVICE_PIDS_LIMIT`), half the CPU weight of another service and the first place before the kernel's out-of-memory killer; memory and CPUs capped by `SANDBOX_SERVICE_MEMORY_LIMIT` and `SANDBOX_SERVICE_CPUS`, or, where the deployment sets none, by half of the machine's memory and three quarters of its CPUs (`pdavid`), or 8 GB and 2 CPUs (a stack started without it); `0` for no cap (INV-SBX-20) |
| order when memory runs out | the processes that hold a run start ahead of the service (`oom_score_adj` 800, the service's container has 500) and move up to 1,000 with the share of its limit that the run holds; the service is started again without end (INV-SBX-20) |
| image | the service and every shell run as the unprivileged `sandboxuser`; no `sudo` and no sudoers rule, no setuid, setgid or capability-carrying file and no network tool (INV-SBX-10) |

## What the client is told

The WebSocket frames are unchanged: output lines, `process_complete` with the exit code, `complete`
with the uploaded files, or `{"error": ...}` with one of these fixed messages (never the text of a
failure, a path or a traceback):

| Situation | Message |
|---|---|
| The sandbox is failed or refused: an unavailable runtime, an unacknowledged unsafe runtime, an unknown name, a malformed limit (INV-SBX-02, PI-14) | `Execution sandbox unavailable. Contact the operator.` |
| A limit stopped the execution (INV-SBX-06) | `Execution stopped: it ran longer than N seconds.` / `... it printed more than N MiB.` / `... it used more than N MiB of memory.` / `... its files grew past N MiB.` |
| Anything else that went wrong (PI-14) | `System Error: the execution failed unexpectedly.` |
| The owner is at a bound (INV-SBX-16); the socket closes with 1013 | `This account is already running as many programs as it may (N). ...` / `This account already has as many computer shells open as it may (N). ...` (a `shell_error` then `command_complete`) / `The saved run workspaces of this account hold as much disk as they may (N MB). ...` |
| An artifact could not be uploaded | `Artifact upload failed: <file names>` |
| The code matched the blocklist (not a boundary) | `Security violation: Forbidden import or command detected.` |
| A computer shell cannot start: a refused configuration, a runtime that failed its check or failed to launch (INV-SBX-10) | `Computer shell unavailable. Contact the operator.` |
| A computer shell was asked for with elevated rights (INV-SBX-10) | `Elevated computer shells are not available.` |
| The shell exited or was stopped | `The shell ended.` (a limit that stopped it is named, as for an execution) |

A file that was stored is announced to the client as `uploaded_files` of the `complete` frame (Code
Interpreter) or as one `computer_file` frame each with the file's id, name, media type and signed
link (computer shell). A file that is not returned is named with its reason in the output of the
execution or the shell: `Files not returned: <name> (<reason>); ...` (INV-SBX-15).

## Uploads and harvests

| Part | Code Interpreter | Computer shell |
|---|---|---|
| when | after the program ends | on a `harvest_files` request (uploaded files are then removed), when the idle timer fires and when the session ends, after the shell was stopped |
| what | regular files at the top of the workspace that are not links or noise; in a run's workspace only those whose content changed since their last upload | the same, of at most 50 MiB each |
| how many | at most 100, one after another | at most 100, four at a time |
| what the client is told of what is left | `Artifact upload failed: <names>`, and `Files not returned: ...` for a file in a subfolder, past the number, or not a regular file | `Files not returned: ...` for the same, a file over 50 MiB and a failed upload |

## Admission and artifacts (from `dev` at e0e16e4)

The sandbox service decides nothing about identity: it hands the signed token of a socket to Core
and takes Core's answer. All tokens are signed with `SANDBOX_AUTH_SECRET` (HS256).

| Route | Caller | What it does |
|---|---|---|
| sandbox `WS /ws/execute` | the code interpreter tool | one frame `{"code": ...}`, one execution, its output and files, then closes |
| sandbox `WS /ws/computer?room=&role=&elevated=` | the computer tool (`executor`); a user interface (`viewer`) | the executor gets the room's one shell; a viewer receives the room's frames |
| sandbox `POST /ws/internal/account-drain` | Core's account erasure, with the key that Core presents (`SANDBOX_SERVICE_KEY`, else the admin key) | checks with Core that the erasure is pending, refuses anything new for the account, closes its viewers, ends its coding sessions and removes its workspaces; 409 while an execution, shell, task or sandbox process of the account runs, or one whose owner is not known; another owner's work does not count (INV-SBX-12) |
| Core `GET /v1/computer/session?room_id=` | an API key | a viewer ticket of 30 s and `SHELL_SERVER_EXTERNAL_URL` (default `ws://localhost:9000/ws/computer`, the API); the room is checked at admission |
| Core `WS /ws/computer?room=&token=` | a viewer's ticket of that room | relays what the sandbox sends about the room, as the viewer's role only, and nothing that the browser sends; `SHELL_VIEWERS_PER_OWNER` (8) at once for one owner, per API process (INV-SBX-18) |
| Core `POST /v1/internal/sandbox/admission` | the sandbox, with its key or an admin key | the answer for one token: the owner, or 403 `Sandbox access denied.` (503 without the secret) |
| Core `POST /v1/internal/sandbox/artifacts` | the sandbox, with its key or an admin key | stores a file as the owner it names; refused for an account under erasure |
| Core `POST /v1/internal/sandbox/execution-artifacts` | the sandbox, with its key or an admin key, and the upload token | stores a file of one `code_interpreter` Action and records its provenance: a row of `generated_artifacts` with the Action, the file and, once the reply is stored, the message that shows it |
| Core `POST /v1/internal/sandbox/caller` | a sandbox that holds an admin key only | whether a key that the sandbox was shown is one that Core presents to it |

Core admits `execute` for a Run's token (subject `run_<Run id>`, scope `execution`, no `shell`, no
room) while the Run is `in_progress` or `action_required`, and for no token that names a user and
no Run (INV-AUT-12); a `computer`
viewer for a ticket with `observation` for a room that is a thread the holder owns or takes part in;
a `computer` executor for a Run's token with `shell` whose Run belongs to that thread. An account
under erasure is admitted to nothing. When a Run's token names an Action, the answer carries an
upload token of one hour, bound to owner, Run and Action: an identical second upload of a file name
returns the same file, a changed one is refused (409). The `coding` mode is
[016](../016-coding-agent/data-model.md)'s.

## Relationships to other contexts

- [005 run execution](../005-run-execution/spec.md): the run's code interpreter tool calls this
  service; PI-14 spans the two contexts.
- [015 execution authority](../015-execution-authority/spec.md): the tokens that admit a socket, and
  who may ask for one.
- [016 coding agent](../016-coding-agent/spec.md): coding sessions use this context's runtime seam
  and container; their admission, routes and limits are its own.
- [002 identity access](../002-identity-access/spec.md): account erasure drains the account's
  workspaces through `drain_account` and is refused while one is left (INV-SBX-07), and waits for
  no other account's work (INV-SBX-12).
- [008 knowledge](../008-knowledge/spec.md): artifacts are uploaded as the owner's files through
  Core's internal endpoint.
- [009 tool integration](../009-tool-integration/spec.md): generated code has no network; the
  outbound policy of principle VI governs the platform's own fetches, not this code.
- [011 distribution](../011-distribution-licensing/spec.md): the image installs the gVisor binary
  by default (`INSTALL_GVISOR=true`), pinned by release and SHA-512; an image built with
  `INSTALL_GVISOR=false` has no `runsc` and refuses executions under the default configuration.
