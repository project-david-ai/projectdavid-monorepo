# Contract: clients and self-hosted deployments

Proposed; nothing here exists yet. Added on 2026-12-17 in the review of this design (research D29 to
D34): a client app (a terminal CLI, a UI or an IDE) must be able to drive the coding agent, on the
hosted platform and on a self-hosted Core alike. Rules: INV-COD-18 and INV-INF-13
([proposed-invariants.md](proposed-invariants.md)). The routes it relies on:
[workspace-session.md](workspace-session.md), [coding-tools.md](coding-tools.md) and
[chat-completions.md](chat-completions.md).

## 1. Two kinds of client

| Client | What it uses | Where the work runs |
|---|---|---|
| An app that drives Core's coding agent (a CLI, a UI, an IDE extension) | the SDK, or the REST routes: an Assistant with the coding tool, threads, files, the workspace, Runs and their stream | Core's loop, and the session sandbox |
| An agent that brings its own loop (OpenHands, OpenCode, Aider, an editor's agent) | the OpenAI-compatible route, for model calls only | on the client's machine; Core runs no tool (INV-INF-10) |

Both work the same way against the hosted platform and a self-hosted Core: the client sets a base
URL and a key, and nothing else differs.

## 2. SDK methods (phase 2a; spec 012)

The Python SDK (`projectdavid`) gains a `workspaces` client (research E27: it has none today). The
rest of what a coding client needs exists.

| Method | What it does | Returns |
|---|---|---|
| `client.workspaces.create(thread_id)` | `PUT /v1/threads/{thread_id}/workspace` with `{}` | the status |
| `client.workspaces.import_archive(thread_id, file_id)` | `PUT` with `{"source_file_id": ...}` | the status |
| `client.workspaces.upload_directory(thread_id, path, include_ignored=False, include_git=False)` | packs a local directory into a `.tar.gz` (in a git repository, the files git lists as tracked or as untracked and not ignored; otherwise every file; never `.git` unless asked), uploads it through the Files service and imports it; refuses before uploading when the archive is over the workspace limit | the status |
| `client.workspaces.retrieve(thread_id)` | `GET .../workspace` | the status, or `None` |
| `client.workspaces.export(thread_id, format="diff")` | `POST .../workspace/export` (`diff` or `archive`) | the file's id |
| `client.workspaces.download_diff(thread_id)` | an export as a diff, then the file's content | the diff's text |
| `client.workspaces.delete(thread_id)` | `DELETE .../workspace` | `None` |

Used as they are: `client.assistants.create_assistant(..., tools=[{"type": "coding", "mode":
"build"}], agent_mode=True)`, the thread, message, file and Run methods, and the event stream
(`stream_events`). The `coding` type joins the shared list of platform tools in
`projectdavid_common` (`PLATFORM_TOOLS`, research E30), so that the SDK and Core accept it alike.

## 3. Stream events for coding calls (phase 2a; INV-COD-18)

Core sends four new frame types in the Run's stream, beside the ones that the code interpreter and
the computer shell send today (`code_status`, `shell_status`, `hot_code_output`, research E26), and
the SDK maps each to a typed event:

| Frame `type` | Fields | SDK event |
|---|---|---|
| `coding_call` | `action_id`, `tool`, `operation`, `mode`, and `command` (for `terminal`) or `path` (for `file_editor`) | `CodingCallEvent` |
| `coding_output` | `action_id`, `content`: a piece of the command's output, terminal control sequences removed | `CodingOutputEvent` |
| `coding_edit` | `action_id`, `path`, `operation`, `diff`: the change as a unified diff | `CodingEditEvent` |
| `coding_result` | `action_id`, `outcome`, `exit_code`, `duration_ms`, `truncated`, and in phase 2b `refused_hosts` | `CodingResultEvent` |

- The frames go only to the stream of the request that drives the Run, whose key is the Run's
  owner's, as every frame does today. They are never stored or logged; the record keeps only the
  facts that INV-COD-10 allows.
- Output and diffs in the stream are capped per call like the output the model sees (30,000
  characters, head and tail kept, coding-tools.md section 3).
- Closing the stream cancels the Run, as it does for every Run today (research E31): the session
  closes with its attempt, and the workspace keeps every change made so far. A client that comes
  back, or a second client, reads what the model saw from the thread's tool messages and the Run's
  progress from `GET /v1/runs/{run_id}/harness`, and continues with a new message on the same
  thread; live output is not replayed. Runs that go on without their stream are a later decision
  (research M13, R14).
- An SDK that predates these types skips them (it skips every frame type it does not know), and
  nothing else in the stream changes.

## 4. Self-hosted deployments

| Part | Hosted platform | Self-hosted Core |
|---|---|---|
| Coding Runs (Core's agent, phases 2a and 3) | any model the Assistant names | the same: an owner's provider key (BYOK), the deployment's own `vllm/` or `ollama/` servers (research E28), or managed models where the deployment has them |
| Sessions | gVisor (spec 013) | the same; a host that cannot run gVisor refuses every coding call, and the sandbox's doctor command says why (research E29) |
| Network for sessions (phase 2b) | the egress proxy | the same container, added to the self-host stack (below) |
| The OpenAI-compatible route (phase 1) | managed models only | managed models where present, plus the sources the operator turns on (below) |
| Condensation (phase 3) | windows from the managed registry | windows from the operator's map of model limits (below) |

### Route sources (phase 1; INV-INF-13)

`OPENAI_COMPAT_SOURCES`, default `managed`, is a comma-separated set:

| Source | Models | Billing |
|---|---|---|
| `managed` | the managed models (chat-completions.md) | the managed transport: admission and settlement |
| `local` | the models of the deployment's own servers that the operator lists in `MODEL_LIMITS` (prefixes `vllm/` and `ollama/`) | none |
| `provider_keys` | the models of the providers for which the key's owner registered a provider key (the provider-key routes that exist) | none; the owner's provider bills the owner |

For `local` and `provider_keys`, each call is still an inference usage attempt of the key's owner,
recorded where usage persistence is on; the request contract, the fixed errors, the limits and the
rules of chat-completions.md (no tool run, nothing stored) hold; 402 never applies. The route never
uses another owner's provider key, and never sends a call to the managed billing service unless it
is a managed model. The hosted platform keeps `managed` alone (M1, M15).

### Model limits (phase 1; used by phases 2a and 3)

`MODEL_LIMITS` is a JSON map from a model name to `{"context_window": <tokens>,
"max_completion_tokens": <tokens>}` for models outside the managed registry. The route lists models
and caps completions by it; a coding Run whose Assistant leaves the maximum on Auto asks for its
completion cap (FR-021); condensation takes its window (context-condensation.md, section 1). A model
that has no window anywhere gets `CODING_DEFAULT_CONTEXT_WINDOW` (32,768) for condensation.

### The self-host stack (`packages/platform`)

- Phase 2a: the env example documents the coding settings (data-model.md, Settings), with network
  off; the sandbox service needs nothing new beyond gVisor, which is already its default.
- Phase 2b: the compose file gains the egress proxy on a network of its own, not the one network that
  every service shares today (research E29), and a volume shared with the sandbox for the sessions'
  sockets, in the root file and its packaged copy alike (a test keeps them equal, research E28). The
  launcher (`pdavid`), which already generates the deployment's secrets into `.env`, creates the
  egress CA files on first start and never overwrites them.
- Local models: the stack's vLLM and Ollama overlays already point the API at a server of the
  deployment (research E28); the operator lists each model it serves in `MODEL_LIMITS` and turns on
  `local`.
- A stack from before phase 2b has no proxy: its sessions have no network (they fail closed), and
  the start-up log says so when a declaration asks for network.

## 5. The CLI (a later phase)

A reference command-line client in the SDK package, a thin layer over sections 2 and 3:

```text
projectdavid-code "make the failing test in tests/test_parser.py pass" [--plan] [--network] [--model <name>] [--continue]
```

1. Packs the current repository (`upload_directory`), creates or continues a thread for it, and
   imports the workspace.
2. Creates or reuses a coding Assistant (build, or plan with `--plan`), sends the request and
   starts the Run.
3. Shows the coding events as they arrive: each command and its output, each edit as a diff, and the
   model's text.
4. At the end, exports the diff, shows its summary, and applies it to the local checkout with
   `git apply` only after the user confirms. It never commits or pushes.

The same command works against the hosted platform and a self-hosted Core (the base URL and key are
the SDK's settings). `--continue` sends the next message on the same thread, so the workspace and
the conversation carry over (research D14). An interrupted CLI (Ctrl-C, a lost connection) cancels
the Run (research E31); it says so, applies nothing, and `--continue` picks the work up from the
workspace.

## 6. Editors

- An editor extension can call the REST routes or run the CLI.
- An agent that runs inside the editor and needs only models uses the OpenAI-compatible route
  (section 1).
- The Agent Client Protocol standardises how an editor talks to a coding agent (research O15). An
  adapter that exposes Core's coding agent to editors that speak it is a later decision (M16).
- Not designed here: tools that run on the user's own machine, where the files stay local and the
  platform runs only the loop and the model, through the `action_required` flow that client tools
  use today. It trades the sandbox for the user's approval of every change and command, and needs its
  own design (M16).
