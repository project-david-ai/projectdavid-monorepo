# Data model: Coding agent

A design, not a description of code: nothing below exists yet. Invariant ids are the proposals of
[contracts/proposed-invariants.md](contracts/proposed-invariants.md). **The coding agent declares no
table and no column.** A workspace is a directory tree of the sandbox service, a session is sandbox
state whose lease is the Run's attempt ([014](../014-agent-harness/data-model.md)), every coding call
is an Action of the Run ([005](../005-run-execution/data-model.md)), the record is execution ledger
events ([006](../006-execution-ledger/data-model.md)), a summary is a message of the thread
([003](../003-conversation/data-model.md)), and the route writes the inference usage attempts that
exist ([007](../007-inference-accounting/data-model.md)). What is new in a table is a vocabulary:
event types, reason codes and allow-listed detail keys of the ledger.

## Where the coding agent sits

```text
Phase 1 (no Run, no thread)
  OpenAI client ──Bearer key──> POST /v1/chat/completions ──one accounted attempt──> managed transport ──> provider
                                 (validate, limit, translate)   claim, admit, finalize, settle

Phases 2 and 3 (an Agent Mode Run whose snapshot declares {"type": "coding", "mode": ...})
  OrchestratorCore.process_conversation (the one loop, inside the harness of spec 014)
     │ context building: legacy truncation replaced by condensation for coding Runs (phase 3)
     │ tool call terminal / file_editor ──> Action (harness records it)
     ▼
  coding mixin ──token: run, attempt, action──> sandbox service ──admission──> Core (Run row lock:
     ▲                                              │                      attempt current? owner
     │ result text (capped)                         ▼                      not erased? action open?)
     └──────────────────────────────── WorkspaceSession (gVisor, no network)
                                          guest helper: PTY shell, file editor, search
                                          mounts: environment root (ro), workspace tree (rw or ro), /tmp
```

A Run without the coding declaration never reaches the lower half: no tool is offered, no session
starts and its context is built as today (INV-COD-01).

## Aggregates

### CodingWorkspace

The files of one thread's coding work.

| Field | Meaning |
|---|---|
| owner | the thread's owner, fixed when the workspace is created; its directory is named by the SHA-256 of the owner's id, as the sandbox's per-account directories are today, so that the sandbox's account drain can remove it |
| thread | the thread it belongs to (one workspace per thread) |
| tree | the working files; mounted at the environment's workspace path, read-write in build mode and read-only in plan mode |
| baseline | the tree as imported; never changed after the import; mounted read-only, and only for an export |
| undo | the previous content of each file the editor changed, for `undo_edit`; never mounted |
| source digest | SHA-256 of the archive it was imported from, or none for an empty workspace |
| bytes, files | sizes, bounded by the workspace limit |
| created, last used, expires | times; `expires` is `last used` plus the retention |

Host layout, outside every guest except as stated:

```text
<CODING_WORKSPACE_ROOT>/<owner-hash>/thread-<thread-hash>/
├── tree/        # the only directory a session mounts
├── baseline/    # mounted read-only by the export sandbox only
├── undo/        # host-side only
└── meta.json    # host-side only: the fields above, no content
```

States: `absent`, `importing`, `ready`, `in use` (a session is live), `deleting`. Import, export and
delete are refused (409) while it is `in use`. It is deleted when it expires, when its owner deletes
it, when its thread is deleted and by the owner's erasure (principle II's later deletion step).

Rules: INV-COD-03 (the guest does every path operation; the baseline and the undo history are out
of the guest's reach), INV-COD-04 (owner, thread, routes, erasure).

### WorkspaceSession

One gVisor sandbox with one persistent shell, attached to one workspace for one attempt of one Run.

| Field | Meaning |
|---|---|
| workspace | the CodingWorkspace it mounts (at most one live session per workspace) |
| run, attempt | the Agent Mode Run and its attempt (the ledger epoch that is its lease) |
| mode | `plan` or `build`, from the Run's snapshot |
| environment | the name of the operator's environment image whose root it mounts read-only |
| opened, last call | times for the idle and lifetime limits |
| calls | the number of calls it served |

States and transitions:

```text
 (none) ──first coding call of an admitted attempt──> starting
 starting ──sandbox and shell up──> ready
 starting ──cannot start──> closed(sandbox_error)            the call is refused; no other runtime
 ready ──call admitted──> busy ──result returned──> ready
 busy ──timeout reached, command still running──> ready      the command keeps running; the result says so
 ready | busy ──attempt ends, is superseded or cancelled──> closed(run_ended | attempt_superseded | cancelled)
 ready | busy ──owner under erasure at admission──> closed(erasure)
 ready ──idle limit──> closed(idle)
 ready | busy ──lifetime limit──> closed(lifetime)
 ready | busy ──memory, process or disk limit──> closed(limit)
```

`closed` is final. A newer attempt of the same Run gets a new session; its first call closes the
older one first. Closing kills every process of the sandbox; the workspace stays.

Rules: INV-COD-02 (gVisor only, no network, no credential), INV-COD-05 (one live session, bound to
the attempt), INV-COD-06 (bounded), INV-COD-07 (no replay, atomic and undoable edits), INV-COD-08
(edit semantics), INV-COD-09 (modes), INV-COD-10 (record), INV-COD-11 (cut-off calls), PI-16.

### ContextCondensation

One recorded change to what a coding Run's model calls see. The thread itself never changes.

| Field | Meaning |
|---|---|
| kind | `mask` (old tool outputs replaced by placeholders up to a boundary), `summary` (the middle of the history replaced by one summary message) or `truncation` (old whole exchanges left out after a summary failed) |
| run, attempt, turn | where it was made |
| boundary | the id of the last message that it covers |
| summary message | for `summary`: the id of the thread message that holds the summary |
| digest | for `summary`: SHA-256 of the summary's content, in the event's evidence digest |
| tokens before, tokens after | the measured or estimated prompt size before and after |
| usage attempt | for `summary`: the accounted inference attempt that produced it |

Rules: INV-COD-12 (the system message, the thread's first user message, the Run's own request and
whole tool exchanges always stay; nothing stored is edited), INV-COD-13 (a summary is trusted only
when an event of this kind records it with a matching digest; it is accounted; exhaustion ends the
Run with `context_exhausted`).

## Value objects

- **PermissionMode**: `plan` (the workspace is mounted read-only and `file_editor` offers `view`
  only) or `build` (everything). A later `approve` mode would send changes to the client as
  `action_required`. The mode is part of the Run's snapshot and never widened by a request.
- **EnvironmentImage**: a name, a prepared read-only root filesystem, the guest path where the
  workspace is mounted (default `/workspace`) and what the toolset contains. Only the operator's
  allow-list (`CODING_ENVIRONMENTS`) names them; nothing is pulled at run time.
- **ToolCallOutcome**: `ok` (a command's non-zero exit code is still `ok`: it is the command's
  result), `refused` (a fixed text: outside the workspace, plan mode, not unique, and so on),
  `running` (returned at its timeout, still running), `failed` (the session failed; fixed text) and
  `unknown` (the worker was lost; closed by the harness, INV-HRN-09).
- **CompletionRequest** (in `accounting`): the validated and normalised route request: model,
  messages as text, tools, tool choice, completion budget, stream, include usage, reasoning effort,
  and the names of the parameters accepted and not applied.
- **ManagedModelCard** (in `accounting`): an entry of the managed registry: family, completion cap,
  context window (when verified), public, vision, tools and reasoning-effort support.
- **InFlightSlot** (in `accounting`): one of an owner's completions in flight, a Redis counter with
  an expiry so that a crashed process cannot hold a slot for ever.

## Proposed ledger vocabulary

Every event is an ordinary event of the Run's attempt (INV-LED-01 to INV-LED-08 and INV-HRN-10
apply), written in the transaction that makes the step, with details from the ledger's allow-list
only. New detail keys: `operation`, `outcome`, `exit_code`, `output_chars`, `truncated`,
`duration_ms`, `mode`, `environment`, `calls`, `boundary_message_id`, `summary_message_id`,
`tokens_before`, `tokens_after`, `usage_attempt_id`.

| Event type | Written when | Details |
|---|---|---|
| `coding_session_opened` | a session reaches `ready` | `mode`, `environment` |
| `coding_session_closed` | a session closes | `reason_code` (below), `calls`, `duration_ms` |
| `coding_call_finished` | a coding Action reaches a terminal status | `tool_name`, `operation`, `outcome`, `exit_code`, `output_chars`, `truncated`, `duration_ms` |
| `context_masked` | a mask boundary moves | `boundary_message_id`, `tokens_before`, `tokens_after`, `turn` |
| `context_truncated` | a failed summary leaves whole old exchanges out | `boundary_message_id`, `tokens_before`, `tokens_after`, `turn` |
| `context_summarised` | a summary is stored | `summary_message_id`, `boundary_message_id`, `tokens_before`, `tokens_after`, `usage_attempt_id`, `turn`; the digest is the event's evidence digest |

New reason codes: for `coding_session_closed`, `run_ended`, `attempt_superseded`, `cancelled`,
`idle`, `lifetime`, `limit`, `sandbox_error`, `erasure`; for the Run, `context_exhausted` (an
`agent_run_failed` of spec 014 with that code). `operation` is one of `command`, `input`, `reset`,
`view`, `create`, `str_replace`, `insert`, `undo_edit`. No event holds a command, a path, file
content, output, a summary's text or an error text.

## What the client is told

- Through the route: OpenAI objects and error objects with fixed texts (contracts/chat-completions.md).
- In a coding Run: each tool result is the text that the model sees (a capped command output, a
  numbered excerpt of a file, or a fixed refusal); a Run that cannot continue ends with a fixed text
  and its reason code, as every Agent Mode Run does (INV-HRN-05).
- Through the workspace routes: sizes and times only; the content leaves only as an exported file of
  the owner.

## Settings (proposed names and defaults; measured before they are fixed)

| Setting | Default | Contract |
|---|---|---|
| `OPENAI_COMPAT_ENABLED` | `false` | chat-completions |
| `OPENAI_COMPAT_MAX_BODY_BYTES` | 4 MiB | chat-completions |
| `OPENAI_COMPAT_MAX_MESSAGES` | 4,096 | chat-completions |
| `OPENAI_COMPAT_MAX_TOOLS` | 128 | chat-completions |
| `OPENAI_COMPAT_MAX_IN_FLIGHT` | 8 per owner | chat-completions |
| `OPENAI_COMPAT_KEEPALIVE_SECONDS` | 15 | chat-completions |
| `CODING_ENVIRONMENTS` | the coding toolset only | workspace-session |
| `CODING_WORKSPACE_ROOT`, `CODING_WORKSPACE_BYTES`, `CODING_WORKSPACE_RETENTION_SECONDS` | sandbox state directory, 1 GiB, 72 hours | workspace-session |
| `CODING_SESSION_IDLE_SECONDS`, `CODING_SESSION_LIFETIME_SECONDS` | 600, 14,400 | workspace-session |
| `CODING_SESSION_MEMORY_BYTES`, `CODING_SESSION_PROCESSES`, `CODING_SESSION_TMP_BYTES` | 2 GiB, 256, 512 MiB | workspace-session |
| `CODING_SESSIONS_PER_OWNER` | 2 | workspace-session |
| `CODING_CALL_TIMEOUT_SECONDS` (default, maximum), `CODING_NO_OUTPUT_SECONDS` | 120 and 600, 30 | coding-tools |
| `CODING_MAX_OUTPUT_CHARS`, `CODING_MAX_EDIT_BYTES`, `CODING_UNDO_DEPTH` | 30,000, 1 MiB, 10 per file | coding-tools |
| `CODING_CONDENSE_AT`, `CODING_CONDENSE_TARGET`, `CODING_KEEP_RECENT_EXCHANGES`, `CODING_SUMMARY_MAX_TOKENS` | 0.8, 0.5, 10, 4,096 | context-condensation |

## Process invariant

- **PI-16** (spans `coding`, `harness`, `sandbox`): a coding command runs only while its Run's
  attempt is current, inside the sandbox made for that attempt, and has no effect after the attempt
  ends.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| identity (002) | the key check (and, on the route, the bearer); the erasure fence at every admission |
| conversation (003) | a workspace belongs to a thread; a summary is a message of it; the metadata key `condensation` is reserved for the engine |
| agent (004) | the Assistant declares `coding` with its mode and must be in Agent Mode |
| runs (005) | the Run's snapshot decides; every coding call is an Action; PG-01 lives here |
| ledger (006) | the events above; their detail keys join the allow-list |
| accounting (007) | the route's attempts; the summary calls of phase 3; the context window of each model |
| tooling (009) | `terminal` and `file_editor` join the platform tool names |
| sdk (012) | workspace methods |
| sandbox (013) | the seam gains a session launch kind and environment images; admission by attempt |
| harness (014) | the attempt is the session's lease; closing the attempt closes the session; no replay |
