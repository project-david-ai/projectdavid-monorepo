# Contract: clients and self-hosted deployments

Sections 2 and 3 (the SDK's workspace client and the coding frames) were built for phase 2a on
2026-12-19 (tasks T027, T028), and what section 4 marks phase 2a or 2b in those phases (tasks T029,
T054 and T037), and what it marks phase 2c in that phase (task T070, 2026-12-19; research D49 to
D62, [git-push.md](git-push.md)), and what it marks phase 3 in that phase (tasks T039 and T040,
2026-12-19), and sections 5 and 6 (the CLI and its ACP mode, tasks T044 and T046, 2026-12-19;
research D77 and D78), and the Responses API for agents that speak it (tasks T048, 2026-12-19;
research O36 and D82, [responses-api.md](responses-api.md)), and Anthropic's Messages API for
agents that speak only that (tasks T076, 2026-12-20; research O37 and D83,
[anthropic-messages.md](anthropic-messages.md)), and what a client sees of the check of a Run's work
and what its settings are (tasks T118 to T122, 2026-12-23; [work-check.md](work-check.md)); the rest is
as proposed. Added on 2026-12-17 in the
review of this design (research D29 to D37, M15 and M16 decided the same day): a client app (a
terminal CLI, a UI or an IDE) must be able to drive the coding agent, on the hosted platform and on
a self-hosted Core alike. Rules: INV-COD-18, INV-INF-13 and INV-TRN-03
([proposed-invariants.md](proposed-invariants.md)). The routes it relies on:
[workspace-session.md](workspace-session.md), [coding-tools.md](coding-tools.md),
[chat-completions.md](chat-completions.md), [responses-api.md](responses-api.md) and
[anthropic-messages.md](anthropic-messages.md).

## 1. Two kinds of client

| Client | What it uses | Where the work runs |
|---|---|---|
| An app that drives Core's coding agent (a CLI, a UI, an IDE extension) | the SDK, or the REST routes: an Assistant with the coding tool, threads, files, the workspace, Runs and their stream | Core's loop, and the session sandbox |
| An agent that brings its own loop (OpenHands, OpenCode, Aider, Codex, Claude Code, an editor's agent) | the OpenAI-compatible route, for model calls only: Chat Completions, the Responses API for an agent that speaks only that (Codex, research O36), or Anthropic's Messages API for one that speaks only that (Claude Code, research O37) | on the client's machine; Core runs no tool (INV-INF-10) |

Both work the same way against the hosted platform and a self-hosted Core: the client sets a base
URL and a key, and nothing else differs.

## 2. SDK methods (phase 2a; spec 012)

The Python SDK (`projectdavid`) gains a `workspaces` client (research E27: it has none today). The
rest of what a coding client needs exists.

| Method | What it does | Returns |
|---|---|---|
| `client.workspaces.create(thread_id)` | `PUT /v1/threads/{thread_id}/workspace` with `{}` | the status |
| `client.workspaces.import_archive(thread_id, file_id)` | `PUT` with `{"source_file_id": ...}` | the status |
| `client.workspaces.upload_directory(thread_id, path, include_ignored=False, include_git=False)` | packs a local directory into a `.tar.gz` (in a git repository, the files git lists as tracked or as untracked and not ignored; otherwise every file; never `.git` unless asked), uploads it through the Files service and imports it, then deletes the uploaded archive, whatever the import's answer (research E54); refuses before uploading when the archive is over the workspace limit | the status |
| `client.workspaces.retrieve(thread_id)` | `GET .../workspace` | the status, or `None` |
| `client.workspaces.export(thread_id, format="diff")` | `POST .../workspace/export` (`diff` or `archive`) | the file's id |
| `client.workspaces.download_diff(thread_id)` | an export as a diff, then the file's content; the exported file is deleted once read (E54) | the diff's text |
| `client.workspaces.download_diff_bytes(thread_id)` | the same (added with the CLI, T044) | the diff's bytes, as they are, for a binary patch |
| `client.workspaces.delete(thread_id)` | `DELETE .../workspace` | `None` |

Phase 2c adds the owner's link to a GitHub account and a workspace cloned from a repository
(git-push.md, section 2), and task T074 a pull request from the workspace's branch (git-push.md,
section 10):

| Method | What it does | Returns |
|---|---|---|
| `client.git.start_github_link()` | `POST /v1/git/links/github` | the sign-in address and its expiry, for the client to open in a browser |
| `client.git.complete_github_link(code, state)` | `POST /v1/git/links/github/complete`, with the code and the state that the client's callback page received | the link |
| `client.git.retrieve_github_link()` | `GET /v1/git/links/github` | the link, or `None` |
| `client.git.delete_github_link()` | `DELETE /v1/git/links/github` | `None` |
| `client.git.list_repositories(account=None)` | `GET /v1/git/repositories` (T256; git-push.md, section 12) | the repositories that a workspace can be made from, for a client that offers them to choose from, and whether these are all |
| `client.git.list_branches(repository)` | `GET /v1/git/repositories/{owner}/{name}/branches`, for a repository as a list names it | its default branch, its branches, the prefix of a session's own branch, and whether these are all |
| `client.workspaces.create_from_repository(thread_id, repository, branch=None, base=None)` | `PUT .../workspace` with `{"repository": ..., "branch": ..., "base": ...}` | the status, with the repository, the branch and the base commit |
| `client.workspaces.open_pull_request(thread_id, title, body=None, base=None, draft=False)` | `POST .../workspace/pull-request` with the title, and the text, the base and `draft` when given; Core opens it from the workspace's branch (no argument names the head), into the repository's default branch when `base` is left out; a blank title is refused before any request | the pull request's `number`, `url`, `head`, `base` and `draft`, and `created`, false when one from that branch into that base was open already |

The callback page that receives the code belongs to the client (a page of a UI, or a listener of a
CLI on the user's own machine) and is the address that the operator registered for the app; the
client completes the link with the owner's own key, never with another's.

Task T047 adds the owner's network credentials (network-credentials.md, section 2); the client is
synchronous, like `client.git` and `client.workspaces`, which have no asynchronous form either:

| Method | What it does | Returns |
|---|---|---|
| `client.network_credentials.put_credential(host, *, kind, value, username=None, header=None)` | `PUT /v1/coding/network-credentials/{host}` with the fields that the kind uses; a host or a value that is not text, and a kind that is not `bearer`, `basic` or `header`, are refused before any request, in words that never repeat the value; the rest is Core's to refuse | the credential as it is shown (never its value) |
| `client.network_credentials.retrieve_credential(host)` | `GET .../{host}` | the credential as it is shown, or `None` |
| `client.network_credentials.list_credentials()` | `GET /v1/coding/network-credentials` | the owner's credentials as they are shown, oldest first |
| `client.network_credentials.delete_credential(host)` | `DELETE .../{host}` | `True`, or `False` when there was none |

Core's 403, 409 and 503 reach the caller as the SDK's HTTP errors, with Core's fixed texts.

Task T045 adds the decision on a call of an approve-mode Run that waits (coding-tools.md,
section 7):

| Method | What it does | Returns |
|---|---|---|
| `client.actions.decide_coding_call(action_id, approve)` | `POST /v1/actions/{action_id}/decision` with `{"decision": "approve"}` or `{"decision": "decline"}`; an id that is not one call's is refused before any request; Core's 404 and 409 reach the caller as the SDK's HTTP errors | `{"action_id": ..., "decision": ...}`, the decision `approved` or `declined` |

Task T079 adds the owner's messages to a coding Run while it works (steering; coding-tools.md,
section 8):

| Method | What it does | Returns |
|---|---|---|
| `client.runs.steer(run_id, content)` | `POST /v1/runs/{run_id}/steering` with `{"content": ...}`; an id that is not one Run's, and content that is not text or is blank, are refused before any request; Core's 404, 409 and 503 reach the caller as the SDK's HTTP errors | `{"id": "steer_...", "run_id": ..., "waiting": ...}`: the message's id, and how many messages wait for the Run with it |

Task T080 adds coding Runs that keep running when their stream closes (coding-tools.md, section 9):

| Method | What it does | Returns |
|---|---|---|
| `client.inference.stream_inference_response(..., keep_running=True)`, and `keep_running` on the synchronous stream's `stream_chunks` and `stream_events` | the Run's stream with `"keep_running": true` (sent only when asked; with `stream=False` refused before any request). When the connection is lost, or Core lets the reader go because it fell behind, the stream is followed again with `GET /v1/runs/{run_id}/stream` and the id of the last frame read (`Last-Event-ID`), five times in a row at most, after waits of 1, 2, 4, 8 and 16 seconds (none after Core let the reader go); a frame read starts the count again. A request that never reached Core (no connection), and a refusal, are not followed; a 5xx of a follow is followed again; a Run with nothing to follow (404) ends the stream with the error that lost it | the chunks, each frame once, in order |
| `client.inference.follow_run_stream(run_id, after=None)`, and `follow_chunks(after=None)` and `follow_events(after=None)` on the synchronous stream | follows such a Run from any process, after the frame `after` or from the start of what Core keeps, and again after a lost connection as above; an id that is not one Run's, and an `after` that is not a frame's id, are refused before any request; Core's 404 reaches the caller as the SDK's HTTP error | the chunks, or the typed events |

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
| `coding_call` | `action_id`, `tool`, `operation`, `mode`, and `command` (for `terminal`) or `path` (for `file_editor`); since T127 `note`: what the model says that the call is for, on one line of at most 200 characters, when it says so; since T126 `background` (`true`) for a command that starts in the background, or `background_id` for a call that waits for, types into or stops one that runs there; since T141, for a call that goes out of the session, what it sends: `query`, `url` and `page` for a web tool, or `server`, `name` and `arguments` (JSON text) for the tool of an MCP server, whose `tool` is the name that the model called (coding-tools.md, section 13) ; since T216, for `invoke_skill`, the skill's `name` in place of a command or a path | `CodingCallEvent` |
| `coding_output` | `action_id`, `content`: a piece of the command's output, terminal control sequences removed; since T141 what a call outside the session brought, in one piece | `CodingOutputEvent` |
| `coding_edit` | `action_id`, `path`, `operation`, `diff`: the change as a unified diff | `CodingEditEvent` |
| `coding_result` | `action_id`, `outcome`, `exit_code`, `duration_ms`, `truncated`, and since phase 2b `refused_hosts`: at most five hosts whose requests the egress proxy refused during the call; in phase 2c `pushes`: one entry per push of the call, with the branch, the outcome (`pushed`, `refused`, `rejected` or `failed`) and the old and new commit ids; since T045 the outcome `declined` or `expired` for an approve-mode call that did not run; since T126 `background`: one entry for each command in the background that the answer tells of, with the `action_id` of the call that started it, its `number`, its `state` (`running`, `ended` or `stopped`), its `exit_code` and its `duration_ms`; `new_session` (`true`) when the thread's last session is gone, and all that ran in it; and since T128 `guide`: the repository's file for agents that the model was given with this call, by its name (`file`), how much of it (`chars`) and whether it was cut (`truncated`), never its text; since T170, of a call of the platform's own (since T233 the one reading of a change; before it also a test run), `told`: what the model is told of it, without the command's output; since T216 `skills`: the repository's skills that the model was told of with this call (`count`, `names`) | `CodingResultEvent` |
| `coding_approval` (T045) | `action_id`, `tool`, `operation`, `seconds` (how long the call waits), and `command` (for `terminal`) or `path` with, as the call has them, `file_text`, `old_str`, `new_str` and `insert_line` (for `file_editor`): what an approve-mode call would do, each text whole and none over 30,000 characters (coding-tools.md, section 7), with the `note`, the `background` and the `background_id` of its `coding_call`; since T141 the fields of a call outside the session, as its `coding_call` has them, also in plan mode for the tool of an MCP server; from T170 until T233 also `check`, for the platform's own run of the tests (`early`, while the Run had steps left, or `final`, without whose yes the Run could not end as checked), which no Run sends any more; it follows the call's `coding_call` and waits for `actions.decide_coding_call` | `CodingApprovalEvent` |
| `coding_steering` (T079) | `status` and `ids` (`action_id` is null): `taken` with the ids of the owner's messages that a turn boundary took in, or `left` with those that the Run did not take in before it completed; never their text | `CodingSteeringEvent` |
| `coding_stream` (T080) | `status`, and `frames` or `bytes`: what the stream of a Run that keeps running says of itself (coding-tools.md, section 9): `lost` (`frames`: how many are gone, when known), `omitted` (`bytes`: the size of a frame too long to keep), `worker_lost`, `ended` or `gone`; `behind` is the SDK's own and never an event | `CodingStreamEvent` (`status`, `frames`, `size`) |
| `coding_explore` (T081) | `action_id`, `event` and its fields (coding-tools.md, section 10): `started` (`tasks`), `refused`, `explorer_started` (`explorer`, `explorer_run_id`), `explorer_call` (`explorer`, `tool`, `operation`, `command` or `path`, and `note`, `background` and `background_id` as in a `coding_call`), `explorer_finished` (`explorer`, `outcome`, `report_chars`) and `finished` (`outcome`, `explorers`); never a task or a report | `CodingExploreEvent` (`event`, `tasks`, `explorer`, `explorer_run_id`, `tool`, `operation`, `command`, `path`, `note`, `background`, `background_id`, `outcome`, `report_chars`, `explorers`) |
| `coding_tasks` (T217) | `action_id` and `tasks`: the whole task list as the model just wrote it with `task_tracker`, each task with its `title`, its `status` (`todo`, `in_progress` or `done`) and, when it has them, `notes`; no `coding_call` or `coding_result` stands for that tool (coding-tools.md, section 15) | `CodingTasksEvent` |

- The frames go only to the stream of the request that drives the Run, whose key is the Run's
  owner's, as every frame does today, and, for a Run that keeps running when its stream closes
  (T080), to its buffer, which only its owner follows. They are never stored in a table or logged;
  the record keeps only the facts that INV-COD-10 allows.
- Output and diffs in the stream are capped per call like the output the model sees (30,000
  characters, head and tail kept, coding-tools.md section 3). So is what a `coding_call` shows of a call
  that nobody decides on; one that waits for a yes is shown whole (T157).
- **The end of a coding Run (tasks T119, T233, [work-check.md](work-check.md)).** The platform's look at what was
  changed sends the client nothing. The one reading of the change, where the operator switched it on
  (`CODING_REVIEW`, T236), shows as a `coding_call` of `terminal` whose
  `operation` is `check`, with its note beside it, then what was found in `coding_output`, and a `coding_result`
  without an exit code, whose `told` (tasks T170; the SDK's `CodingResultEvent.told`) is what the model was told of
  it. The platform's line that names left-out files comes as one more `content` frame after the last reply. A thread
  that an earlier release checked holds its test runs as calls of the same operation.
- **Calls that run at the same time (tasks T122).** The frames of such calls come in the order of the calls,
  one call's after another's, as if they had run one by one. No client has to know of it.
- **Calls outside the session (tasks T141 to T144).** A client tells one by its `operation`: `web_search`,
  `web_read`, `web_scroll`, `web_find` or `mcp_call`. Its `tool` is no word of the platform's for `mcp_call`:
  a server's owner chose it. The `web_status` frames that a web tool sends in every Run stand between the
  `coding_call` and the `coding_result`, and each carries the call's `tool_call_id`; a client that shows the
  call need not show them. All these texts, and what comes back, were written by a model or by others: a
  client shows them as text, makes no link of an address by itself, and asks nobody for a yes without
  showing the whole of what would be sent. A client that predates them has a call without a command or a
  path to show, and in approve mode a question about it: the owner should answer no, or use a newer client.
- Closing the stream cancels the Run, as it does for every Run (research E31), unless the owner
  streamed it with `keep_running` (T080): the session closes with its attempt, and the workspace
  keeps every change made so far. A client that comes back, or a second client, reads what the
  model saw from the thread's tool messages and the Run's progress from `GET
  /v1/runs/{run_id}/harness`, and continues with a new message on the same thread; live output is
  not replayed. A Run streamed with `keep_running` goes on instead, and its owner follows its
  stream again from its buffer (coding-tools.md, section 9), after the last frame read.
- An SDK that predates these types skips them (it skips every frame type it does not know), and
  nothing else in the stream changes. An SDK that knows a type and not one of its later fields leaves
  the field out, so a client of its own should show the fields that T126 to T128 add: without them a
  call that waits for a background command, or stops it, looks like one that does nothing.
- **What a client says of a call** (tasks T129). A `note` is the model's own word. A client may show it
  beside a call, never in place of it, and an owner who decides sees all that the call would do: its
  whole `command`, also one that comes with a new start of the shell (`operation` `reset` with a
  `command`), whether it starts in the background, and which command there it is about. All of it means
  every line, however many they are (T157): a client that cannot show a text whole says so beside its
  question and never cuts one without a word. It also says what nobody would see in the text, because
  a character that is drawn as nothing, or a stretch of blank lines, can make a command look like another
  one. A command goes on in the background when a later call's result says so, and has ended when one says `ended` or
  `stopped`, or `new_session`, or when its Run ends.
- **A yes that came too late** (T158, T183). A yes is no promise that the call runs: the shell for which a command was
  written can be gone by then, or another command can have taken its place. Its `coding_result` says `refused`, with
  `new_session` where the session is a new one, a `coding_output` before it says why in words, and no yes is asked
  for the commands behind it in the same reply. A client shows that like any other result; the model reads the same
  words and asks again.

## 4. Self-hosted deployments

| Part | Hosted platform | Self-hosted Core |
|---|---|---|
| Coding Runs (Core's agent, phases 2a and 3) | any model of the Run path that has a tool loop: a managed model, billed from the owner's credit, or a provider's model with the owner's own key (research D36, E32) | the same, plus the deployment's own open models: its vLLM deployments of Hugging Face models, its fine-tuned models (each for its owner only, INV-TRN-03) and its Ollama models (research E28, E33) |
| Sessions | gVisor (spec 013) | the same; a host that cannot run gVisor refuses every coding call, and the sandbox's doctor command says why (research E29) |
| Network for sessions (phase 2b) | the egress proxy | the same service, in every compose file that the platform ships (below); off until the operator turns it on |
| Pushes from sessions (phase 2c) | the git proxy, with the platform's GitHub App | the same service, in every compose file that the platform ships; off until the operator turns it on, with a GitHub App that the operator registers for the deployment (below) |
| The OpenAI-compatible route (phase 1; the Responses API since T048, the Anthropic Messages API since T076) | managed models only | managed models where present, plus the deployment's own open models when the operator turns them on (below), in every dialect |
| Condensation (phase 3, built 2026-12-19) | windows from the managed registry | windows from the record of the deployment that serves the call, then the operator's map of model limits, else a default (below); the summary call goes to the same server as the Run's calls |

A Run that declares the coding tool with a model that cannot call tools (today a deployment's own model
whose family has no form for them) fails with a fixed text before the model is asked (INV-COD-01).

### Route sources (phase 1; INV-INF-13)

`OPENAI_COMPAT_SOURCES`, default `managed`, is a comma-separated set:

| Source | Models | Billing |
|---|---|---|
| `managed` | the managed models (chat-completions.md) | the managed transport: admission and settlement |
| `local` | the open models that the deployment serves itself (research D31, E33): base models downloaded from Hugging Face with an active vLLM deployment, as `vllm/<Hugging Face path>`, for every owner of the deployment; fine-tuned models with an active deployment, as `vllm/ftm_<id>`, for their owner only (INV-TRN-03); and models of the deployment's own vLLM or Ollama servers that the operator lists in `MODEL_LIMITS` (for example `ollama/<model>`) | none |

For `local`, each call is accounted as the Run path accounts a call to the deployment's own
inference, which records no usage attempt today (research E35, M17); the request contract, the
fixed errors, the limits and the rules of
chat-completions.md, responses-api.md and anthropic-messages.md (no tool run, nothing stored) hold; 402 never applies. A call goes only to the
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
condensation takes the window (context-condensation.md, section 1): for a coding Run, the window
of the deployment that serves the call comes first, as the vLLM worker resolves it, then the map. A
model that has no window anywhere gets `CODING_DEFAULT_CONTEXT_WINDOW` (32,768) for condensation,
and the env example documents it with the other settings of condensation (phase 3). An Ollama
server must hold the model's window itself, because Core sends it none (research E51).

### The self-host stack (`packages/platform`)

- Phase 2a: the env example documents the coding settings (data-model.md, Settings), with network
  off; the sandbox service gains the named volume `coding_workspaces` for the workspaces, in every
  compose file that the platform ships and in no other service (research D42), and needs nothing
  else beyond gVisor, which is already its default.
- Task T047: the env examples document `CODING_EGRESS_CREDENTIALS` (0, off); only the API reads it,
  from its own configuration, so no compose file changes and the proxy gets no new setting: Core
  hands it each session's credentials in its open request (network-credentials.md, section 4). An
  upgraded stack whose API lacks the proxy's control-socket mount has no proxy to hand them to, so its
  sessions have no network, and with it no credential.
- Task T083: the env examples document `CODING_EGRESS_CACHE_MB` (0, off). The proxy reads it, so
  every compose file that the platform ships and the generated one list the name in the proxy's
  environment, after the others; an operator's own compose file that runs the proxy adds the name
  to use the cache and changes nothing if it does not, since an unset name is 0 (egress-and-abuse.md,
  section 9). The cache is memory alone: no volume, network or mount is added.
- Phase 2b: every compose file that the platform ships (the root file, its packaged copy, the
  generated one and the development example) gains the service `coding-egress`, which runs the
  proxy from Core's API image on a network of its own (`coding_egress_network`), not the one network
  that every service shares (research E29), with the volume `coding_egress` for the sessions'
  sockets (the sandbox mounts it read-only), the volume `coding_egress_control` for the control
  socket on which Core opens each session's socket (the API mounts it and no other service does,
  tasks T059) and the volume `coding_egress_ca` for its CA, and only its own settings; the sandbox
  service gains the first mount and the name `CODING_EGRESS_RUN_DIR`, the API the second
  (INV-COD-14 checks every such file, and finds any other compose file that starts the sandbox). The
  proxy creates the CA in its own volume on its first start with network on and never overwrites it,
  so the launcher (`pdavid`) needs no change (research D45). The env examples document the switches,
  the lists and the bounds, with network off.
- Local models: the base and fine-tuned models that the deployment's training and inference
  services deploy are found in its registry (research E33); a model of the stack's own vLLM or
  Ollama server (the overlays, research E28) is listed in `MODEL_LIMITS`; the operator turns on
  `local` in `OPENAI_COMPAT_SOURCES`.
- A stack without the proxy, or whose sandbox or API lacks its mount, gives its sessions no network:
  they fail closed, each `terminal` result of a session that asked for network says
  `[network: not available]`, the sandbox service says at start-up that no egress proxy answers,
  and the API logs the same at each admission that asks for network.
- Phase 2c: every compose file that the platform ships, and the generated one, has the service
  `coding-git`, which runs the git proxy from Core's API image on a network of its own
  (`coding_git_network`), with the volume `coding_git` for the sessions' git sockets (the sandbox
  mounts it read-only, at `CODING_GIT_RUN_DIR`) and the volume `coding_git_control` for its control
  socket, which the API mounts and no other service does. No shipped file mounts the files of the
  operator's app: the operator adds that mount to the `api` service alone, read-only (research D61).
  The env examples document the switches, the app's settings and the bounds, with git off. As for
  the egress proxy, the launcher needs no change, and an upgraded stack's local compose copy needs
  the API's and the sandbox's new mounts by hand (research E45).
- Phase 3: no service, volume, mount or network. The env examples document the five settings of
  condensation with their defaults, which the API reads from `.env`; nothing needs to be set. The
  shipped Ollama overlay sets no context length, so an operator who runs coding Runs on its models
  sets Ollama's own `OLLAMA_CONTEXT_LENGTH` to at least the model's window (research E51).
- Tasks T118 to T122: no service, volume, mount or network. The env examples document
  `CODING_CALLS_TOGETHER` (4; the API reads it) with its default; nothing needs to be set. The sandbox image
  grows by Node.js and pytest, about 150 MB. The sandbox is replaced before the API: a sandbox from before
  these tasks cannot say what a Run changed, so a newer API's Run ends with its reply, unread, while an older
  API works with the newer sandbox as before. (These tasks also brought `CODING_CHECK_SECONDS` for the
  platform's run of the tests; task T233 removed that run, nothing reads the setting, and no Run ends as not
  verified.)
- Tasks T125 to T129: no service, volume, mount, network or name in a compose file changes. The env
  examples document `CODING_GUIDE_CHARS` (16,000; 0 switches the repository's file off), which the API
  reads from its own configuration; nothing needs to be set. The long outputs and the commands in the
  background live within the session's own bounds (workspace-session.md, section 6). Replace the sandbox
  with the API or before it, as a release of the platform does: an older sandbox does not know the
  background, so it runs such a command like any other and takes the stop of one for a new start of the
  shell.
- An upgraded stack keeps its local copy of the compose file: the launcher's reconciliation adds the
  new service, volumes, network and environment names in its overlay, but never an item of a list
  of an existing service, on purpose (research E45). The operator adds the sandbox's two volume lines
  by hand (`coding_workspaces:/app/coding_workspaces` of phase 2a and
  `coding_egress:/run/coding-egress:ro` of phase 2b) and the API's line
  `coding_egress_control:/run/coding-egress-control` (tasks T059), or starts from the packaged file;
  until then workspaces stay in the sandbox container and sessions have no network. A stack that
  ran phase 2b before T059 keeps running, but its sessions have no network until the API and the
  proxy mount `coding_egress_control`.

### A deployment with a compose file of its own (phase 2b)

Network stays off until the operator turns it on, so a deployment that does nothing keeps sessions
without network. To give them the allow-list:

1. **Images.** The API and sandbox images of the release that carries phase 2b (the proxy is Core's
   code in the API image; the sandbox image's coding root has the `/run/egress` mount point).
2. **The exact change** to the compose file (or its override), the same as the shipped files:

   ```yaml
   services:
     api:
       volumes:
         - coding_egress_control:/run/coding-egress-control   # added: where Core opens sockets
     sandbox:
       volumes:
         - coding_egress:/run/coding-egress:ro      # added
       environment:
         - CODING_EGRESS_RUN_DIR                    # added, where the sandbox lists its names
     coding-egress:                                # added
       image: <the API image of the release>
       restart: always
       user: "0:0"
       entrypoint: ["python", "-m", "src.api.entities_api.egress"]
       command: []
       working_dir: /app
       cap_drop: [ALL]
       cap_add: [NET_ADMIN, CHOWN, SETUID, SETGID]
       security_opt: ["no-new-privileges:true"]
       read_only: true
       tmpfs: [/tmp]
       volumes:
         - coding_egress:/run/coding-egress
         - coding_egress_control:/run/coding-egress-control
         - coding_egress_ca:/var/lib/coding-egress-ca
       environment: [CODING_EGRESS_ENABLED, CODING_EGRESS_RUN_DIR, CODING_EGRESS_CONTROL_DIR,
         CODING_EGRESS_CA_CERT_FILE, CODING_EGRESS_CA_KEY_FILE, CODING_EGRESS_REQUESTS_PER_MINUTE,
         CODING_EGRESS_MAX_CONNECTIONS, CODING_EGRESS_BYTES_IN, CODING_EGRESS_BYTES_OUT,
         CODING_EGRESS_REQUEST_SECONDS, CODING_EGRESS_PRIVATE_ORIGINS,
         CODING_EGRESS_PRIVATE_CA_FILE, CODING_EGRESS_CACHE_MB]
       dns: [1.1.1.1, 8.8.8.8]
       networks: [coding_egress_network]
   volumes:
     coding_egress:
     coding_egress_control:
     coding_egress_ca:
   networks:
     coding_egress_network:
       driver: bridge
   ```

   No other service joins `coding_egress_network`; beside the proxy, only the sandbox mounts
   `coding_egress`, only the API mounts `coding_egress_control`, and nothing mounts
   `coding_egress_ca`; the proxy gets no `env_file`. The API reads the switches and the lists
   (`CODING_EGRESS_ENABLED`, `CODING_EGRESS_OWNERS`, `CODING_EGRESS_DENIED_OWNERS`,
   `CODING_EGRESS_DEFAULT_HOSTS`, `CODING_EGRESS_DENIED_HOSTS`, `CODING_EGRESS_MAX_OWNER_HOSTS`),
   the operator's private origins (`CODING_EGRESS_PRIVATE_ORIGINS`, which the proxy reads too) and
   `CODING_EGRESS_CONTROL_DIR` from its own configuration. A deployment with private origins (tasks
   T058) mounts the file of its CA for them into the proxy alone, read-only, names it in
   `CODING_EGRESS_PRIVATE_CA_FILE`, and gives the proxy any internal name that public resolvers do
   not know with `extra_hosts`, all in its own override; the shipped files hold none of these.
3. `docker compose up -d --no-deps api sandbox coding-egress`, then, to turn network on,
   `CODING_EGRESS_ENABLED=true` for the API and the proxy and `CODING_EGRESS_OWNERS` with the first
   owners (the rollout of section 4 of egress-and-abuse.md), and `up -d --no-deps api coding-egress`.
4. **Read-only checks**, which print names, never values:

   ```
   # The proxy's service and the sandbox's mounts, as the merged configuration has them.
   docker compose config --format json | python3 -c 'import json, sys
   s = json.load(sys.stdin)["services"]; e = s["coding-egress"]
   print(e.get("user"), e.get("cap_drop"), sorted(e.get("cap_add") or []), e.get("read_only"), sorted(e["networks"]))
   print(sorted(e.get("environment") or {}), "env_file" in e)
   print(sorted(v["target"] for v in s["sandbox"].get("volumes") or []))
   print(sorted(v["target"] for v in s["api"].get("volumes") or []))'
   # Its log: "ready" with network on, "off" without; never a value.
   docker logs --tail 5 <the proxy's container>
   # Its network has no other member.
   docker network inspect <project>_coding_egress_network --format '{{range .Containers}}{{println .Name}}{{end}}'
   # The sandbox sees the sessions' sockets and its own control socket; the API sees Core's.
   docker exec <the sandbox's container> ls /run/coding-egress
   docker exec <the API's container> ls /run/coding-egress-control
   ```

5. **Credentials.** None to rotate: the proxy gets no credential of the platform, the sandbox gains
   none, and the CA's key never leaves the proxy's volume. If that key may have been exposed, remove
   the volume `coding_egress_ca` and restart the proxy, which creates a new CA; sessions opened
   afterwards trust only the new one.
6. **Rollback.** `CODING_EGRESS_ENABLED=false` for the API and the proxy (no session gets network,
   and an Assistant that declares it can be updated only with `network` removed), or the compose file
   from its copy and `docker compose up -d --no-deps sandbox` (sessions fail closed), then
   `docker compose rm -sf coding-egress`. The three volumes may stay; removing `coding_egress_ca`
   removes the CA.

### Pushes for a deployment with a compose file of its own (phase 2c)

Git stays off until the operator turns it on, so a deployment that does nothing keeps sessions that
cannot push. The steps, as the constitution's development workflow asks of a control that lives in
deployment configuration:

1. **Images and the app.** The API and sandbox images of the release that carries phase 2c (the git
   proxy is Core's code in the API image; the sandbox image's coding root has the `/run/git` mount
   point). Git also needs the ORM release that carries the tables of phase 2c in the API's image
   (data-model.md, "Tables of phase 2c"), which it pins since 2026-12-22 (1.26.0, T073); with an older
   image the API logs that git stays off. Run the database migrations of the release
   (`b823c6d0a89a` adds the two tables) before it starts, also where git stays off: the deletion of a
   thread or an account removes its rows from the two tables whatever the switch says. Register a GitHub App for
   the deployment: repository permissions Contents (read and write) and nothing else (Metadata read
   comes with it), or, for owners to open pull requests from their sessions' branches, also Pull
   requests (read and write) (git-push.md, section 10; an installation approves a permission added
   later before tokens have it), no webhook, no device flow, the callback address of the client's link page, and
   installation on the accounts that should use it. Generate its private key and a client secret,
   and store both as files in a directory that only the API mounts (`private-key.pem` and
   `client-secret`).
2. **The exact change** to the compose file (or its override), the same as the shipped files:

   ```yaml
   services:
     api:
       volumes:
         - coding_git_control:/run/coding-git-control                       # added
         - ./secrets/coding-git:/run/secrets/coding-git:ro                   # added, the app's files
     sandbox:
       volumes:
         - coding_git:/run/coding-git:ro                                      # added
       environment:
         - CODING_GIT_RUN_DIR                                                 # added
     coding-git:                                                             # added
       image: <the API image of the release>
       restart: always
       user: "0:0"
       entrypoint: ["python", "-m", "src.api.entities_api.gitproxy"]
       command: []
       working_dir: /app
       cap_drop: [ALL]
       cap_add: [NET_ADMIN, CHOWN, SETUID, SETGID]
       security_opt: ["no-new-privileges:true"]
       read_only: true
       tmpfs: [/tmp]
       volumes:
         - coding_git:/run/coding-git
         - coding_git_control:/run/coding-git-control
       environment: [CODING_GIT_ENABLED, CODING_GIT_RUN_DIR, CODING_GIT_CONTROL_DIR,
         CODING_GIT_REQUESTS_PER_MINUTE, CODING_GIT_MAX_CONNECTIONS, CODING_GIT_BYTES_IN,
         CODING_GIT_PUSH_BYTES, CODING_GIT_PUSHES_PER_SESSION, CODING_GIT_REQUEST_SECONDS,
         CODING_GIT_GITHUB_URL, CODING_GIT_GITHUB_NETWORKS, CODING_GIT_GITHUB_CA_FILE]  # T072
       dns: [1.1.1.1, 8.8.8.8]
       networks: [coding_git_network]
   volumes:
     coding_git:
     coding_git_control:
   networks:
     coding_git_network:
       driver: bridge
   ```

   No other service joins `coding_git_network` or mounts the two volumes, and the proxy gets no
   `env_file` and no file of the app. The API reads the switches, the app's settings and the prefix
   (`CODING_GIT_ENABLED`, `CODING_GIT_OWNERS`, `CODING_GIT_DENIED_OWNERS`,
   `CODING_GIT_BRANCH_PREFIX`, `CODING_GIT_GITHUB_*`, with the two files as
   `CODING_GIT_GITHUB_PRIVATE_KEY_FILE=/run/secrets/coding-git/private-key.pem` and
   `CODING_GIT_GITHUB_CLIENT_SECRET_FILE=/run/secrets/coding-git/client-secret`, and
   `CODING_GIT_AUTHOR_*`) from its own configuration.
3. `docker compose up -d --no-deps api sandbox coding-git`; then, to turn git on,
   `CODING_GIT_ENABLED=true` for the API and the proxy, `CODING_GIT_OWNERS` with the first owners,
   and `up -d --no-deps api coding-git`.
4. **Read-only checks**, which print names, never values: the merged configuration's `coding-git`
   service (user, capabilities, read-only root, networks, environment names, no `env_file`), the
   targets of the API's and the sandbox's volumes, the proxy's last log lines (`ready` or `off`),
   the members of `coding_git_network` (the proxy alone) and the control socket seen from the API's
   container.
5. **Credentials to rotate**: the app's private key (generate a new one in the app's settings, put
   it in place, restart the API, then delete the old key) and its client secret, the same way. A
   token that the proxy held is valid for at most an hour and is revoked when its session closes;
   restarting the proxy drops every token it holds. The key that encrypts the owners' network
   credentials is the platform's credential key, which has a retired place of its own, so that it can
   be replaced without losing one (007, INV-INF-31; the steps are in `apps/core/SECURITY.md`).
6. **Rollback.** `CODING_GIT_ENABLED=false` for the API and the proxy (Core closes every git socket
   and revokes every token; an Assistant that declares git can be updated only with `git` removed),
   or the compose file from its copy and `docker compose up -d --no-deps api sandbox`, then
   `docker compose rm -sf coding-git`. Links and bindings stay in the database, unused.

**Another GitHub host** (task T072, git-push.md section 11). A deployment whose repositories are on
a GitHub Enterprise Server or a GHE.com subdomain registers the app there (its settings page on that
host; the same permissions and callback) and names the host as `CODING_GIT_GITHUB_URL` for the API
and the proxy (`https://<name>.ghe.com` or `https://<server>`). For a server on the operator's own
network, also:

- `CODING_GIT_GITHUB_NETWORKS` for both, the JSON list of the networks where the server's addresses
  lie (inside the private and shared ranges, at most 16);
- `CODING_GIT_GITHUB_CA_FILE` for both, the path inside their containers of a PEM file of the
  operator's CA, which the override file mounts read-only into the `api` and `coding-git` services
  (for example `./secrets/git-ca.pem:/run/secrets/git-ca.pem:ro`), when the server's certificate is
  not from a public CA;
- an `extra_hosts` entry for the server's name in the `coding-git` service (and the `api` service)
  when only a private DNS knows it, since the proxy's resolvers are public.

Then `docker compose up -d --no-deps api coding-git`. Before `ready`, the proxy's log gives the number
of the server's networks that it reaches; a setting that is not valid, or a CA file that it cannot
read, stops it with a line that names the setting, never its value, and turns git off in the API.
Owners link their accounts on the new host and create their workspaces again: the links and
bindings of the earlier host stay in the database and count for nothing.

Measured: the CI job `image` runs the shipped compose file's egress proxy service with the real
internet (egress-and-abuse.md, section 8), and its git proxy service against GitHub (git-push.md,
section 9). Not run: a deployment's own compose file, Docker Engine before 28.0, rootless Docker and
Docker Desktop.

## 5. The CLI (built on 2026-12-19, task T044)

A reference command-line client in the SDK package, a thin layer over sections 2 and 3:

```text
projectdavid-code "make the failing test in tests/test_parser.py pass" [--plan | --approve] [--network] [--explore] [--model <name>] [--continue]
```

1. Packs the current repository (`upload_directory`), creates or continues a thread for it, and
   imports the workspace.
2. Creates or reuses a coding Assistant (build, or plan with `--plan`, or approve with `--approve`),
   sends the request and starts the Run.
3. Shows the coding events as they arrive: each command and its output, each edit as a diff, and the
   model's text.
4. At the end, exports the diff, shows its summary, and applies it to the local checkout with
   `git apply` only after the user confirms. It never commits or pushes.

The same command works against the hosted platform and a self-hosted Core (the base URL and key are
the SDK's settings). `--continue` sends the next message on the same thread, so the workspace and
the conversation carry over (research D14). Since T080 the CLI streams its Runs with
`keep_running`: a lost connection is followed again after the last frame shown, so each frame is
shown once, and a note says what the stream says of itself (frames lost, a frame too long to keep,
a lost worker). Ctrl-C cancels the Run (`runs.cancel_run`), says so, applies nothing, and
`--continue` picks the work up from the workspace; when the platform cannot be told, the CLI says
that the Run may go on. One Ctrl-C is enough, also while the CLI waits for the answer to a question
(tasks T103). A stream that cannot be followed again ends the CLI with the Run's id, said
to go on without it.

With phase 2c the CLI may offer `--push` for a repository whose remote is on GitHub (the
deployment's GitHub host, task T072): it creates the workspace from that repository instead of
uploading it, declares `git` `push`, and at the end prints
the session's branch for the user to fetch and review instead of applying a diff. The CLI itself
still never commits or pushes. With `--pull-request` as well (task T074), once the Run completes it
asks Core for a pull request from the session's branch into the repository's default branch, which
Core opens with the operator's app (git-push.md, section 10), and prints its address.

As built (research D77):

- Settings: the SDK's `ENTITIES_API_KEY` and `ENTITIES_BASE_URL`; the model from `--model`, else
  `PROJECTDAVID_CODE_MODEL`, else the one last used with that deployment. The variables are those of
  the environment that the command was started with: it opens no `.env` file (INV-SDK-01 of
  [012](../../012-client-sdk/contracts/invariants.md), research D118). So it is started as
  `projectdavid-code`, the program that pip installs, and not as a module of the SDK. What the CLI remembers
  (the model, its Assistants, the thread of each directory, the diffs) is in a file of the user's
  own under `$XDG_STATE_HOME/projectdavid-code` (`PROJECTDAVID_CODE_HOME`), kept apart per base URL
  and key; no key is stored. Each thing is written as soon as it is known, on top of what the file
  holds by then, so runs that overlap keep what the others remembered, and one whose terminal
  closes loses nothing (tasks T103).
- One Assistant for each kind of declaration (build, approve or plan, with or without `network`, `git`, explorers and
  named hosts), created on first use and reused; a Run takes its model from its request. Since 2027-01-01 it is called
  `Weaver-SDK (<kind>)`, as in `Weaver-SDK (build+network)`, and its metadata says who made it
  (`"created_by": "projectdavid-code"`), so that an application can leave these out of its own lists whatever their names
  are. A machine that remembers none, because it is new or its file is gone, looks for it among the owner's Assistants
  before it makes one; of several alike it takes the newest. An Assistant that an earlier version made is recognised by the
  CLI's own instructions and its only tool, and gets the mark, and the new name where it still has the old one. The
  owner's other Assistants are neither used nor changed (INV-SDK-07 of [012](../../012-client-sdk/contracts/invariants.md)).
- The transcript goes to standard output: the model's text, `$ <command>` with its output,
  `[<operation>] <path>` for a file_editor call, each edit's diff, and what is worth saying of a
  call's end (`[exit 1]`, `[refused]`, `[output cut]`, `[network refused: <host>]`,
  `[push pushed: <branch> <old>..<new>]`, and since T126 and T128 `[background 1 ended: npm test, exit
  1]`, `[new session: nothing of the last one runs any more]`, `[the model was given AGENTS.md]` and, since
  T218, `[the model was given 2 skills: deploy, review]`, at most ten of them by name); a call that reads a
  skill is `[skill] <name>`; a task list that the model writes is printed when it changes, as `[tasks] 1 of 3
  done` and a line for each task behind `[x]`, `[~]` or `[ ]`, and when the Run has ended standard error says
  `Tasks: all 3 done.` or which of them are not;
  notices and the question go to standard error. What the model says that a call is for stands above it
  as `# <note>`. A change to a file, or a call outside the session, that Core or the sandbox refused
  says why above its `[refused]`, in their own words: a file that exists already, or a change too
  long for its owner to be asked about (tasks T157). A command says so in its output; a file's view
  stays the model's to read, and a call that the user declined, or let wait too long, needs no
  reason. A call that is about the background says so: `[in the background] $ npm start`,
  `[background 1: npm start] $`, which waits and reads, `[background 1: npm start] > q`, which types,
  and `[background 1: npm start] [stop]`. A new start of the shell is `[terminal reset]`, with the
  command that comes with it behind: `[terminal reset] $ make` (tasks T129; before, that command was
  not shown, also when the user was asked to allow it, research E80). A call outside the session, of an
  Assistant that has such tools, is `[web search] <words>`, `[web page] <address>`, `[web page, part 2]
  <address>`, `[web page, looking for: <words>] <address>` or `[MCP server <server>] <tool> <arguments>`
  (tasks T144); the Assistants that the CLI makes itself have none. What a
  terminal would act on instead of showing is written out in all of it, as in `\x1b` (every control
  character but a tab and a line feed, and the characters that reorder text): a command, a file's
  name or a reply cannot hide or change what the user is asked to allow or to apply (tasks T103). In the
  line of a call and in what stands above a question, everything that would be drawn as nothing or as a
  blank is written out too (`\u200b`, `\u3164`, `\xa0`, `\r`), more than three blank lines or eighty
  blanks in a row are named (`[60 blank lines]`), and the further lines of a command are indented by two, so
  that none of them passes for a line of the transcript (tasks T157).
- `-y` (`--yes`) applies without asking. With no terminal to ask and no `--yes`, nothing is
  applied, and the diff stays where the CLI said.
- `--approve` (task T045) declares approve mode: before each command and each change in the
  sandbox, the CLI shows the whole command, or the whole change as `-` and `+` lines (tasks T157; until
  then at most 40 lines of each text), asks `Run it?` or `Make this change?` (or `Type it?`, `Wait for it?`, `Stop it?` or `Reset it?`,
  by what the call does, tasks T129; or `Search for it?`, `Open it?` or `Make this call?`, with all the
  arguments of a call to an MCP server above it, tasks T144) with the seconds left to answer and, for a call
  that may not fit on the screen, its size (`Make this change? (712 lines, 30,102 characters; 600 s to
  answer)`), and sends the answer. Where the transcript goes to a file or a program (`> run.log`), the call
  is written to standard error as well, beside its question; a call that no longer waits when the answer comes (its time ran out) is said not to have
  run. It needs a terminal, `--yes` answers none of these questions, and it does not go with
  `--plan`. `--push` goes with it: `git push` waits like any command.
- While the Run works (task T079), with a terminal: each line that the user types and ends with
  Enter goes to the Run as a message (`runs.steer`), which the agent reads after its current
  step, and the CLI says when it did (`[the agent read your message]`). A line that Core did not
  take (eight wait already, say) is kept. In approve mode an answer other than `y`, `yes`, `n` or
  `no` goes to the Run as a message and then declines the call, in that order, so that the Run,
  which goes on once the call is declined, reads it after that step. Lines that the Run did not read
  before it ended (they came after its last step, or were kept) are shown at the end, and the CLI
  asks whether to send them now as the next request on the same thread: a new Run, after which
  the diff is offered as usual. Without a terminal nothing is read while the Run works.
- `--allow-host HOST` and `--credential HOST` (task T047), each repeatable and each turning `--network`
  on: the first adds an exact host to the session's allow-list (`allowed_hosts`), the second names a
  host whose requests carry the owner's stored credential (`credentials`; the host must be on the
  list, so a private registry takes both). A value that is not an exact host name is refused before
  any request, in words that do not repeat it. The credential itself is stored with the SDK
  (`client.network_credentials`), never typed here, so no secret is on a command line or in a
  shell's history; the Assistant that the CLI reuses is the one whose declaration matches, and one
  that does not is made again.
- `--explore` (task T081) declares explorers, where the deployment allows them: the agent may send
  read-only explorers to search the workspace in parallel (coding-tools.md, section 10), and the
  CLI shows a line for each of their steps (`[explore: 2 explorer(s) read the workspace]`, `[explorer
  1] $ rg -n 'def add'`, `[explorer 1] [view] <path>`, `[explorer 1 completed: 1,234 characters]`,
  `[explorer 2 timed out]`, `[explore done]`). It goes with every mode.
- A thread's diff holds every change since the workspace's import, so after `--continue` the part
  applied before is taken back first and put back if the new diff does not apply; a checkout whose
  files changed since refuses the new diff and stays as it is.
- An apply is safe to repeat (task T082, research D87): the CLI writes the diff that it is about to
  apply beside its record of the diff applied before, sets that record aside once the earlier diff
  is taken back, and makes the new diff the record in one step once it is applied. A CLI stopped in
  between (a crash, a kill) settles that apply before its next one, from what the checkout holds:
  the diff that the checkout holds counts as applied, and when it holds neither, none does; it says
  what it settled (`An earlier apply stopped half way: ...`).
- `--push` takes the current branch's upstream remote (else `origin`), on GitHub, and the upstream
  branch as the base; it needs build or approve mode and a new thread. A remote on a host other than
  github.com is taken only when the owner's link is on that host (a GHE.com subdomain or a GitHub
  Enterprise Server that the deployment serves; git-push.md, section 11), and refused before the
  thread is made otherwise.
- `--pull-request` goes with `--push` only, and not with `--acp`. After a Run that completed, it
  asks for the pull request, titled with the request's first line (cut to 256 characters) and with
  the request as its text (cut to 65,536), and prints `Opened pull request #<n> from <branch> into
  <base>: <address>`, or `Already open: ...` for one that was (as after `--continue`), or Core's
  text when none could be opened. After a Run that did not complete it asks for none.
- A session leaves no file in the owner's Files: the packed checkout and each turn's exported diff
  are deleted once Core has used them (research E54). The thread stays, and so does its workspace
  until the workspace expires, for `--continue`.
- Exit codes: 0 when the Run completed, 1 when it did not, a diff did not apply or `--pull-request`
  got no pull request, 2 for a usage error, 130 when interrupted.

## 6. Editors (the ACP mode built on 2026-12-19, task T046)

The step after the CLI (decided on 2026-12-17, research D35 and M16): an Agent Client Protocol mode
of the same CLI, `projectdavid-code --acp`, which an editor starts as its agent and talks to over
stdio (ACP v1, through the protocol's Python SDK, research O15; as built, `agent-client-protocol`
1.x, the optional dependency `projectdavid[acp]`, research O33 and D78).

| ACP | The coding agent (as built) |
|---|---|
| `initialize`, `session/new` | the CLI's start: pack the session's directory (the repository it is in) into the workspace of a new thread; the session's id is the thread's. No `session/load`: each session starts a new thread, and `--continue` does not go with `--acp` |
| `session/set_mode` | `build` (the first mode, or `plan` with `--plan`, or `approve` with `--approve`), `approve` or `plan`, the coding mode of the session's next Runs; `--network` declares the allow-listed network for all of them |
| `session/prompt` | the prompt as a message on the thread (a link to a file of the session's directory becomes its path in the workspace) and a Run, streamed with `keep_running` since T080, so a lost connection is followed again and each frame shown once; `session/cancel` cancels the Run (`runs.cancel_run`) and closes the stream, and the prompt ends as `cancelled` |
| `session/update` with tool calls | each `coding_call` as a tool call (kind `execute` for `terminal`; for `file_editor`, `read` for a view and `edit` for a change, with the file's location here), whose title is what the call does (the command, and since T126 `<command> in the background`, `Read <command> in the background`, `Type <text> into <command> in the background`, `Stop <command> in the background` and `Reset the terminal, then run <command>`; since T144 `Search the web for <words>`, `Open <address>`, `Read part 2 of <address>`, `Look for <words> on <address>` and `Call <tool> of the MCP server <server>`, of kind `search`, `fetch`, `read` or `other`, the last with its arguments as content) and never the model's note, which stands among the call's raw input; a command's `coding_output` as text content, a `coding_edit` as a diff in text content, and its `coding_result` as `completed` or `failed` (a refusal, a failure or an exit code other than 0), a refused change or call outside the session with the reason as its content, under what it would have asked (T157) |
| `session/request_permission` for a call (T045) | in approve mode, each call that waits: its tool call goes `pending` with all that it would do (the command, or the change as a diff of the text it replaces, and beside such a diff the names of the characters in it that nobody would see, T157), and the editor is asked with the options `Run` or `Make the change` (allow once) and `Don't run` or `Don't change` (reject once), or, since T144, `Search`, `Open the page` or `Make the call` and their opposites; the answer goes to Core, and a call that the user rejected ends `failed` with `[declined]` under the change that was not made. A call answered too late ends `[expired]`, and the agent says so |
| `session/request_permission`, then `git apply` | in build and approve mode, the workspace's changes as one `edit` tool call with each file's text before and after; applied only after the user allows it, all of them or none, and nothing is committed or pushed. An editor that can read files is asked for the buffers of the files that would change, and nothing is applied while one has changes that are not saved |

- Explorers (task T081): with `--acp --explore` the session's Runs declare explorers, and each
  explore call is one tool call of kind `search` (`Explore with 2 explorer(s)`), whose output lists
  the explorers' steps as the CLI shows them; it ends `completed` when an explorer reported and
  `failed` otherwise.
- Tasks (T218): each `coding_tasks` frame is a `session/update` of the agent's plan with one entry for each
  task, its status `pending`, `in_progress` or `completed` and its priority `medium`; a call that reads a skill
  is a tool call of kind `read` with the title ``Use the skill `name` ``.
- No steering in the ACP mode (task T079 is the CLI's): a `session/prompt` while one runs in the
  session is refused, as since T046, so an editor sends its next prompt once the turn has ended.
- An apply is safe to repeat as the CLI's is (task T082): one that the agent's process did not
  finish is settled before the session's next apply, from what the checkout holds, and the agent
  says what it settled.

- Reach (research O16, O17): Zed and JetBrains IDEs natively, Neovim and Emacs through plugins, and
  VS Code, Cursor and Windsurf through the ACP client extensions on the Marketplace and Open VSX.
- The work still runs in the platform's session sandbox; the editor's own terminal, its MCP servers
  and its file writes (`terminal/*`, `fs/write_text_file`) are not used, and its file reads only to
  see unsaved buffers (D78). The editor starts the command with the CLI's settings in its
  environment (`ENTITIES_API_KEY`, `ENTITIES_BASE_URL`) and its arguments (`--acp`, `--model`); a
  missing key or model ends it at once, with the CLI's message on standard error, and none is taken
  from a file of the project that the editor has open (section 5).
- An agent that runs inside the editor and needs only models uses the OpenAI-compatible route
  (section 1).
- Later, if needed: a VS Code extension over the CLI's event stream, for VS Code, Cursor and
  Windsurf (published to the Marketplace and to Open VSX).
- Not designed here: tools that run on the user's own machine, where the files stay local and the
  platform runs only the loop and the model, through the `action_required` flow that client tools
  use today. It trades the sandbox for the user's approval of every change and command, and needs its
  own design.
