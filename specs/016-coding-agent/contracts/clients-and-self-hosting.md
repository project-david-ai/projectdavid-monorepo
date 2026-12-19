# Contract: clients and self-hosted deployments

Sections 2 and 3 (the SDK's workspace client and the coding frames) were built for phase 2a on
2026-12-19 (tasks T022, T028); the rest of what is marked phase 2a or 2b is as proposed. Added on 2026-12-17 in the review of this design (research D29 to
D37, M15 and M16 decided the same day): a client app (a terminal CLI, a UI or an IDE) must be able
to drive the coding agent, on the hosted platform and on a self-hosted Core alike. Rules:
INV-COD-18, INV-INF-13 and INV-TRN-03 ([proposed-invariants.md](proposed-invariants.md)). The
routes it relies on: [workspace-session.md](workspace-session.md), [coding-tools.md](coding-tools.md)
and [chat-completions.md](chat-completions.md).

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
the SDK maps each to a typed event. Every frame also carries the Run's `run_id`:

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
| Coding Runs (Core's agent, phases 2a and 3) | any model of the Run path that has a tool loop: a managed model, billed from the owner's credit, or a provider's model with the owner's own key (research D36, E32) | the same, plus the deployment's own open models: its vLLM deployments of Hugging Face models, its fine-tuned models (each for its owner only, INV-TRN-03) and its Ollama models (research E28, E33) |
| Sessions | gVisor (spec 013) | the same; a host that cannot run gVisor refuses every coding call, and the sandbox's doctor command says why (research E29) |
| Network for sessions (phase 2b) | the egress proxy | the same container, added to the self-host stack (below) |
| The OpenAI-compatible route (phase 1) | managed models only | managed models where present, plus the deployment's own open models when the operator turns them on (below) |
| Condensation (phase 3) | windows from the managed registry | windows from the deployments' records or the operator's map of model limits (below) |

A Run that declares the coding tool with a chat-only route (today the direct DeepSeek Flash route,
research E32) is refused when its stream is requested, with a fixed text (INV-COD-01).

### Route sources (phase 1; INV-INF-13)

`OPENAI_COMPAT_SOURCES`, default `managed`, is a comma-separated set:

| Source | Models | Billing |
|---|---|---|
| `managed` | the managed models (chat-completions.md) | the managed transport: admission and settlement |
| `local` | the open models that the deployment serves itself (research D31, E33): base models downloaded from Hugging Face with an active vLLM deployment, as `vllm/<Hugging Face path>`, for every owner of the deployment; fine-tuned models with an active deployment, as `vllm/ftm_<id>`, for their owner only (INV-TRN-03); and models of the deployment's own vLLM or Ollama servers that the operator lists in `MODEL_LIMITS` (for example `ollama/<model>`) | none |

For `local`, each call is accounted as the Run path accounts a call to the deployment's own
inference, which records no usage attempt today (research E35, M17); the request contract, the
fixed errors, the limits and the rules of
chat-completions.md (no tool run, nothing stored) hold; 402 never applies. A call goes only to the
deployment's own inference, through the worker that the Run path uses for that model, never to an
address the caller names and never to the managed billing service. An inactive deployment's model is
not listed and is `model_not_found`.

Provider keys are not a source of the route (decided on 2026-12-17, research M15): an agent that
brings a provider key can call that provider directly. The hosted platform keeps `managed` alone
(M1).

### Model limits (phase 1; used by phases 2a and 3)

`MODEL_LIMITS` is a JSON map from a model name to `{"context_window": <tokens>,
"max_completion_tokens": <tokens>}` for models outside the managed registry. A model with an active
deployment takes its window from its deployment's record (`max_model_len`, research E33) unless the
map names it; a model that the map does not cap gets 4,096 completion tokens, the cap of Core's
stateless mode today (research E3). The route lists models and caps completions by these values; a
coding Run whose Assistant leaves the maximum on Auto asks for the completion cap (FR-021);
condensation takes the window (context-condensation.md, section 1). A model that has no window
anywhere gets `CODING_DEFAULT_CONTEXT_WINDOW` (32,768) for condensation.

### The self-host stack (`packages/platform`)

- Phase 2a: the env example documents the coding settings (data-model.md, Settings), with network
  off; the sandbox service gains the named volume `coding_workspaces` for the workspaces, in every
  compose file that the platform ships and in no other service (research D42), and needs nothing
  else beyond gVisor, which is already its default.
- Phase 2b: the compose file gains the egress proxy on a network of its own, not the one network that
  every service shares today (research E29), and a volume shared with the sandbox for the sessions'
  sockets, in the root file and its packaged copy alike (a test keeps them equal, research E28). The
  launcher (`pdavid`), which already generates the deployment's secrets into `.env`, creates the
  egress CA files on first start and never overwrites them.
- Local models: the base and fine-tuned models that the deployment's training and inference
  services deploy are found in its registry (research E33); a model of the stack's own vLLM or
  Ollama server (the overlays, research E28) is listed in `MODEL_LIMITS`; the operator turns on
  `local` in `OPENAI_COMPAT_SOURCES`.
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

The step after the CLI (decided on 2026-12-17, research D35 and M16): an Agent Client Protocol mode
of the same CLI, `projectdavid-code --acp`, which an editor starts as its agent and talks to over
stdio (ACP v1, through the protocol's Python SDK, research O15).

| ACP | The coding agent |
|---|---|
| `initialize`, `session/new` | the CLI's start: pack the editor's working directory, create or continue the thread, import the workspace |
| `session/set_mode` | `plan` or `build`, the Assistant's coding mode |
| `session/prompt` | a message on the thread and a Run; `session/cancel` closes the stream, which cancels the Run (research E31) |
| `session/update` with tool calls | each `coding_call` as a tool call (kind `execute` for `terminal`, `read` or `edit` for `file_editor`), its `coding_output` as text content, its `coding_edit` as a diff, its `coding_result` as the call's status |
| `session/request_permission`, then `fs/write_text_file` | at the end, the exported diff is applied to the editor's files only after the user accepts; nothing is committed or pushed |

- Reach (research O16, O17): Zed and JetBrains IDEs natively, Neovim and Emacs through plugins, and
  VS Code, Cursor and Windsurf through the ACP client extensions on the Marketplace and Open VSX.
- The work still runs in the platform's session sandbox; the editor's own terminal and file reads
  (`terminal/*`, `fs/read_text_file`) are not used by the agent.
- An agent that runs inside the editor and needs only models uses the OpenAI-compatible route
  (section 1).
- Later, if needed: a VS Code extension over the CLI's event stream, for VS Code, Cursor and
  Windsurf (published to the Marketplace and to Open VSX).
- Not designed here: tools that run on the user's own machine, where the files stay local and the
  platform runs only the loop and the model, through the `action_required` flow that client tools
  use today. It trades the sandbox for the user's approval of every change and command, and needs its
  own design.
