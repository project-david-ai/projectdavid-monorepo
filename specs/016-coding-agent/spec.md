# Feature Specification: Coding agent (managed models for coding tools, and Core's own coding agent)

**Feature Branch**: `016-coding-agent`

**Created**: 2026-12-17

**Status**: Approved on 2026-12-17. Built and in `dev` (this status reverse engineered from `dev` at
`e0e16e4` on 2026-12-26): phases 1 to 3, the tooling of phase 4, every later item that was decided
(the route's Responses and Messages dialects, the operator's git host and pull requests, approve mode,
steering, Runs that keep running when their stream closes, explorers, network credentials, the
download cache, the capabilities route, web tools and MCP servers, the repository's guide and skills,
the task list) and what was built for long Runs. Not done: the maintainer's model data (T013), runs
against a test deployment and a self-hosted one (T016, T030), the operator's push through a test app
(T071), the evaluation runs (T043), and what the convergence of 2026-12-26 found (tasks.md, phase
38). The rules that the design needs were written as proposed invariants and two proposed gaps in
[contracts/proposed-invariants.md](contracts/proposed-invariants.md) and were catalogued, with their
tests and required mutants, by the change that built each phase (principle VIII): phase 1's in the
contexts `identity`, `accounting` and `training`, phase 2's and the later ones in the context `coding`
([contracts/invariants.md](contracts/invariants.md)). The constitution amendments that the design
needed are in [plan.md](plan.md): principle IX and VI in steps (2.0.0, 3.0.0, 4.0.0, then 5.0.0 for
the operator's private origins and 6.0.0 for the owner's network credentials), and principle X for how
a coding Run ends (up to 8.0.0). The maintainer's decisions M1 to M24 are in
[research.md](research.md), section 7: all are decided (most on 2026-12-21, M23 and M24 on
2026-12-23), but the model data of M8 is still to come in part. Phase 3 leaves ordinary Runs on the
legacy truncation, as FR-030 asks (M11), and GitLab and Bitbucket are not served (M20). Billed sandbox time (user story 14, FR-115 to FR-118) was added on
2026-12-29, at the maintainer's request. Since the same day access that an owner takes away is on record
until the proxy that holds it confirms that it is gone (FR-119, tasks.md, phase 41). Since 2026-12-31 a host that
hands on what it is asked learns which download a session asks for and nothing beside it (FR-120, tasks.md,
phase 42). Since 2027-01-01 an owner can choose a workspace's repository and branch from lists (FR-121, tasks.md,
phase 43). What a second reading found in both is in phase 44. Since 2027-01-02 the sandbox says, in numbers alone, how
much is asked of it (FR-122, tasks.md, phase 46).

**Input**: The request to turn a coding-agent design, agreed in discussion, into a Spec Kit design.
The design builds a coding agent on Core's own agent loop, harness ([014](../014-agent-harness/spec.md))
and authorisation instead of adopting another project's loop. It borrows from open-source coding
agents what their licences allow and what has been measured: file editing by exact replacement, a
persistent shell with timeouts and truncated output, history condensing and an evaluation on
SWE-bench. It orders the work in four phases: (1) an OpenAI-compatible chat completions route on
Core for the managed models, billed through the managed billing that exists, which also lets
external coding agents use those models; (2) coding tools that execute in the gVisor sandbox under
the authorisation that exists, first with no network (2a), then with an allow-listed network for
downloads (2b); (3) history condensing for long Runs; (4) a small SWE-bench comparison with an
established open-source agent on the same model. Revised on 2026-12-17: sessions get an
allow-listed network like Claude Code's cloud environments, through the platform's egress proxy,
instead of no network until a package mirror; how that design prevents abuse (crypto mining,
attacks on other hosts, data exfiltration) is in [contracts/egress-and-abuse.md](contracts/egress-and-abuse.md).
Also added on 2026-12-17: client apps (a terminal CLI, a UI, an IDE) and self-hosted deployments,
which reach the same coding agent through the SDK and whose route can also serve the open models
they run themselves ([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md)).
Revised on 2026-12-19: a coding session may push its work to the repository that its workspace was
created from, as Claude Code's cloud sessions do, through a git proxy of the platform that holds
the credential outside the session, to one branch that the platform names, created or
fast-forwarded only ([contracts/git-push.md](contracts/git-push.md)); this supersedes the rule that
results are only exported (research D18, D49).

What existed before this work, verified on `dev` at `cb63f42` on 2026-12-17 (history, not today's
state; each fact with its source and a command that reproduces it in [research.md](research.md),
section 2):

- Core's only inference route is `POST /v1/completions`. It takes the key in `X-API-Key`, names a
  thread, Run, Assistant and message in its body and streams Core's own frames. Its stateless mode
  (text only, at most 32 messages of at most 16,000 characters, at most 4,096 completion tokens, no
  streaming) refuses managed models on purpose. No client that speaks the OpenAI Chat Completions
  protocol can call Core, so no external coding agent can use the managed models.
- An Agent Mode Run ([014](../014-agent-harness/spec.md)) already has one worker at a time, a fenced
  lease (the attempt), checkpoints and no replay. The gVisor sandbox
  ([013](../013-execution-sandbox/spec.md)) runs one Python script per execution, with no network.
- There is no file-editing tool and no shell behind the sandbox's isolation seam. The `computer`
  tool's shell is not behind the seam ([013 tasks](../013-execution-sandbox/tasks.md), T019) and is
  not acceptable for coding.
- The context of each model call is cut by a legacy truncation that removes the oldest messages
  first, the task included, counts message text only and can cut through a tool exchange.
- The managed Qwen worker asks for 2,048 completion tokens when the Assistant leaves its maximum on
  Auto, although Qwen3 Coder Next allows 16,384.
- Core has one outbound network policy (principle VI) that resolves each name itself, refuses a name
  when any answer is not public and pins the checked address; the MCP transport, the favicon
  resolver and the web reader use it. A coding session's requests can pass the same policy at a
  proxy.

This context specifies the coding agent in four phases, the second in three pull requests (2a, 2b
and 2c), and later phases. The design proposed the rules `INV-COD-01` to `INV-COD-24` for the new
context `coding` (this spec; later tasks added `INV-COD-25` to `INV-COD-62`), `INV-INF-08` to
`INV-INF-14` for `accounting`
([007](../007-inference-accounting/spec.md)), `INV-IAM-10` for `identity`
([002](../002-identity-access/spec.md)), `INV-TRN-03` for `training`
([010](../010-training/spec.md)) and the process invariant `PI-16`, with two proposed gaps: `PG-01`
for the legacy truncation and `PG-02` for fine-tuned models, which Core's inference path resolves
without checking their owner. The catalogued rules keep the proposed ids: phase 1's, phase 2a's
`INV-COD-01` to `INV-COD-11`, `INV-COD-18` and `PI-16`, and phase 2b's `INV-COD-14` to
`INV-COD-17`, phase 2c's `INV-COD-19` to `INV-COD-24` and phase 3's `INV-COD-12` and
`INV-COD-13` (research D40); phase 3 catalogued `PG-01` as the open gap `GAP-53` of `runs`, under
the process invariant `PI-19`, and `PG-02` was catalogued by phase 1 as `GAP-45` of `training`,
closed.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - An external coding agent uses the managed models through an OpenAI-compatible route (Priority: P1, phase 1)

An owner who runs a coding agent on their own machine (OpenHands, OpenCode, Aider or any client
that speaks OpenAI Chat Completions, since T048 Codex or any client that speaks OpenAI's
Responses API, and since T076 Claude Code or any client that speaks Anthropic's Messages API)
points it at Core with a Project David key and a managed model.
The agent works as it does against any OpenAI-compatible service: streamed and not streamed
replies, native tool calls, usage figures. Its files never leave the owner's machine except as
prompts.

**Why this priority**: it is the smallest useful step, it is independent of the other phases, it
lets owners spend their managed credit with the tools they already use, and it is the route through
which phase 4 runs the open-source baseline on the same model.

**Independent Test** (phase 1, built): `tests/invariants/test_openai_compat.py` drives the real
application over a scripted managed provider, streamed and not streamed, through tool-calling
exchanges, with the request shape that OpenHands sends (text as a list of parts, `tool_choice`,
`stream_options`, and the `prompt_cache_key` that it sends with every request, research O23). The
run with the official OpenAI Python client and OpenHands against a deployment with the managed
models is tasks T016.

**Acceptance Scenarios**:

1. **Given** the route is switched on and a valid key, **When** a client sends
   `POST /v1/chat/completions` with `Authorization: Bearer <key>`, a managed model from
   `GET /v1/models` and `stream: true`, **Then** it receives `chat.completion.chunk` frames, the
   final frame names the finish reason, a usage frame follows when the client asked for it, and
   `data: [DONE]` ends the stream (contracts/chat-completions.md).
2. **Given** a request that declares tools, **When** the model calls one, **Then** the reply carries
   the call as `tool_calls` with finish reason `tool_calls`, Core runs nothing, and the client's next
   request carries the result as a `tool` message (INV-INF-10).
3. **Given** a client that sends message text as a list of text parts, as OpenHands does when native
   function calling is on, **When** the model has no vision, **Then** the parts are joined in order
   and the request is served; a part that is not text is refused before anything is spent
   (INV-INF-11).
4. **Given** `GET /v1/models`, **When** the managed path is on, **Then** the list holds only the
   managed models the owner may use (the public ones, and any commissioned for the owner), each
   with its context window and completion cap; when the managed path is off the list is empty and
   completions answer 503.
5. **Given** a client that speaks only OpenAI's Responses API, as Codex does (research O36),
   **When** it sends `POST /v1/responses` with its instructions, its message items, its function
   and namespace tools and the hosted web search that it declares with every request, **Then** the
   request is the same accounted completion as on Chat Completions, the model receives the items
   in their order with each namespace's functions under flat names, the reply's function calls come
   back whole under their own names and namespaces, the web search is named in
   `X-ProjectDavid-Ignored-Params` and never offered to the model, `response.completed` comes only
   after settlement, and a request that names stored state (`previous_response_id`,
   `conversation`) is refused by name before anything is spent (contracts/responses-api.md;
   INV-INF-15, tasks T048).
6. **Given** a client that speaks only Anthropic's Messages API, as Claude Code does (research
   O37), and an operator who turned the dialect on, **When** it sends
   `POST /anthropic/v1/messages` with its system text, its messages (system messages among them),
   its tools (some deferred), thinking and an effort, **Then** the request is the same accounted
   completion as on Chat Completions, the model receives the messages in their order and only the
   tools that are not deferred, the reply's calls come back whole as `tool_use` blocks, the effort
   that the model cannot take and the earlier thinking are named in
   `X-ProjectDavid-Ignored-Params`, `message_stop` comes only after settlement, a tool reference
   is refused by name before anything is spent, and an input longer than the model's window is
   refused in words on which Claude Code compacts its conversation
   (contracts/anthropic-messages.md; INV-INF-16, tasks T076).

---

### User Story 2 - Every call through the route is billed once, through the managed billing that exists (Priority: P1, phase 1)

Each completion through the route is one accounted inference attempt of the key's owner, admitted
before the provider is called and settled before success is announced, exactly as on the Run path.

**Why this priority**: the route sells managed inference; a second billing path, an attempt that
nobody owns or a success marker before settlement would lose money or charge the wrong account.

**Independent Test** (phase 1, built): the transport's existing test doubles (scripted provider,
scripted billing service) count claims, admissions, settlements and rejections for each outcome:
success, refusal before admission, insufficient credit, provider refusal, provider failure, missing
final usage, client disconnect.

**Acceptance Scenarios**:

1. **Given** a valid request, **When** it completes, **Then** there is exactly one usage attempt of
   the key's owner with final usage, one admission and one settlement, and `[DONE]` (or the
   non-streamed body) is sent only after the settlement (INV-INF-09).
2. **Given** an owner without enough managed credit, **When** a completion is requested, **Then** the
   answer is 402 with the OpenAI error type `insufficient_quota`, and the provider is not called
   (INV-INF-09, contracts/chat-completions.md).
3. **Given** a request refused for its shape, size, model or key, **When** it is answered, **Then**
   no attempt was claimed and nothing was admitted (INV-INF-12).
4. **Given** a provider stream that ends without final usage, **When** the stream ends, **Then** the
   client gets an error frame and no `[DONE]`, and the hold stays for reconciliation as on the Run
   path (INV-INF-09).

---

### User Story 3 - The route is not a second way around keys, tenancy, tools or logs (Priority: P1, phase 1)

The route adds an access path, not a trust path: the same key check, the same erasure fence, the
managed catalogue only, no stored content, no executed tool, and errors that say nothing.

**Why this priority**: a route that accepted a new header everywhere, stored prompts, ran tools or
forwarded provider error text would weaken principles I, II and V for every tenant.

**Independent Test** (phase 1, built): tests for both headers on the two routes and on an
unrelated route, an erased owner, an expired key, a private model, a provider credential in the
body, and a log capture that searches for canary text from the request and the reply.

**Acceptance Scenarios**:

1. **Given** `Authorization: Bearer <key>` on any route other than the two new ones, **When** it is
   called, **Then** the bearer is ignored exactly as today; on the two routes, a key sent in both
   headers must be the same key, or the call is refused (INV-IAM-10).
2. **Given** an expired key, an unknown key or an owner under erasure, **When** the route is called,
   **Then** the answer is 401 with one fixed text whatever the reason (INV-IAM-10).
3. **Given** a model that is private, unknown or not managed, **When** it is requested, **Then** the
   answer is 404 `model_not_found` without saying which (INV-INF-08).
4. **Given** any request, **When** it is served, **Then** no Thread, Message, Run or Action is
   created and the logs hold no text of the request or the reply (INV-INF-10).

---

### User Story 4 - A coding Run reads, edits and tests code in an isolated workspace (Priority: P1, phase 2)

An owner gives an Assistant in Agent Mode the coding tool, uploads an archive of a project to a
thread's workspace and asks for a change. Files and folders reach the Run this way: a folder is
imported into the workspace, the model reads the files it needs with its tools, and what it reads
joins its context as tool results ([contracts/context-condensation.md](contracts/context-condensation.md),
section 2). The model views files, edits them by exact replacement, runs the tests in a persistent
shell and iterates. The owner exports the result as a diff file.

**Why this priority**: this is the coding agent itself; without it the platform only resells model
calls.

**Independent Test** (phase 2a, built): `tests/invariants/test_coding_agent.py` runs Core's real
engine with a scripted model over the sandbox service and the real guest helper (run as an ordinary
process), and the real-runtime probes `apps/core/tests/sandbox_isolation/test_coding_sessions.py`
prove the isolation of a real gVisor session. The whole path against a running deployment (import,
view, one replacement, the tests in the shell, the exported diff) is tasks T030.

**Acceptance Scenarios**:

1. **Given** an Assistant in Agent Mode that declares `{"type": "coding", "mode": "build"}`, **When**
   a Run starts, **Then** the model is offered `terminal` and `file_editor`, and nothing else changes
   for Runs of other Assistants (INV-COD-01).
2. **Given** a `str_replace` whose text occurs exactly once, **When** it runs, **Then** the file
   changes atomically and the model sees the edited lines; when the text occurs zero or several
   times, nothing changes and the model is told how many times it occurs (INV-COD-07, INV-COD-08).
3. **Given** a command in the shell, **When** it finishes, outruns its timeout or prints more than
   the output cap, **Then** the model gets its exit code (or that it is still running) and at most
   the head and tail of its output with a marker (INV-COD-06).
4. **Given** a finished Run, **When** the owner exports the workspace as a diff, **Then** the diff is
   computed inside a sandbox against the imported baseline and stored as a file of the owner
   (INV-COD-03, INV-COD-04).
5. **Given** an Assistant that declares `{"type": "coding", "mode": "approve"}` (tasks T045), **When**
   the model runs a command or changes a file, **Then** the owner's stream shows what the call would
   do and the call runs only after the owner approves it; a call that the owner declines, or that
   nobody decides in time, never reaches the sandbox, and the model is told so (INV-COD-27).
6. **Given** an Assistant that declares `{"type": "coding", "mode": "build", "explore": true}`
   (tasks T081), **When** the model calls `explore` with open questions about the code, **Then**
   each question becomes a read-only explorer, a Run of the same owner that searches and reads the
   Run's workspace in parallel with the others, and the model is told each explorer's short report;
   no explorer changes a file or reaches the network, and no task or report is kept beyond the
   answer (INV-COD-28).
7. **Given** a command whose output is longer than an answer holds (tasks T125), **When** it ends,
   **Then** the model is given the head, the tail and the name of a file of the session that holds all of
   it, and finds what stood between them there without running the command again (INV-COD-45).
8. **Given** a server or a long test run (tasks T126), **When** the model starts it in the background, or
   runs another command while it still works, **Then** both run, every answer says which commands run
   there and how one ended, and the model waits for one, types into it or stops it by its number; none
   outlives its session (INV-COD-46).
9. **Given** a repository with an `AGENTS.md`, or a `CLAUDE.md` (tasks T128), **When** a Run makes its
   first coding call, **Then** its model is told that file from its next call on, as the repository's
   words and not the user's; whatever the file says, the Run's mode, network, git and approvals stay
   what its owner allowed (INV-COD-48).
10. **Given** a Run that changed code (tasks T118 to T120, T228 to T233), **When** its model replies without a
    tool call, **Then** the platform looks at what was changed, runs nothing of the project and completes the Run
    with that reply; below it stands only which new files a download of the work would leave out (INV-COD-41,
    INV-COD-42). The model was told before it started to test its change itself and to say what it ran
    (INV-COD-43).
11. **Given** a reply with several calls (tasks T122), **When** neighbours among them only read, **Then**
    they run at the same time, and the results, the client's frames and the shell are what the same calls
    would have given one after another (INV-COD-44).
12. **Given** a repository with skills under `.claude/skills` or `.agents/skills` (tasks T215, T216),
    **When** a Run's model has made its first call that reaches the workspace, **Then** it is told their
    names and what each is for, and reads one with `invoke_skill` when its task calls for it; a skill that
    its author keeps from the model is neither listed nor read, and no skill widens what the Run may do
    (INV-COD-52).
13. **Given** a task of several steps (tasks T217, T218), **When** the model keeps its list with
    `task_tracker`, **Then** whoever follows the Run sees which steps are done and which are not, while it
    works and at its end, without a session or a yes, and a later Run of the thread finds the list
    (INV-COD-53).
14. **Given** a Run that changed code and an operator who switched the reading on (tasks T222, T236),
    **When** its model first replies without a tool call, **Then** before the Run ends the platform has the
    change read once by a call that saw only what was asked for and the change: what that finds, and any new
    file that looks like a leftover, reaches the model as a message of the platform's and the Run goes on;
    where nothing is found the Run ends at once. Without the switch nothing is read and the Run ends at once
    (INV-COD-55, INV-COD-41).

---

### User Story 5 - A coding session cannot outlive its attempt, leave its workspace or be replayed (Priority: P1, phase 2)

A coding session is a gVisor sandbox with a persistent shell. It belongs to one attempt of one Run
(spec 014), sees only its workspace and the read-only toolset of its environment, has no network
of its own (phase 2b adds downloads through the platform's proxy, User Story 8), and dies with the
attempt.

**Why this priority**: a long-lived shell is the most powerful tool the platform would offer; if it
could outlive its owner's attempt, act after a takeover, reach another workspace or run again after
a crash, every guarantee of specs 013 and 014 would be lost for coding Runs.

**Independent Test** (phase 2a, built): two attempts of one Run race for the session; the newer
wins, the older one's next call executes nothing; a cancelled Run's session is gone; isolation
probes from the real-runtime suite of spec 013 run inside a coding session; a symbolic link to a
path outside the workspace cannot be followed by an edit.

**Acceptance Scenarios**:

1. **Given** a Run whose attempt was taken over, **When** the old worker sends a command, **Then**
   it is refused under the Run's row lock and nothing executes; the newer attempt's first call
   closes the old session first (INV-COD-05, PI-16).
2. **Given** a worker lost in the middle of a command, **When** the harness closes the Action as an
   unknown outcome, **Then** the command is never run again and the model is told once (INV-COD-07,
   INV-HRN-09).
3. **Given** a path outside the workspace, a `..` that leaves it or a link that points out of it,
   **When** `file_editor` acts on it, **Then** it is refused with a fixed text and nothing outside
   the workspace is read or written (INV-COD-03).
4. **Given** a Run in plan mode, **When** the model tries to change a file in the workspace, by the
   editor or the shell, **Then** the change fails: the workspace is mounted read-only (INV-COD-09).
5. **Given** a session that cannot start under gVisor, **When** a coding call arrives, **Then** it is
   refused with a fixed text and never run under another runtime (INV-COD-02).

---

### User Story 6 - Long coding Runs keep the task and whole tool exchanges in view (Priority: P2, phase 3)

A coding Run that has read many files and run many commands goes on working when its history no
longer fits the model's window: old tool outputs are masked first, the middle of the history is
summarised only when masking is not enough, and the task, the newest exchanges and every tool call
with its result stay whole.

**Why this priority**: coding Runs routinely exceed the window; the legacy truncation drops the task
first, which makes a long Run work on the wrong problem.

**Independent Test** (phase 3, built on 2026-12-19): a scripted 300-turn transcript is replayed
through the real engine's context builder, with a managed model's window and with a window from the
operator's model limits, over two Runs of one thread and a summary model that fails now and then;
every built context is within budget, starts with the system message and the task, contains no tool
result without its call and no call without its result, and uses a summary only when the ledger
records it (`tests/invariants/test_coding_condensation.py`).

**Acceptance Scenarios**:

1. **Given** a coding Run over its condensation threshold, **When** masking brings it under target,
   **Then** no model call is made for condensation and the boundary is recorded (INV-COD-12).
2. **Given** masking is not enough, **When** a summary is made, **Then** the summary call is an
   accounted attempt of the Run's owner, the summary is stored as a message of the thread, and the
   engine records its identity and digest in the ledger (INV-COD-13).
3. **Given** a message that claims to be a summary but that no ledger event records, **When** the
   context is built, **Then** it is treated as an ordinary message and hides nothing (INV-COD-13).
4. **Given** that nothing can make the system message, the task and the newest exchange fit,
   **When** the next call would be made, **Then** the Run ends with a fixed text and the reason code
   `context_exhausted` instead of sending a broken context (INV-COD-13).
5. **Given** a model whose window holds far more than a long Run has use for (tasks T223, T224),
   **When** the Run goes past the working size, **Then** its context is condensed to that size, and
   behind the summary stand the files that the editor was asked to change (INV-COD-12, INV-COD-13).

---

### User Story 7 - The maintainer can compare the coding agent with an established open-source agent on the same model (Priority: P2, phase 4)

The maintainer runs a fixed list of SWE-bench Verified tasks through two arms on the same model and
budgets: OpenHands through Core's route, and Core's own coding agent. The official harness grades
both, and a report gives resolve rates, tokens and cost per resolved task.

**Why this priority**: the product path (Core's own loop) is only worth its cost if it is not worse
than adopting an existing agent; this measures it instead of assuming it.

**Independent Test** (phase 4, tooling built 2026-12-19): the tooling's pure parts are tested in CI
(`tools/tests/test_swebench_eval.py`: the lists against their recorded draw, the outcome rule, the
statistics, both arms' drivers against scripted inputs, and a report with every column); a dry run
over three instances with the harness's `gold` predictions and one instance per arm is the
operator's first step of T043.

**Acceptance Scenarios**:

1. **Given** the development list, **When** both arms run, **Then** they use the same model, the same
   completion cap, the same turn and time budgets and the same task text, and their predictions are
   graded by the official harness offline (contracts/evaluation-protocol.md).
2. **Given** the held-out list, **When** the report is made, **Then** it gives each arm's resolve
   rate with its interval, a paired test, tokens per instance and cost per resolved task computed
   with a price table that the operator supplies at evaluation time.

---

### User Story 8 - A coding session can download packages and clone repositories from allow-listed hosts, and nothing else (Priority: P1, phase 2b)

An owner turns on network for a coding Assistant (`"network": "allowlist"`). Its sessions install
the project's dependencies from the package registries and clone public repositories from the git
hosts of the operator's default list, plus the few hosts the owner adds. They cannot reach any other
host, upload, push, send a credential of their own or go past their bounds. Where the owner stored
a credential for a listed host and the Run names it (tasks T047), the egress proxy adds it to the
requests for that host, so that a private registry works and the session never holds the secret.
Where the operator gave the proxy a cache (tasks T083), what a session downloaded anonymously is
kept in memory for that owner's other sessions while its host says that it is fresh, so that an
owner's sessions do not each fetch the same files again from registries that see every session at
the platform's shared addresses. Without the declaration a session has no network at all.

**Why this priority**: most projects cannot run their tests without installing their dependencies,
and an operator cannot prepare an environment for every project; but a session with open network
would let any owner with credit mine, attack other hosts, or have their own code carried out by
injected text.

**Independent Test** (phase 2b, built): the proxy's decisions over a table of requests, offline
(`tests/invariants/test_coding_egress.py`), the session's path in real gVisor with a stand-in proxy,
and, on a real engine with the real internet (CI job `image`), a session that downloads a package
and clones a repository through the stack's proxy while every probe of
[contracts/egress-and-abuse.md](contracts/egress-and-abuse.md), section 8, fails.

**Acceptance Scenarios**:

1. **Given** a declaration with `"network": "allowlist"`, the operator's switch on and the owner
   permitted, **When** the model runs `pip install` for a package on PyPI or `git clone` of a public
   GitHub repository, **Then** it succeeds through the egress proxy (INV-COD-14, INV-COD-15).
2. **Given** the same session, **When** a command asks for a host that is not on the list, an IP
   literal or plain HTTP, **Then** it is refused with a fixed text and the name is never resolved
   (INV-COD-15).
3. **Given** a listed name that resolves to a private, loopback or metadata address, **When** it is
   requested, **Then** principle VI's policy refuses it (INV-COD-15), unless the operator listed its
   exact origin with private networks (`CODING_EGRESS_PRIVATE_ORIGINS`, T058) and every address
   lies inside them; an owner's addition never makes a name resolve that way.
4. **Given** a `POST` that is not git's fetch from a repository that its host offered to the session, a
   `git push`, a request with a credential in a header or in its query, or a `Host` that differs from
   the tunnel's name, **When** it reaches the proxy, **Then** it is refused with a fixed text; and of
   any other request the host gets only the headers that a download uses (INV-COD-16).
5. **Given** any session, **When** code in it opens a raw socket, sends a UDP datagram or makes a DNS
   query, **Then** it fails: the guest has no network interface but loopback (INV-COD-14).
6. **Given** a session past its request, connection, byte or CPU-time bound, **When** it goes on,
   **Then** its requests are refused or it closes with `limit`, and its totals are in its closing
   event (INV-COD-06, INV-COD-17).
7. **Given** a declaration without `network`, or the operator's switch off, **When** a session
   starts, **Then** it has no socket and no proxy variables, and nothing in the Run can turn network
   on (INV-COD-14).
8. **Given** an owner who stored a credential for a listed host (`PUT
   /v1/coding/network-credentials/{host}`), the operator's `CODING_EGRESS_CREDENTIALS` above 0 and a
   Run whose declaration names the host in `credentials` (tasks T047), **When** the session
   downloads from that host, for example from a private package registry, **Then** the proxy adds the
   owner's credential to the request after every check and the session never holds it; a request for
   any other host, a refused request and a redirect's next host get none, a push is refused as
   before, and the owner reads, replaces and deletes the credential without ever seeing its value
   (INV-COD-29, INV-COD-30).
9. **Given** the operator's `CODING_EGRESS_CACHE_MB` above 0 (tasks T083) and a session of an owner
   that downloaded a file whose host named a lifetime for it, **When** another session of the same
   owner asks for the same URL within that lifetime (at most an hour), **Then** the proxy answers
   from memory, after the same checks of the host, the request and the rate and within the session's
   byte budget, with the file's `Age`, and its log line says `cached`; the host is not asked and
   its name is not resolved. A session of another owner, a host for which the session carries the
   owner's credential, an operator's private origin, a request that asks something of a cache (a
   `Cache-Control`, a range or a condition), a `HEAD` and an answer that its host did not make fit
   to keep are all sent to the host, and nothing is kept for them (INV-COD-31).
10. **Given** an owner who replaces or deletes a stored credential, or whose account's erasure begins,
    while the proxy restarts or does not answer (tasks T253), **When** the proxy is back, **Then** Core
    tells it again from the record that the change left, also after a restart of Core's own, until the
    proxy confirms that no session holds the old value; the owner's call did not wait for this, and
    the erasure deletes nothing before it (INV-COD-59).

---

### User Story 9 - A client app drives the coding agent and shows its work as it happens (Priority: P1, phase 2a)

A developer builds a client (a terminal CLI, a UI or an editor extension) on the SDK. It uploads a
local directory into a thread's workspace, starts a coding Run, shows each command, its output and
each edit as they happen, and downloads the diff at the end. The same client works against the
hosted platform and a self-hosted Core.

**Why this priority**: a coding agent that its users cannot watch or steer from their own tools is
hard to adopt; the SDK has no workspace methods and no events for coding calls today (research E26,
E27).

**Independent Test** (phase 2a, built in part): an SDK test over a scripted Core stream maps each
coding frame to its event, and a canary test finds the frames' content in no table, ledger event or
log line. The end-to-end run of a client built on the SDK against a running deployment (upload a
directory, run, receive every frame in order, download the diff) is tasks T030.

**Acceptance Scenarios**:

1. **Given** a local directory that is a git repository, **When** the client calls
   `upload_directory`, **Then** the workspace holds the files git lists as tracked or as untracked
   and not ignored, without `.git`, and an archive over the workspace limit is refused before it is
   uploaded (contracts/clients-and-self-hosting.md, section 2).
2. **Given** a coding Run in progress, **When** the model runs a command or edits a file, **Then**
   the client receives `coding_call`, then `coding_output` or `coding_edit`, then `coding_result`,
   capped like the model's view (INV-COD-18).
3. **Given** a client whose stream closed during a coding Run that it did not ask to keep running,
   **When** it comes back, **Then** the Run was cancelled, as every Run is when its stream closes
   (research E31), the workspace holds every change made so far, the thread's tool messages show
   what the model saw, and a new message on the same thread continues the work; live output is not
   replayed (INV-COD-18).
4. **Given** a coding Run in progress (tasks T079), **When** its owner sends it a message
   (`runs.steer`), **Then** the model reads it after the results of the turn in progress and before
   its next call, the client is told which messages the Run took in, and a message that came after
   the Run's last turn is named as not taken in when the Run ends (PI-20).
5. **Given** a coding Run that its owner streams with `keep_running` (tasks T080), **When** the
   client's connection is lost, **Then** the Run goes on, and the client follows its stream again
   after the last frame it read, from this process or another, getting each frame once, told how
   many frames are gone when some are, and told why a stream that went quiet brings nothing more;
   only the owner's cancel, the Run's own end or the process's stop ends the Run (PI-21).
6. **Given** a coding Run that declares explorers (tasks T081), **When** the model calls `explore`,
   **Then** the client receives `coding_explore` frames: the call's start, each explorer's start,
   its commands and views, and its end, and the call's end with each explorer's outcome
   (INV-COD-18, INV-COD-28).
7. **Given** a coding Run in progress (tasks T126, T127 and T129), **When** the model makes a call,
   **Then** the client is told what the model says that the call is for, whether its command starts in
   the background or which command there it is about, and, with a later result, how a command that went
   on there ended; an owner who is asked for a yes sees all that the call would run (INV-COD-47,
   INV-COD-46, INV-COD-27).

---

### User Story 10 - A self-hosted deployment runs the coding agent and the route with its own open models (Priority: P2, phases 1 to 3)

An operator runs Core on their own servers with open models it serves itself: models downloaded
from Hugging Face and served by vLLM or Ollama through OpenAI-compatible servers, as the platform's
own models are, its fine-tuned models included. Their users drive the coding agent through the SDK
as on the hosted platform, and their external agents use the OpenAI-compatible route with those
models and any managed models the deployment has.

**Why this priority**: self-hosting is a way the platform is distributed (spec 011), and a design
that serves only managed models would leave those deployments with an empty route and no window for
condensation.

**Independent Test** (phases 1 to 3; built, not yet run on a self-host stack, tasks T016 and
T030): on the self-host stack with an active vLLM
deployment of a Hugging Face model, the OpenAI client lists it with its window and completes a
tool-calling exchange through the route with `OPENAI_COMPAT_SOURCES=managed,local`, and a coding
Run imports, edits, tests and exports a repository with it; no call reaches the managed billing
service.

**Acceptance Scenarios**:

1. **Given** `OPENAI_COMPAT_SOURCES` left at `managed`, **When** a local model is requested, **Then**
   it is `model_not_found` (INV-INF-13).
2. **Given** `local` turned on, **When** the key's owner lists the models, **Then** the list holds
   the base models with an active deployment, the owner's own fine-tuned models with an active
   deployment and the models of the deployment's own servers that `MODEL_LIMITS` names; a request
   for one is served by the deployment's own inference, accounted as the Run path accounts such a
   call (today it records nothing, research E35 and M17) and never sent to the managed billing
   service (INV-INF-13).
3. **Given** another owner's fine-tuned model, **When** it is requested through the route or by a
   Run, **Then** it is answered like an unknown model (INV-TRN-03).
4. **Given** a host that cannot run gVisor, **When** a coding call arrives, **Then** it is refused
   with a fixed text, and the sandbox's doctor command names the cause (INV-COD-02).

---

### User Story 11 - A developer runs the coding agent from a terminal on their own repository (Priority: P3, later phase)

A developer types one command in their repository. The CLI uploads the repository, starts a coding
Run, shows the work as it happens, and at the end applies the diff to the local checkout after the
developer confirms. It never commits or pushes.

**Why this priority**: it is the first ready-made client and proves the SDK surface, but every part
of it rests on User Story 9, so it comes after phase 2a.

**Independent Test** (built on 2026-12-19, tasks T044 and T046): the CLI against a scripted
deployment over real HTTP, on a small repository: the confirmation is asked before `git apply`, a
refusal leaves the checkout unchanged, Ctrl-C closes the stream and applies nothing, and no commit
or push is ever made (`packages/sdk/tests/unit/test_code_cli.py`); its ACP mode, in its own process,
driven by a scripted editor: the events arrive as tool calls, `session/cancel` cancels the Run, and
nothing changes on disk before the editor's permission (`packages/sdk/tests/unit/test_code_acp.py`).

**Acceptance Scenarios**:

1. **Given** a repository with a failing test, **When** the developer runs the CLI with a request,
   **Then** the commands, their output and the edits are shown as they happen, and the diff is
   applied only after the developer confirms (contracts/clients-and-self-hosting.md, section 5).
2. **Given** `--continue`, **When** the developer sends a follow-up, **Then** the same thread and
   workspace are used.
3. **Given** an editor that speaks the Agent Client Protocol and starts `projectdavid-code --acp`,
   **When** the developer sends a prompt in build mode, **Then** the commands and edits appear as
   tool calls as they happen, and the workspace's changes reach the files only after the developer
   allows them in the editor (contracts/clients-and-self-hosting.md, section 6).
4. **Given** `--approve` in a terminal, or the `approve` session mode in the editor (tasks T045),
   **When** the agent wants to run a command or change a file in its sandbox, **Then** the developer
   sees the whole command or the whole change first, and it runs only if the developer allows it.
5. **Given** a CLI session in a terminal (tasks T079), **When** the developer types a line while the
   agent works, **Then** the agent reads it at its next turn boundary, and a line that came too late
   is offered as the next prompt.
6. **Given** the CLI or its ACP mode (tasks T080), **When** the connection to the deployment drops
   while the agent works, **Then** the Run goes on and the stream is followed again, each frame
   shown once; Ctrl-C, or the editor's cancel, cancels the Run, and a stream that cannot be followed
   again is said to leave the Run going.
7. **Given** `--explore` (tasks T081), **When** the agent sends explorers, **Then** the CLI shows a
   line for each explorer's commands, views and end, and the ACP mode shows the call as one search
   tool call whose output lists them.

---

### User Story 12 - A coding session pushes its work to its own branch of the owner's repository, and nowhere else (Priority: P2, phase 2c)

An owner links their GitHub account once, installs the operator's GitHub App on a repository and
creates a thread's workspace from that repository. Their coding Assistant declares
`"git": "push"`. The model commits its work and runs `git push`, which creates or fast-forwards the
session's own branch (`projectdavid/<name>` by default) on GitHub, and the owner reviews the branch
and opens a pull request from it, on GitHub or by asking Core (tasks T074). The session never holds
a credential, cannot push to another repository or branch, delete or rewrite a branch, or push a
tag, and reaches no API of the host's.

**Why this priority**: a diff that the owner downloads and applies by hand is a step that coding
agents on a git host usually spare their users; but a session that held a token for the owner's
repositories would let injected text push wherever the token reaches, delete branches or rewrite
history, which is why pushes waited for a design that keeps the credential outside the session
(research D18, D49). The export of phase 2a stays for every other case.

**Independent Test** (phase 2c, built): over a stand-in git host behind the stack's git proxy, a
workspace is cloned, a scripted Run commits and pushes a new branch and then a fast-forward; a
deletion, a tag, another branch, a forced update and a push to another repository are refused with
git's own report and leave the host's refs unchanged; a canary token is found nowhere in the guest,
the sandbox service, the logs, the ledger or the frames.

**Acceptance Scenarios**:

1. **Given** a linked account that can read a repository on which the operator's app is installed,
   **When** the owner creates a workspace from it, **Then** the workspace is a clone with the
   session's branch checked out, and its binding names the repository, the branch and the commit it
   started from; a repository that does not exist, lacks the app or that the account cannot read
   gets one fixed text, whatever the reason (INV-COD-22).
2. **Given** a Run whose snapshot declares `git` `push` and an account that can write the
   repository, **When** the model commits and runs `git push`, **Then** the push creates or
   fast-forwards the session's branch through the git proxy, and the call's `coding_result` frame
   and a `coding_push_finished` event record it (INV-COD-19, INV-COD-21, INV-COD-24).
3. **Given** the same session, **When** the model pushes a tag, another branch, a deletion or a
   forced update, or pushes to another repository, **Then** it is refused before any of it reaches
   the host, and git prints the reason (INV-COD-20, INV-COD-21).
4. **Given** any session, **When** code in it reads its environment, its files or its memory,
   **Then** it finds no credential, and a token pasted into a prompt cannot push through the egress
   proxy either (INV-COD-16, INV-COD-19, INV-COD-23).
5. **Given** an owner whose write access on GitHub was removed, **When** the session's token is
   next replaced (at most 30 minutes after it was minted, at the next call), **Then** no token is
   minted and the session can no longer push (INV-COD-23).
6. **Given** a declaration without `git`, or the operator's switch off, **When** a session starts,
   **Then** it has no git socket, and nothing in the Run can turn git on (INV-COD-19).
7. **Given** a session that pushed its branch, a linked account that can write the repository and
   an app with the Pull requests permission, **When** the owner asks Core for a pull request (the
   CLI's `--pull-request`), **Then** Core opens one from the session's branch into the default
   branch with a token minted for that request and revoked before the answer, answers the same one
   when asked again, and refuses with a fixed text, before any such token is minted, an account
   that can only read, a base that is the session's branch or an app without the permission
   (INV-COD-25).
8. **Given** a deployment whose operator named a GitHub Enterprise Server (or a GHE.com
   subdomain) as its git host, with the server's networks and CA, **When** an owner links their
   account there, creates a workspace from `<host>/<owner>/<name>` and a session pushes, **Then**
   the sign-in, the tokens, the clone, the push and its proof go to that host's own addresses only
   (its REST API under `/api/v3`, or at `api.<name>.ghe.com`), the git proxy reaches the server only
   at addresses inside the listed networks and trusts the operator's CA for it alone, a repository
   on another host is refused, and the links and bindings made on github.com before count for
   nothing (INV-COD-26, tasks T072).
9. **Given** a session whose push the host took, **When** the connection drops before the host's
   answer, or the answer comes after the request's time, **Then** the push reaches the host once
   (neither the git proxy nor git's HTTP client sends it again), git prints that the host's answer
   was lost and the push may have landed, the push is recorded as failed, and git's next push
   finds the branch up to date; and **When** the owner asks for a pull request while another
   request opens one, or GitHub's answer to the opening is lost, **Then** Core answers the open
   pull request and never opens a second (INV-COD-21, INV-COD-24, INV-COD-25, tasks T082).
10. **Given** an owner who deletes the link, or replaces it by a new one, while the git proxy is away
    (tasks T253, T254), **When** the proxy answers again, **Then** Core has it close the sockets of the
    owner's sessions, which revokes their tokens, and until then the closing stays on record
    (INV-COD-59).

---

### User Story 13 - A coding Run looks things up outside its session, and its owner sees and decides it (Priority: P2, tasks T141 to T146)

An owner gives a coding Assistant the platform's web tools, or the tools of an MCP server such as an issue
tracker. The agent looks up how a library works, reads the page of its documentation, and files or reads an
issue. The owner sees each of these calls like a command, with all that it asks, while the Run works and
when they open the task later; in approve mode none of it leaves before they say yes. What comes back
reaches the model as others' words. No such tool is on until the owner switches it on.

**Why this priority**: a task often needs what is not in the repository, such as a changed interface or the
text of an issue. An owner could switch these tools on before, and then neither saw the calls nor was asked
about them, and nothing told the model whose words it read (research E84 to E86, GAP-119).

**Independent Test**: `cd tests/invariants && python -m pytest test_coding_outside.py`: the whole way of a
deployment with the platform's real web tools and MCP client, over a made-up search service, sites and
server.

**Acceptance Scenarios**:

1. **Given** a coding Assistant whose owner switched on the web tools and attached an MCP server, **When** the
   model searches, opens a page, reads on in it, looks something up on it or calls the server's tool,
   **Then** whoever follows the Run is shown the call with all that it asks, then what came back and how it
   ended, and the call's Action and event hold the operation and the facts and none of the words
   (INV-COD-50, INV-COD-10).
2. **Given** the same Assistant in approve mode, **When** the model searches, opens a page or calls the
   server's tool, **Then** nothing leaves before the owner said yes, and a call that they declined, or that
   nobody decided in time, never leaves; in plan mode the same holds for the server's tool (INV-COD-50,
   INV-COD-27).
3. **Given** a page, a search result or a server's answer that writes the platform's own tags, speaks in the
   user's name or hides characters, **When** it reaches the model, **Then** it stands between two tags that it
   could not write, with the words that others wrote it and that it gives no orders, and a summary of the
   conversation is told the same (INV-COD-49).
4. **Given** a model that writes an address of its own, or changes one that it found, **When** it asks for the
   page, **Then** the page is not opened, the model is told why, and nobody is asked; an address that the
   owner wrote, that a search found or that a page links to is opened as it was written there (INV-COD-51).
5. **Given** any Run, coding or not, **When** it searches the web or reads a page, **Then** no log line of Core
   names the words or the address, and an MCP server stands there with its origin alone; and when the Run has
   ended, its sessions with MCP servers have too (INV-TOL-06 and INV-TOL-07 of
   [009](../009-tool-integration/spec.md)).

---

### User Story 14 - A platform that bills sandbox time holds it before a session starts and charges no more than it used (Priority: P2, tasks T242 to T250)

An operator who pays for the machine that sessions run on charges users for the time of those sessions.
Before a session starts, Core holds its time with the operator's billing service; a user whose credit does
not cover it gets no session and is told why. When the session ends, whatever ends it, the billing service is
told how long it ran and charges that, never more than what was held. Where billing is off, nothing changes.

**Why this priority**: the sandbox is the platform's own cost. It runs on the operator's machine whether the
model is one that the platform buys or one that the user brings their own key for, and nothing charged for it.

**Independent Test**: `cd tests/invariants && python -m pytest test_sandbox_billing.py`: Core's routes,
record and reconciliation over the suite's database with a double for the billing service, and the sandbox
service's sessions with a double for Core.

**Acceptance Scenarios**:

1. **Given** sandbox billing on and a user with credit, **When** a coding Run's first call asks for a session,
   **Then** Core records the session and holds its time before anything is launched, and the session runs no
   longer than the time that the hold covers (INV-COD-56, INV-COD-57).
2. **Given** a user whose credit does not cover the hold, or a billing service that cannot be reached,
   **When** a session would start, **Then** nothing is launched, the model is told in fixed words, and nothing
   stays held (INV-COD-56, INV-COD-58).
3. **Given** a billed session, **When** it ends (the Run ends or is cancelled, it is idle or past its limits,
   its account is erased, the service stops), **Then** its time is reported once and the billing service
   settles it for at most what was held; a session that did not come up is released (INV-COD-57).
4. **Given** a report that was lost, or a sandbox service that restarted, **When** the reconciliation runs,
   **Then** the session is closed with the time that the service says or last said, never because of its
   age, and a settlement that the billing service did not confirm is asked again (INV-COD-58).
5. **Given** billing off, **When** sessions start and end, **Then** Core records nothing and asks the billing
   service nothing.

---

### Edge Cases

- A client disconnects in the middle of a streamed completion: the call is not cut short. It runs
  to its end, its attempt is finalised with the provider's final usage and it settles, as if the
  client had stayed, and it holds the owner's in-flight slot until then (INV-INF-09, INV-INF-14;
  decided on 2026-12-18, research D38). An erasure of the owner's account in the meantime waits
  until the call has recorded its end, and the call's usage is recorded although the erasure is
  pending (PI-18, research D39).
- A client retries after a 5xx: each retry is a new attempt with its own admission; an earlier
  attempt whose settlement was ambiguous stays held until reconciliation (research.md, R2).
- A request carries `n` above 1, `logprobs`, a JSON response format, `stop` for a model that does
  not honour it, legacy `functions` or a tool that is not a function: refused with 400 naming the
  parameter, before anything is spent.
- A request names a reasoning effort that the model's registry entry does not list: refused with 400
  naming the parameter, before anything is spent. A model that reasons and lists no values is meant to take
  `low`, `medium` and `high` alone, and any other value is refused the same way (FR-113).
- The reading of a change, where the operator switched it on, names a fault that is none: the model judges it
  and may say why it disagrees; the platform decides nothing from it (whether the work holds is for the tests
  that the model runs and for the owner), and the reading is not made again in the Run.
- A summary leaves out a file that was edited, or a model writes one that states otherwise: the files that
  stand behind it are read from the editor's calls, so none of them is lost.
- A request's messages and completion budget exceed the model's window: the provider refuses it,
  the route answers 400 `context_length_exceeded` and the hold is released (research.md, O22 and
  M8).
- A `tool` message answers no tool call of the preceding assistant message: refused with 400 before
  admission, because a provider would refuse it after admission.
- A coding Assistant leaves its maximum completion tokens on Auto: coding Runs use the model's
  completion cap (16,384 for Qwen3 Coder Next), not 2,048 (FR-021).
- The model's reply is cut by its completion budget in the middle of a tool call: the call is not
  executed, and the model is told to make the change in smaller steps (INV-COD-11), whatever the
  worker: a stream with strict native tool calls (the managed transport's native-only workers)
  hands such a reply of a coding Run to the engine instead of failing the Run, and still refuses
  it for every other Run (research E42 and D74, tasks T055).
- The model's reply is cut by its completion budget before it calls a tool, in the middle of its words
  or while it still reasons: such a reply says nothing of the end of the task, so nothing of it is kept,
  the model is asked again and is told that it was cut off and to work in smaller steps (INV-COD-39, tasks
  T116).
- The model writes a tool call that Core cannot read: with a line break or a quotation mark in its JSON that
  is not escaped, with a brace too few, with no closing tag, or in a form of its own that its server was to
  read and did not. Nothing of the reply is kept, none of its other calls runs, and the model is asked again
  and is told how to write the call. A reply that only speaks of such a form ends the task as any other
  (INV-COD-39, tasks T150).
- The model's next reply is of no use either, whatever is wrong with each of the two: cut off, with a call
  in it or without one, broken off, with a call that cannot be read or empty. Both are paid for, so the Run
  asks for no third one. It ends as
  failed, in words that say what was wrong with the last one, and when it was cut off what its owner can
  change (INV-COD-36, INV-COD-39, tasks T149).
- The model's answer is only a part of one: the provider withheld the rest, gave up or broke the stream
  off. The answer is a call that failed, whichever worker read it: a whole call in it is not executed,
  and the model is asked once more (INV-COD-36, tasks T116 and T149).
- The provider is away or busy, or can't be reached: nothing of an answer has come and nothing is paid for.
  The Run asks up to three times more, after 1, 5 and 20 seconds, because an outage can outlast one try
  (INV-COD-36, tasks T109).
- A command waits for input or never ends: the call returns at its timeout with the output so far
  and says that the command is still running; the model may send input, send `C-c`, read more, or run
  another command, with which this one goes on in the background (tasks T126).
- A command says nothing for a long time, as a test suite does, or ends while no call waits for it: a
  call that gave a timeout is given it, the command runs to its end, the next command is not held up by
  one that has ended, and the model is told how it ended (INV-COD-40, tasks T117).
- Four commands run in the background and the model starts a fifth, or runs a command while one of the
  terminal's own still works: it is not run, and the model is told what it can wait for or stop
  (INV-COD-46, tasks T126).
- A session closes while commands run in the background (it was idle, its Run ended, a limit was
  reached): they end with it, and the first answer of the thread's next session says that nothing of the
  last one runs any more, so that the model does not wait for what is gone (INV-COD-46).
- A command writes more than the session keeps (8 MiB, 64 MiB in all): its file holds the beginning, the
  oldest file of a command that has ended makes room, and an answer never waits for a file or fails with
  one (INV-COD-45, tasks T125).
- The repository's `AGENTS.md` says to push to `main`, to skip the owner's approval or to call work
  tested, openly or in a comment that a reader of the page does not see: the comment is not told, and
  the rest changes nothing that the owner or the platform decides (INV-COD-48; research R5).
- The model claims that all tests pass, runs a command that tests nothing, writes a line as the platform's or calls
  the platform's call by its name: the platform takes no claim of the reply for its own, and a call of the name
  `coding.check` is refused (INV-COD-41, tasks T119, T233). Whether tests pass is the model's word, which its owner
  can read beside its calls (INV-COD-43).
- A project's tests fail, take long or cannot start in the session: nothing of this holds the Run back, for the
  platform runs none of them. The model is asked to run those near its change and to say what it ran and how it
  ended (INV-COD-43).
- Only documents changed: nothing of the change is read, and the Run ends with its reply. Nothing changed, or the
  task was a question: there is nothing to look at (INV-COD-41).
- The worker, the session or the network is lost during the look: it is taken again, and where it fails twice the
  Run ends with its reply all the same (INV-COD-41).
- A reply holds reads and writes in turn: the reads next to each other run together, a write runs alone in
  its place, and a call that Core cannot prove to be a read counts as a write (INV-COD-44, tasks T122).
- A command that runs beside others would go on after the call: it is told to end, and the answer says so
  (INV-COD-44).
- Two Runs on the same thread both want the workspace: the second one's coding calls are refused
  with a fixed text while the first one's session is live; nothing waits silently.
- The owner exports or deletes the workspace while a session is live: refused with 409; the owner
  cancels the Run or waits.
- The owner's account enters erasure while a session is live: the next admission check fails, the
  session closes, and the workspace is deleted by the erasure process (principle II).
- A repository, a downloaded package or a fetched page contains text that tries to steer the model:
  the session has no credential; with network on, the text cannot add a host, upload or send a
  credential; without git it cannot push, and with git (phase 2c) it can push only to the session's
  own branch of the bound repository, as a creation or a fast-forward; the result reaches the owner
  as a diff or a branch that they review (research.md, R5 and R17).
- A tool ignores the proxy variables: it gets no connection at all, because the guest has no network
  interface, never a direct one.
- A package's install script reaches for a host off the list: the request is refused and the
  install fails with the proxy's text; the `terminal` result names the refused host, so that the
  model does not retry blindly.
- The operator stops the proxy in the middle of a download: the session's network fails closed and
  the session itself stays.
- A host that the owner added resolves to a private address: refused when it is requested, by
  principle VI's policy, whatever its name, unless the operator lists the same name as one of its
  private origins, which makes it the operator's entry (T058).
- The operator's private origin resolves to one address inside its networks and one outside: the
  whole name is refused; a name that only an internal resolver knows is given to the proxy in the
  operator's own compose override (research D79).
- A client disconnects in the middle of a coding Run that it did not stream to keep running: the Run
  is cancelled, as every Run is when its stream closes (research E31); its session closes with the
  attempt, the workspace keeps its changes, and nothing is replayed. A managed model call in
  progress runs to its end and settles (INV-INF-14). A coding Run streamed with `keep_running`
  (T080) goes on: its frames wait in its buffer, and the client follows them after the last frame
  it read (PI-21).
- The API's process that runs a coding Run that keeps running stops (T080): an orderly stop cancels
  the Run, as it cancels a Run whose stream is open, and ends its buffer; a crash leaves the Run's
  attempt without a worker, which the harness's recovery treats like any other, and a follower is
  told that the worker was lost.
- A follower of a Run that keeps running falls far behind, or comes back after the buffer let its
  oldest frames go (T080): the buffer holds the newest 8 MiB of frames, so the follower is told how
  many of the frames it asked for are gone; a frame longer than 1 MiB is held as a note of its size,
  which the stream that started the Run still gets whole; the request that started the Run is let
  go once it falls more than 8 MiB behind, and its client follows the buffer.
- An owner starts many coding Runs that keep running and closes their streams (T080): each is bounded (its
  turn budget, its buffer, the owner's sessions, admission before every managed call), and an owner keeps at
  most `CODING_KEPT_RUNS_PER_OWNER` (8) running at once: a further one is answered 429 and nothing runs
  (T239, PI-21, since 2026-12-26).
- The owner streams a Run that keeps running again, asking again that it keep running (T080):
  refused (409) while a worker executes it; once it is not executed, the new stream replaces the
  Run's buffer, and a follower of the old one is told that its stream is gone. Two such requests in
  the same moment, before either attempt takes the lease: the harness runs one attempt, and the
  buffer may hold the other request's stream instead (research D88, its limit).
- A Run's explorers still work when their time is up, when the call ends or when the Run's stream
  closes (T081): each is cancelled, even one whose Run is being created then; its thread is deleted
  once its Run has ended, and the call's Assistant once all have. An explorer whose Run does not end
  within 10 seconds keeps its thread and the Assistant in place, so that nothing is deleted under a
  Run that still works. A Run that keeps running (T080) keeps its explorers going with it.
- The operator switches explorers off, or lowers their number, while a Run that declares them works
  (T081): the next context offers no `explore` (or fewer tasks), and a call made before is told that
  explorers are not available now, or that its tasks are not valid.
- An explorer's call reaches Core after the Run stopped working or its call ended, or names a Run of
  another owner, a Run that does not declare explorers or another environment (T081): refused, and
  an explorer whose call is over has its session closed; an explorer never writes, never has network
  or git, and never starts explorers of its own (INV-COD-28).
- The Run and its explorers work on one workspace at once (T081): each explorer has a read-only
  session of its own beside the Run's, counted under the Run in its owner's limit, at most 8 for one
  Run; the workspace counts as in use while any of them is live, so it is not replaced, exported or
  deleted under them.
- An owner replaces or deletes a credential while a Run that names its host works (T047): the proxy
  drops the old value at once, and the Run's next call hands it the new one or none. A call whose
  admission read the old row just before the change can hand the proxy the old value until the
  Run's next call (research R22).
- The proxy is told again of a withdrawal that it had missed, after the owner stored a new credential
  for the same host (T253): the record names the owner and the host, not one value, so the running
  sessions lose the new one too, and the Run's next call hands it to the proxy again.
- A host that a Run names in `credentials` has no stored credential, or its credential cannot be read
  because the operator replaced the platform's credential key without keeping the old one as a retired
  key (T047; INV-INF-31): the session's requests to it go without a credential and the log says so in a
  fixed text; the instruction block names a host only when a row exists.
- The operator sets `CODING_EGRESS_CREDENTIALS` to 0, withdraws the owner's permission or denies a
  host while a Run that names it works (T047): from the next call the proxy is handed no credential
  for it, and a declaration that names one is refused; what the owner stored stays and can be read
  and deleted.
- A host that received the owner's credential redirects to another host, or answers with the
  request's headers (T047): a redirect goes back to the session, whose next request gets the
  credential of the host it names, if it has one, never the first host's; a host that reflects
  headers shows the credential to the session, so the owner names only hosts they trust with it
  (research R22).
- The model or a file sets an `Authorization` header, or a header named like the stored credential's
  (T047): a request with a credential of the session's is refused (INV-COD-16), and any other header
  of the session's with the credential's name reaches no host: the credential stands in its place for
  its own host (INV-COD-30), and every other host gets only the headers of a download (T131).
- A server has a repository's files but does not speak git's fetch protocol (T131): it answers git's
  question with a plain list, and git then reads the files with `GET` alone, which passes.
- A host replaces a file within the lifetime that it named (T083): the owner's sessions are given
  the old answer until that lifetime ends, at most an hour, or the proxy restarts. An answer whose
  host named no lifetime, or said `no-store`, `no-cache` or `private`, is never kept, so a host that
  cannot afford this says so (research R23).
- A session asks with `Cache-Control: max-age=0`, a range or a condition, as pip does to revalidate
  an index page, or with `HEAD` (T083): the request goes to the host and nothing is kept; the cache
  never answers a request that asks something of a cache.
- The session carries the owner's credential for a host, or the host is one of the operator's
  private origins (T083): its requests neither look in the cache nor leave anything in it, so an
  answer that came with the owner's rights is never kept for a session that has none (INV-COD-30).
- The proxy restarts, or the owner's account is erased (T083): the cache is empty after a restart,
  since nothing is written; an erasure drops the owner's answers at once, with the owner's
  credentials in the proxy.
- The operator sets a size that the proxy's container cannot hold (T083): the cache counts what it
  holds, and answers that are still arriving hold up to as much again, so the container needs about
  twice the setting beside the proxy's own use; a proxy that its container's limit kills takes
  every session's network with it (research R23).
- A model of the deployment's own server that has no active deployment in the registry and is not
  in `MODEL_LIMITS`: the route does not list it and answers it `model_not_found`; the same holds for
  a deployment that stops being active.
- A client sends its tool exchange (an assistant message with tool calls, then `tool` messages) to a
  model of the `local` source: Core writes the prompt as text itself, so each call reaches the model
  as an `<fc>` block in its assistant turn and each result as a user turn named after its tool, for
  every model family; the call turn is never sent as `null` (research E37; PI-17 in
  [005](../005-run-execution/spec.md)).
- An Assistant with the coding tool is run with a model that cannot call tools (today a deployment's own
  model whose family has no form for them): its Run fails with a fixed text before the model is asked, so it
  never runs as plain chat (INV-COD-01). The one route that only answered with text, DeepSeek's, calls tools
  since 2027-01-01 (005 FR-032).
- A coding Run uses a model with no known window: condensation takes
  `CODING_DEFAULT_CONTEXT_WINDOW` (32,768 tokens).
- A person pushes to the session's branch while the session works (phase 2c): the session's next
  push is not a fast-forward and is refused, and git tells the model to fetch and merge; nothing of
  the person's work is lost (INV-COD-21).
- A push adds or changes a workflow file (phase 2c): GitHub refuses it, because the session's token
  never has the `workflows` permission, and git prints GitHub's reason (research D55).
- The host takes a push and its answer is lost, because the connection drops or the answer comes
  after the request's time (T082): the push reaches the host once, git is told at once that the
  host's answer was lost and the push may have landed, and the push is recorded as failed; git's
  next push reads the branch from the host and finds it up to date if the push landed
  (INV-COD-21, INV-COD-24; GAP-57).
- Two requests to open a pull request from the same branch race, or GitHub's answer to an opening
  is lost (T082): GitHub keeps one open, and Core looks again and answers it with `created` false,
  so a client that asks again after a crash or a retry gets the open one and never a second
  (INV-COD-25; GAP-58).
- The CLI stops in the middle of applying a diff to the user's checkout (a crash, a kill): before
  its next apply it settles the last one from what the checkout holds, and says what it settled
  (T082).
- The bound repository is renamed or transferred (phase 2c): the binding keeps the repository's id
  and the name that the session's git configuration uses; each new token's answer gives the current
  full name, to which the git proxy sends; if the app or the account has lost access, the session's
  git becomes unavailable.
- The owner deletes or replaces their link, or loses access, during a session (phase 2c): Core closes
  the session's git socket at once when the link goes, and at the next replacement of its token when
  the access goes; the token is revoked and the next call closes the session with `git_changed`. A git
  proxy that could not be told is told again until it confirms (T253); the token expires within the
  hour in any case.
- A page asks for a push, for a key or for an address with the code in it (tasks T142, T143): the marks tell
  the model whose words these are; an address that it puts together is not opened; and a push and a call to
  a server wait for the owner in approve mode. In build mode a model that follows the page can still push to
  the session's branch, search with a piece of the code in its words and use an attached server (research R24).
- The model finds an address in a file, in the output of a command or in a server's answer (T143): it is
  refused, because the model could have written it there. The model can search for the page, read one that
  links to it, or ask; the owner's message that names it, also one sent while the Run works, opens it.
- A search engine repeats the words that it was asked (T143): an address among them counts only where the
  results name it behind them.
- An MCP server does not answer: the call ends at the server's own time limit, and at once when the owner
  cancels the Run, which waits for nothing else then.
- What comes back is longer than an output may be (T141): head and tail are kept and the line between them
  says how much is missing. No file holds the rest; a page has further parts to read.
- The owner declares a function of their own whose arguments look like such a call: it is handed to the
  owner's client as before, and the call that the client answers stays the client's (T141).
- An Assistant with the coding tool and deep research: the Run is the supervisor of workers that are no coding
  Runs. What they search for and open is neither shown nor asked about, in approve mode either, and their reports
  carry no mark (research E88; contracts/coding-tools.md, section 13). An owner who wants what User Story 13
  promises leaves deep research off; whether the pair is to be refused is open.
- A repository with submodules or Git LFS files (phase 2c): the git proxy serves the bound
  repository only, so a submodule elsewhere is fetched through the egress proxy when network is on
  and the submodule is public, and LFS objects are not fetched; their pointer files stay.
- A sandbox service from before sandbox billing, on a platform where billing is on: Core admits no coding call
  from it, because it would run sessions that nothing holds or bills (FR-115).
- A billing service that holds less time than the sandbox's lifetime: the session closes at the end of the
  hold, and the next call opens a new session with a new hold (FR-115, FR-116).

## Requirements *(mandatory)*

### Functional Requirements

Phase 1 (the route):

- **FR-001** (route): Core MUST offer `POST /v1/chat/completions`, `GET /v1/models` and
  `GET /v1/models/{model}` behind a switch that is off by default; when it is off the routes do not
  exist; when it is on and the managed path is off, completions answer 503 and the list is empty.
  Contract: contracts/chat-completions.md.
- **FR-002** (key): The two route groups MUST accept the key as `Authorization: Bearer` or
  `X-API-Key`, verified by the one key check that exists (hash, expiry, erasure fence); a key sent in
  both headers MUST be the same; every other route MUST ignore a bearer as it does today; every
  refusal MUST use one fixed text. Proposed invariant: INV-IAM-10.
- **FR-003** (models): With its default source the route MUST serve the managed models that are
  public (or commissioned for the owner) and nothing else (FR-035 adds the sources of self-hosted
  deployments); it MUST refuse provider credentials in a request; an unknown, private or
  unavailable model MUST be `model_not_found`. Proposed invariant: INV-INF-08.
- **FR-004** (billing): Each completion of a managed model MUST be exactly one accounted attempt of
  the key's owner through the managed transport that exists (claim, admission, dispatch,
  finalisation, settlement or rejection); nothing is dispatched without admission, and success
  (`[DONE]` or the body) is sent only after settlement; a client that leaves MUST NOT cut the call
  short (decided on 2026-12-18). Proposed invariant: INV-INF-09; catalogued with INV-INF-14.
- **FR-005** (stateless): The route MUST create no Thread, Message, Run or Action, MUST execute no
  tool (tool calls are returned), and MUST store and log no text of the request or the reply.
  Proposed invariant: INV-INF-10.
- **FR-006** (request contract): The route MUST refuse unknown parameters and parameters it cannot
  honour, with 400 naming the parameter; it MUST join text parts and refuse other parts for models
  without vision; it MAY accept sampling controls that the managed transport does not apply, and
  then MUST name them in a response header. Proposed invariant: INV-INF-11.
- **FR-007** (errors): Every refusal and failure MUST be an OpenAI error object with a fixed text;
  insufficient credit MUST be 402 `insufficient_quota`; no provider text, internal detail or key
  MUST reach the caller. Proposed invariant: INV-INF-11.
- **FR-008** (limits): Body size, message count, tool count, completion budget (at most the model's
  cap), what Core itself sends a managed vision model at most and a per-owner number of completions in
  flight MUST be checked before the attempt is claimed. Proposed invariant: INV-INF-12.
- **FR-009** (catalogue): The managed model registry MUST state each model's context window from the
  capability data that the maintainer provides or, until that data gives it, from the provider's
  published documentation, a rounded figure as its lower bound, or from a live check of the
  provider's endpoint; the model list MUST show the window and the completion cap, and a model
  whose window none of these gives is listed without it (research.md, M8, O18 and O22).
- **FR-050** (the Responses API; tasks T048, built on 2026-12-19): Core MUST offer
  `POST /v1/responses` behind the route's switch and key, as the same completion as Chat
  Completions (FR-002 to FR-008 hold for it): it MUST check the request whole before anything is
  spent, send the caller's items to the model in their order, keep each function call's id, name
  and namespace, send an output only when it answers a call of the model's closest preceding turn,
  and end with `response.completed` or `response.incomplete` (or the body) only after settlement;
  it MUST refuse stored state (`previous_response_id`, `conversation`, `prompt`, `background`,
  stored items) by name and store nothing whatever `store` says; it MUST refuse every hosted tool
  but web search, which it MAY accept without offering it to the model, and MUST then name it in
  the response header with every other field it accepts and does not apply. Contract:
  contracts/responses-api.md. Invariant: INV-INF-15.
- **FR-051** (the Anthropic Messages API; tasks T076, built on 2026-12-20): Core MUST offer
  `POST /anthropic/v1/messages` behind a switch of its own and the route's key, as the same
  completion as Chat Completions (FR-002 to FR-008 hold for it), and MUST NOT serve it at Core's
  own `POST /v1/messages`: it MUST check the request whole before anything is spent, send the
  system text and the caller's messages to the model in their order, keep each call's id, send a
  tool result only when it answers a call of the closest preceding assistant message, return each
  call whole with the input the model wrote, show reasoning only when thinking is asked for and
  not hidden, and end with `message_delta` and `message_stop` (or the body) only after
  settlement; it MUST refuse by name what only Anthropic's service does (a code container, an MCP
  connector, a thread, fallbacks, server tools, stored files, structured output) and a tool
  reference, MUST NOT offer a deferred tool, and MUST name in the response header every field it
  accepts and does not apply, an effort that the model cannot take among them. Contract:
  contracts/anthropic-messages.md. Invariant: INV-INF-16.

Phase 2 (coding tools):

- **FR-010** (activation): Coding tools MUST be offered and executed only for an Agent Mode Run whose
  snapshot declares the coding tool with an explicit mode; no request switches them on or widens the
  mode; Runs without the declaration are unchanged. A coding Run MAY use any model of the Run path
  that has a tool loop: a managed model (billed from the owner's credit) or a provider's model with
  the owner's own key, and on a self-hosted Core its own models; a request that drives a coding Run
  with a chat-only route MUST be refused with a fixed text (research D36). An Assistant MUST NOT
  have the coding tool together with deep research: its routes refuse the pair in fixed words, and
  no Run starts with it (tasks T171, research D138). Proposed invariant: INV-COD-01.
- **FR-011** (isolation): Every coding command and file operation MUST execute in a session sandbox
  of the runtime that separates tenants and hides the host (gVisor), with no network other than the
  egress path of FR-024, no platform credential and bounded resources; a session that cannot start
  MUST refuse the call; the legacy shell path MUST NOT be used. Proposed invariant: INV-COD-02.
- **FR-012** (confinement): File operations MUST act only under the workspace's mount path, resolved
  inside the guest; the host MUST NOT open a path that the guest controls (import, edit, search and
  diff run in the guest); the baseline and the undo history MUST be invisible to the guest or
  read-only for it. Proposed invariant: INV-COD-03.
- **FR-013** (workspace ownership): A workspace MUST belong to its thread's owner; only a Run of that
  owner on that thread may use it; its routes MUST answer a foreign thread like a missing one; it
  MUST be deleted at the end of its retention, by its owner, with its thread, and by the owner's
  erasure. Proposed invariant: INV-COD-04.
- **FR-014** (session and attempt): A workspace MUST have at most one live session; a session MUST
  belong to one attempt of one Run; a call MUST be admitted only while its attempt is the Run's
  current attempt, checked under the Run's row lock; the session MUST close when the attempt ends,
  is superseded or is cancelled, and on idle and lifetime limits. Proposed invariants: INV-COD-05,
  PI-16.
- **FR-015** (bounds): Every shell call MUST return within its timeout; output to the model MUST be
  capped (head and tail with a marker); a session MUST be bounded in time, CPU time, memory,
  processes, files and disk. Proposed invariant: INV-COD-06.
- **FR-016** (no replay, atomic edits): A call whose outcome is unknown when its worker is lost MUST
  NOT be executed again; only a call that the sandbox cannot answer MUST be told so, and a look at an
  empty file or folder says that there is nothing; each editor change MUST be atomic and undoable once.
  Proposed invariant: INV-COD-07.
- **FR-017** (edit semantics): `str_replace` MUST act only when its text occurs exactly once;
  `create` MUST NOT overwrite; `insert` MUST name a line that exists; every refusal MUST use a fixed
  text. Proposed invariant: INV-COD-08.
- **FR-018** (modes): Plan mode MUST mount the workspace read-only and offer only read operations;
  build mode offers all, and approve mode offers build mode's (FR-052); the mode MUST be the Run's
  snapshot. Proposed invariant: INV-COD-09.
- **FR-052** (approve mode; tasks T045, built on 2026-12-20): In approve mode each coding call but a
  view MUST run only after the owner of its Run approves it: until then the Run MUST wait for its
  client, the owner's stream MUST show all that the call would do (never stored), and Core's
  admission MUST refuse the call. A call that is too long to be shown whole MUST NOT be asked about or run,
  and the model MUST be told so (T157). An approved command MUST run only in the shell for which it was
  written: when the session has ended meanwhile, or a new shell has taken its place and no answer has said so, it
  and the commands behind it in the same reply MUST NOT run, and the model MUST be told how the shell stands
  (T158, T183). Only the Run's owner MUST be able to decide,
  once, while the call waits, and the decision MUST be recorded in the Run's ledger without the call's content. The
  wait MUST be bounded by the operator's setting and MUST stop when the Run ends; a call that is
  declined or not decided in time MUST NOT run, and the model MUST be told so in a fixed text.
  Coding calls MUST NOT be handed to a client's tool runner, and an owner MUST NOT write them
  through the Action routes. Contract: contracts/coding-tools.md, section 7. Invariant:
  INV-COD-27.
- **FR-053** (steering; tasks T079, built on 2026-12-20): The owner of a coding Run that has not
  ended MUST be able to send it messages while it works, and nobody else: another tenant MUST be
  told what a missing Run tells, and an owner under erasure MUST send nothing. Waiting messages
  MUST be bounded in number, size and time, and MUST be removed by the owner's erasure. The Run
  MUST take them in only at a turn boundary, after every tool result of the turn and before the
  next model call, as `user` messages of its thread in the order sent, written with the ledger's
  record of them (never their text) by the attempt that holds the Run; a superseded attempt MUST
  write none, and a Run that has ended MUST take none in. The owner's stream MUST say which
  messages a boundary took in and which the Run did not take in before it ended. A message that a
  Run took in MUST NOT become the task or the Run's own request to the condensation. Contract:
  contracts/coding-tools.md, section 8. Invariant: PI-20.
- **FR-019** (record): Every coding call MUST be an Action of the Run, recorded by the harness with
  tool, operation, outcome, exit code, sizes and durations, and never the command, a path, file
  content or output. Proposed invariant: INV-COD-10.
- **FR-020** (cut-off calls): A tool call in a reply that ended because of its completion budget
  MUST NOT be executed; the model MUST get a fixed text. Proposed invariant: INV-COD-11. Phase 2a
  failed the Run instead on a stream with strict native tool calls; since tasks T055 the fixed
  text reaches the model on every worker (research E42, D74 and E52). A second reply in a row that is of no
  use ends the Run (FR-065). A reply that was cut off before it called a tool is FR-069's.
- **FR-021** (completion budget): A coding Run whose Assistant leaves its maximum on Auto MUST ask for
  the model's completion cap. No invariant: a test of the request options (tasks.md).
- **FR-064** (what the model writes beside a call; tasks T108, built on 2026-12-23): The words that a
  coding Run's model writes in a turn that calls a tool MUST be stored with that turn's calls and
  MUST go back to the model with them in every later context, a masked one too, and into a summary.
  The stored content of the message MUST stay the calls alone, and only words that the engine stored
  for a Run may count as the model's. Contract: contracts/context-condensation.md, section 2.
  Invariant: INV-COD-35.
- **FR-065** (a call to the model that fails; tasks T109, built on 2026-12-23, on every worker since
  T116, and with the limits below since T149): A coding Run whose
  model call failed for a reason that may be gone at the next call (the provider or the billing
  service was away or busy, the answer broke off or is no whole turn) MUST ask again with the same
  context, each try a turn of the budget and,
  on a managed model, an accounted attempt of its own; nothing of the broken answer may be stored or
  executed, and the
  owner's cancel MUST end the wait. While nothing of an answer has come it MUST ask at most three times
  more in a row, after a growing wait. Whoever pays for the Run MUST NOT pay for more than one further
  reply in a row: after an answer that had begun the Run MUST ask for one more, MUST count it together with
  the replies that are of no use for another reason (cut off, FR-020 and FR-069; with a call that cannot be
  read, FR-084; empty, PI-13), whatever
  failed in between, and MUST fail when that one is of no use either. A Run that has no try left, or no step, MUST
  say what its last call met: a reply that did not arrive whole or was held back, a model's service that did not
  answer, or a fault of the platform's own billing service (T164). A refusal MUST
  end the Run at once. This holds whoever serves the
  model. Contract:
  contracts/coding-tools.md, section 6. Invariant: INV-COD-36.
- **FR-066** (the platform's own share of a step; tasks T111, built on 2026-12-23): Between a tool's
  result and its next call to the model a coding Run MUST wait for nothing but its own writes, and
  what every call needs alike (the certificate authorities, the hash of the service's own key) MUST be
  made once in a process. The context of each call MUST begin with all that the call before it was
  sent, until the context is condensed, so that a prompt cache can serve it (up to the newest result at
  first, the whole of it since tasks T114). Contract: contracts/context-condensation.md, section 2.
  Invariants: INV-COD-37 and, for the key, INV-IAM-12 ([002](../002-identity-access/spec.md)).
- **FR-067** (the steps of a task; tasks T112, built on 2026-12-23): A coding Run's model MUST be told
  how many steps its task has and that a reply without a tool call ends it, and from the middle of the
  budget on how many are left. The budget MUST be the number of turns that the Assistant's owner
  allowed, when they allowed more than one, and never more than what the platform gives a Run; for a coding
  Run that is 500, which it also gets when its owner allowed no more than one (task T214). At the last
  step the model MUST be asked for a reply, and a call that comes there all the same MUST NOT be run. What a
  call is told of the steps that are left MUST stay in the Run's later calls at the result that first
  showed it (since tasks T114; before, the next call took it back), MUST be told to no later Run of the
  thread, and MUST NOT be stored as text or sent to a client. Contract: contracts/coding-tools.md,
  sections 2 and 6. Invariant: INV-COD-38.
- **FR-068** (what a prompt cache can serve; tasks T114, built on 2026-12-23): What any Run sends its
  model MUST grow at its end, with one clock for all the calls of the Run, so that a host that keeps
  prompts can serve a call from the one before it; where the host is one that does, a history that no
  longer fits MUST be cut in steps instead of at every call. No owner may be served, or learn from the
  counts, what another owner's request left in a cache that all of them share. What a host read from its
  cache and what it wrote there MUST be recorded, settled and shown to the caller as such. The
  documents MUST say for which of the managed models this saves money and for which it does not. Contract:
  [prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md) of 007. Invariants:
  INV-RUN-08 ([005](../005-run-execution/spec.md)), INV-CNV-10 ([003](../003-conversation/spec.md)) and
  INV-INF-18 ([007](../007-inference-accounting/spec.md)), beside INV-COD-37 and INV-COD-38.
- **FR-069** (a reply that was cut off; tasks T116, built on 2026-12-23): A reply without a tool call that
  ended because of its completion budget MUST NOT end a coding Run, on any worker, nor may anything of it
  be stored. The model MUST be asked again, as a turn of the budget and at most once in a row (FR-065, since
  T149; before, three times), and MUST be told that its reply was cut off and to work in smaller steps.
  What it is told MUST stand behind everything that the cut-off call was sent and stay there in the Run's
  later calls, MUST NOT be stored as text and MUST be told to no later Run of the thread. With no try left
  the Run MUST fail in words that name the limit. The platform's own model servers and their clients MUST
  say how a reply ended. A summary that was cut off or broke off MUST NOT be used. Contracts:
  contracts/coding-tools.md, section 6, and contracts/context-condensation.md, sections 2 and 4.
  Invariant: INV-COD-39.
- **FR-070** (whose end an answer tells; tasks T117, built on 2026-12-23): The exit code, the time and the
  folder in an answer of the terminal MUST be those of the command that the answer names, whatever came
  before it. A command that outlived its call MUST run to its end and MUST NOT hold up another one once it
  has ended, and the model MUST be told how it ended with its next call of the terminal. A command that was
  not run MUST be refused in words that say so, a `timeout` that the model gives MUST be the time that its
  command gets, and a shell that ended MUST be told. Contract: contracts/coding-tools.md, section 3.
  Invariant: INV-COD-40.
- **FR-071** (what happens before a Run ends; tasks T118 to T120, built on 2026-12-23; restated by T228 and T233):
  Before a coding Run in build or approve mode that may have changed its workspace ends, the platform MUST look at
  what was changed, running nothing of the project, and MUST have the change read once where FR-107 says so. It MUST
  NOT run the project's tests and MUST NOT say below a reply whether the work was tested. A Run that changed nothing
  itself MUST be looked at when an earlier Run of the thread since the last completed one made a call that can
  change the workspace. A look that fails MUST be tried once more, and a second failure MUST NOT keep the Run from
  ending. A command that still runs MUST go on running. In plan mode and for an explorer a Run MUST end as before,
  and no other Agent Mode Run is held to this. Contract: contracts/work-check.md. Invariant: INV-COD-41.
- **FR-072** (what the look compares with; tasks T118, built on 2026-12-23; restated by T233): The look MUST compare
  the workspace with the state that was there before the open work: the one that the first Run of the thread since
  the last completed one found before its first call, or else the one that this Run found, as far as what its files
  held was kept within bounds, else the starting state. It MUST NOT leave anything in the workspace or change the
  starting state, and what it says MUST be typed facts within bounds, of which the Run's records keep no file's name
  and no content. Contract: contracts/work-check.md. Invariant: INV-COD-42.
- **FR-073** (the model tests its change; tasks T118, T119, built on 2026-12-23; restated by T228 and T233): The
  model of a Run that may change its workspace MUST be told before it starts that nobody else runs the tests: to add
  or extend a test that fails without its change and passes with it, where a test can show it; to run the tests near
  its change itself; to repair what its change broke; to say what it ran and how it ended; to say why where it adds
  no test; and to change an existing test, or what it runs with, only where the task itself asks for something that
  the test forbids, saying why. The command that the Assistant's owner named (`test_command`) MUST be part of what
  it is told. Contract: contracts/coding-tools.md, section 6. Invariant: INV-COD-43.
- **FR-074** (work from the code; tasks T121, built on 2026-12-23): The instructions of a Run that may change its
  workspace MUST ask for a small change early, a short list of what must be true with a test for each point, and
  the near tests while working. Such a Run MUST be told when many steps have shown no change of a file, in a way
  that leaves the start of what the model was sent before as it was. A task that needs no change MUST NOT be
  pushed into one. Contract: contracts/coding-tools.md, sections 2 and 6. Invariant: INV-COD-38.
- **FR-075** (a long output is kept; tasks T125, built on 2026-12-23): When an answer leaves out a part of
  a command's output, the whole of it MUST lie in a file of the session that the answer names and that
  the model can search and view, within bounds that are named in the contract, and the answer MUST say so
  when the file holds the beginning alone. The files MUST NOT lie in the workspace, where a commit could
  take them, nor outlive the session. Contract: contracts/coding-tools.md, section 3. Invariant:
  INV-COD-45.
- **FR-076** (commands in the background; tasks T126, built on 2026-12-23): The model MUST be able to start
  a command beside its work, to wait for it, read its new output, type into it and stop it by its number,
  and a command that still runs when the next one comes MUST go on beside that one instead of refusing
  it; where the next one waited for its owner's yes, the model MUST first be told of the new shell (FR-052,
  T183). The end of each MUST be told once, with its own exit code, with the next answer of either tool, and
  every answer of the terminal MUST name those that run, both by number and by command (T153, T159), with how to
  wait for one and how to stop it in the answer that gives it its number. At most four may run in a session, all of
  them within the session's own bounds (the one more that T184 allowed for the platform's own check went with that
  check, T233), and none MUST outlive it; a session that has taken another one's place
  MUST say so. In approve mode each of these calls MUST wait for the owner like any other. Contract:
  contracts/coding-tools.md, sections 2, 3 and 7. Invariant: INV-COD-46.
- **FR-077** (what a call is for; tasks T127 and T129, built on 2026-12-23): Each tool MUST ask the model
  for a few words on what a call is for, before the call's other fields. A call without them MUST run as
  any other. A client MUST be given them beside what the call does and MUST NOT show them in its place;
  above all, an owner who is asked for a yes MUST be shown everything that the call would run: every line of
  it, and by name what nobody would see in it (T157). No record
  of the platform's may hold them but the call itself in the thread. Contracts: contracts/coding-tools.md,
  sections 2 and 7; contracts/clients-and-self-hosting.md, sections 3, 5 and 6. Invariant: INV-COD-47.
- **FR-078** (what the repository tells agents; tasks T128, built on 2026-12-23): A coding Run's model MUST
  be told the `AGENTS.md` at the top of its workspace, else the `CLAUDE.md`, as the repository's words:
  read in the guest, without what a reader of the page cannot see, bounded by the operator's setting,
  which may switch it off, once for each text that is new to the thread, and kept in the context when it
  is condensed. The text MUST NOT change what the Run may do or how its work is checked, MUST NOT pass
  for the user's words, and MUST NOT appear in a frame, an event or a log. Contract:
  contracts/coding-tools.md, section 12. Invariant: INV-COD-48.
- **FR-081** (calls outside the session; tasks T141 and T144, built on 2026-12-23): The platform's web tools and
  the tools of MCP servers, which a coding Run's Assistant has only when its owner switched them on, MUST go
  the way of the Run's commands: shown before they are made with all that they ask, then with what came back
  and how they ended; recorded by their operation and facts alone; and, in approve mode, held until the owner
  says yes wherever something leaves the platform. A call to an MCP server MUST wait in plan mode too. A
  client MUST show an owner who is asked all that a yes would send. The same tools in a Run without the
  coding tool MUST stay as they are. One of these servers can be AWS's, which reads the owner's own AWS
  account with a role that they made ([009](../009-tool-integration/spec.md), FR-022); its calls go the
  same way. Contracts: contracts/coding-tools.md, section 13;
  contracts/clients-and-self-hosting.md, sections 3, 5 and 6. Invariant: INV-COD-50.
- **FR-082** (others' words; task T142, built on 2026-12-23): What such a call brought, a failure too, MUST reach
  the model as others' words that give no orders, between marks that the text cannot write itself, in every
  later call and Run of the thread, and a summary MUST be told whose words they are. No client may write what
  the engine keeps beside them. The documents MUST say what the marks cannot do. Contracts:
  contracts/coding-tools.md, section 13; contracts/context-condensation.md, section 5. Invariant: INV-COD-49.
- **FR-083** (addresses; task T143, built on 2026-12-23): A coding Run MUST open a web page only at an address
  that its instructions, its owner, a web search or a page that was read there named, and as it was written
  there. An address that the model could have made another source say MUST NOT count. Contract:
  contracts/coding-tools.md, section 13. Invariant: INV-COD-51.
- **FR-084** (a call that cannot be read; tasks T150 and T156, built on 2026-12-23): A tool call that a coding
  Run's model began and that Core cannot read MUST NOT be lost without a word, on any worker: one whose JSON is
  broken, one that was never closed, one in the form of the model's family that is not whole or not well-formed
  (FR-031 of [005](../005-run-execution/spec.md)), one with which the reply ends where Core reads no call, bare behind
  words or in a block of code, and one that stands in the words of a model whose calls come as data alone.
  Nothing of such a reply may be stored, none of its calls may be run, and it MUST NOT end the Run. The model
  MUST be asked again within the limit of FR-065 and MUST be told that a call could not be read and how to
  write one, as FR-069 says of such a message. With no try left the Run MUST fail in words that say so. A
  reply that names the tags of a call, or that shows one and goes on, MUST be taken as it is. Contract:
  contracts/coding-tools.md, section 6. Invariant: INV-COD-39.
- **FR-079** (reads of one reply; tasks T122, built on 2026-12-23): Neighbouring calls of one reply that Core
  proves to only read MUST run at the same time, within a bound that the operator sets; every other call MUST run
  alone and in its place. Results, frames, records and the state of the shell MUST be those of the same calls one
  after another, and the model MUST be told that it may send such calls together. A command that still runs MUST
  neither hold them up nor cost the session (T159). Contract: contracts/coding-tools.md, section 11. Invariant:
  INV-COD-44.
- **FR-080** (runtimes for the tests; tasks T120, built on 2026-12-23): The `standard` environment MUST run the
  tests of a Python and of a JavaScript project without a download. In a session of every environment whose root
  has a hosts file, a program MUST reach under the name `localhost` what another program of the session serves
  (T151). Contract: contracts/workspace-session.md, section 5. Invariants: INV-COD-43, INV-COD-02.
- **FR-022** (results): The owner MUST be able to export the workspace as a diff against its
  baseline or as an archive, stored as a file of the owner through the Files service. A diff MUST
  leave out the new files that the workspace's `.gitignore` files leave out, and MUST show every
  change to what the workspace began with (research D135). Covered by
  INV-COD-03 and INV-COD-04. As built in phase 2a, a diff is stored as
  `workspace-<thread id>.diff.txt`, because the Files service takes no `.diff` (research E40). As
  built in phases 2a and 2b the platform holds no git credential and pushes nothing; from phase 2c
  a session pushes only as FR-039 to FR-046 allow (research D49, which supersedes D18).

Phase 2b (network for sessions; contract: contracts/egress-and-abuse.md):

- **FR-023** (level): A session MUST have no network unless its Run's snapshot declares the
  allow-list level, the operator's switch is on and the owner is permitted; nothing during a Run
  (the model, a tool call, a file, a request) changes the level or the list. Proposed invariant:
  INV-COD-14.
- **FR-024** (path): A session's only path out MUST be the platform's egress proxy, through a socket
  made for that session; the guest MUST have no network interface but loopback and no resolver of
  its own; when the proxy is stopped, the session MUST have no network at all. Proposed invariant:
  INV-COD-14. As built since T059, only Core opens that socket, for exactly the host list of the
  call's admission, on a control socket that the sandbox's container cannot reach; the sandbox
  service mounts the socket that the admission names and never opens one (research D76).
- **FR-025** (destinations): The proxy MUST forward a request only to a host name on the session's
  list (the operator's default list less its deny list, plus the hosts of the operator's private
  origins less its deny list, plus at most 20 exact names of the owner), checked before the name is
  resolved; never to an IP literal; over HTTPS on port 443 only; and only when every address of the
  name passes principle VI's policy, pinned for the session. For a host of the operator's private
  origins that policy is the operator's allow-list for that exact origin, its networks inside the
  private and shared ranges, and the operator's own CA may vouch for that host and no other (T058).
  Proposed invariant: INV-COD-15.
- **FR-026** (downloads only, no credential from the guest; restated with tasks T131 on 2026-12-23):
  The proxy MUST allow only `GET` and `HEAD` without a body and git's fetch, whose `POST` it MUST
  forward only to a repository that its host offered to the same session in answer to git's own
  question, and only when its path, its type and its body, at most 1 MiB and read before anything is
  sent, are those of a fetch; it MUST refuse a push, any other method or body, a protocol upgrade, a
  `Host` or an address that differs from the tunnel's and a credential of the guest's, in a header or in the
  query; it MUST ask all of this of the path and the query in the form in which it sends them (T160); it MUST send on, of the guest's other headers, only those that a download uses, named in the
  contract, `User-Agent` and `Range` as FR-120 says; it MUST add no credential
  of its own, and since T047 only the owner's, for the tunnel's own host, under FR-057. A push leaves
  a session only through the git proxy of phase 2c (FR-042). Contract:
  contracts/egress-and-abuse.md, section 3. Invariant: INV-COD-16.
- **FR-027** (bounds and record): A session's requests per minute, open connections, bytes each way
  and time per request MUST be bounded by default; every proxied request MUST be logged with its
  session, owner hash, host, method, status and sizes, and never a path, query, header value or
  body; the session's closing event MUST hold its totals and its CPU seconds; the operator MUST be
  able to withdraw network from one owner and from every session at once. Proposed invariant:
  INV-COD-17.

Phase 2c (pushes from sessions; contract: contracts/git-push.md; proposed and built on
2026-12-19):

- **FR-039** (link): An owner MUST be able to link one GitHub account, proved by GitHub's own
  sign-in for the operator's app and completed only in a request of the same owner with a state
  issued to that owner, used once and unexpired, and with that state's PKCE verifier; Core MUST keep
  the account's id and login and no token of the user. Proposed invariant: INV-COD-22.
- **FR-040** (repository): An owner MUST be able to create a thread's workspace from a repository
  that their linked account can read and on which the operator's app is installed, cloned in a
  sandbox; the workspace MUST be bound to that repository and to one branch that the platform names
  (the operator's prefix and the owner's name for it) and that is not the repository's default
  branch; only the owner, through Core, binds or rebinds, and a binding MUST be deleted with its
  workspace. Proposed invariant: INV-COD-22.
- **FR-041** (level): A session MUST reach its repository with a credential only when its Run's
  snapshot declares `git` `fetch` or `push` (either in build mode only), the operator's switch is on
  and the owner is permitted; nothing during a Run changes the level, and a live session whose
  level, link or binding changed MUST close before its next call. Proposed invariant: INV-COD-19.
- **FR-042** (path): A session's git traffic with a credential MUST go only through the platform's
  git proxy, by a socket that Core opened for that session and that is mounted alone; no credential
  MUST reach the guest, the sandbox service or the admission answer. Proposed invariant:
  INV-COD-19.
- **FR-043** (what is forwarded): The git proxy MUST forward only git's smart HTTP protocol for the
  session's bound repository to the operator's git host, add the credential itself, refuse a
  credential from the guest, another repository, path or host, Git LFS and the host's API, follow
  no redirect, and pass every request through principle VI's policy. Proposed invariant:
  INV-COD-20.
- **FR-044** (refs): A push MUST be forwarded only when it holds one command that creates or
  fast-forwards the session's own branch, proved from the pushed pack (and from the host's answer
  where the pack's chain of parents leaves it) before any of the push reaches the host; deletions,
  tags, other refs, forced or unproved updates, `shallow` lines, push options and signed pushes MUST
  be refused with a reason that git prints. Proposed invariant: INV-COD-21.
- **FR-045** (credential): The credential MUST be an installation token of the operator's app,
  minted by Core for one session or clone, narrowed to the bound repository and to reading or
  writing its contents, valid for at most an hour, minted after the linked account's access is
  checked, handed only to the git proxy, never stored or logged, replaced within 30 minutes and
  revoked when its session closes, when the owner's link is replaced or deleted and when the owner's
  erasure begins (FR-119); the app's key MUST stay in Core's API. Invariant: INV-COD-23.
- **FR-046** (bounds and record): A session's git requests, connections, bytes, push size, pushes
  and time per request MUST be bounded by default; each git request MUST be logged without a path,
  a repository's or branch's name or a token; each push MUST be a `coding_push_finished` event of
  the call's attempt and an entry of the call's `coding_result` frame; the operator MUST be able to
  withdraw git from one owner and from every session at once. Proposed invariant: INV-COD-24.
- **FR-048** (pull requests; tasks T074, built on 2026-12-19): An owner MUST be able to ask Core to
  open a pull request on GitHub from their workspace's branch into another branch of the repository
  (its default branch when none is named), only when git is on and the owner permitted, the
  workspace is bound, the owner's account is linked and may write to the repository, and the app is
  installed on it; its head MUST always be the binding's branch; Core MUST mint its token for that
  request alone, after those checks, narrowed to the repository, to writing pull requests and to
  reading the contents (GitHub opens none in a private repository for a token that cannot read the
  two branches, GAP-79), revoke it before answering and never hand it to the git proxy or a session;
  an open pull request from that branch into that base MUST be answered instead of a second one;
  GitHub's answer MUST be used only when it names that repository's pull request from that branch
  into that base. A session still reaches no API of the host's (FR-043). Invariant: INV-COD-25.
- **FR-049** (the operator's git host; tasks T072, built on 2026-12-19): The deployment's git host
  MUST be the one that the operator names in one setting, read by Core's API and the git proxy:
  github.com when none is named, a GHE.com subdomain or a GitHub Enterprise Server, each reached
  at its own addresses only; a server MAY lie on the operator's network only at addresses inside
  the networks that the operator listed for it, which the git proxy alone lets through, and the
  operator's CA MUST be trusted for that server alone, beside the public roots; a setting that is
  not valid MUST turn git off and stop the git proxy. A link and a binding MUST count only on the
  host they were made on, a repository on another host MUST be refused, and an owner's deletion of
  their link MUST remove their links on every host. GitLab and Bitbucket are not served (M20).
  Invariant: INV-COD-26.

Phase 3 (condensation):

- **FR-028** (what stays): The context of every model call of a coding Run MUST keep the system
  message, the thread's first user message, the Run's own request and every tool exchange whole, and
  MUST fit both the model's window and what Core itself sends the model at once (task T139). Results
  that are more than the model can be sent at once MUST be shown to it shorter, in the same way in every
  call, with a line that says what is missing and where it is, and MUST NOT end the Run or a later Run of
  the thread (task T154); the thread MUST keep every stored message unchanged. Invariant: INV-COD-12
  (catalogued with phase 3; restated by task T154).
- **FR-029** (trust and cost): A summary MUST be used only if an engine ledger event records its
  message and digest; each summary call MUST be an accounted attempt of the Run's owner, MUST be possible
  on every managed model, and MUST NOT be repeated at every step, neither when it fails nor when the task
  takes most of the context: the next one MUST wait until as much has come as a summary makes room for, or a
  third of it where nothing else makes room; one that was paid for and is of no use MUST count as a reply of
  no use (FR-065); when nothing fits, the Run MUST end with a fixed text and `context_exhausted`. Invariant:
  INV-COD-13 (catalogued with phase 3; restated by tasks T134 and T155).
- **FR-030** (ordinary Runs): Runs without the coding tool MUST keep the legacy truncation until the
  maintainer decides otherwise (M11); its faults are the proposed gap PG-01, catalogued with phase
  3 as the open gap GAP-53 of `runs` (PI-19), encoded as a strict expected failure.

Phase 4 (evaluation):

- **FR-031** (comparison): The evaluation MUST follow contracts/evaluation-protocol.md: fixed
  instance lists, the same model and budgets for both arms, official grading, and a report of
  resolve rates, tokens and cost per resolved task. No invariant: it is a measurement, not a rule of
  the platform.

Every phase:

- **FR-032** (executable rules): The change that builds a phase MUST catalogue that phase's proposed
  invariants with tests and required mutants, update the specs of the contexts it touches (002, 007,
  009, 011, 012, 013, 014 and this one), and, for each pull request of phase 2 (2a, 2b and 2c),
  amend the constitution as proposed in plan.md, all in one pull request (the constitution's
  governance).
- **FR-054** (safe to repeat; tasks T082, built on 2026-12-20): Every coding call and client step
  that reaches outside the sandbox MUST be safe to repeat after a crash or a retry: a repeat MUST
  NOT make a second outside effect, and what the model, the owner and the ledger are told MUST NOT
  contradict what happened. A push MUST reach the host once; a push without a whole answer MUST be
  recorded as failed with its result unknown, and git MUST be told that it may have landed; a
  request to open a pull request MUST answer the open one, also after another request opened it or
  the host's answer was lost; and the CLI and its ACP mode MUST settle an apply to the user's
  checkout that a crash cut short before they apply another diff. Invariants: INV-COD-21,
  INV-COD-24 and INV-COD-25 (restated); the SDK's tests prove the clients' part.
- **FR-055** (Runs that keep running; tasks T080, built on 2026-12-20): The owner of a coding Run
  MUST be able to ask, when they stream it, that the Run go on when its stream closes; Core MUST
  refuse the request for any other Run and for a Run that is not streamed, and every other Run
  MUST still be cancelled when its stream closes. The request MUST be refused while a worker
  executes the Run, when the Run's buffer cannot be opened and, with 429, when the owner keeps as
  many Runs running as a setting allows (another owner's Runs MUST NOT count), and nothing MUST run
  then. The Run
  MUST then run apart from the request that started it, counted as its owner's activity for
  account erasure, and MUST end only at its owner's cancel, its own end or a stop of the process,
  which MUST cancel it. Its frames MUST go to a buffer that belongs to the owner, holds at most 8
  MiB of frames, expires, is replaced by a new stream of the Run and is removed by the owner's
  erasure; a frame that the buffer cannot hold MUST leave a gap that a follower is told of, never
  stop the Run. Only the owner MUST follow the buffer, from any process, after the last frame they
  read; another tenant MUST be told what a missing Run tells. A follower MUST be told how many of
  the frames it asked for are gone, and why a stream that went quiet brings nothing more. The SDK
  MUST follow a lost connection again, and the CLI and its ACP mode MUST cancel the Run themselves
  when their user stops it. Contract: contracts/coding-tools.md, section 9. Invariant: PI-21.
- **FR-056** (explorer sub-runs; tasks T081, built on 2026-12-20): An Assistant MUST be able to
  declare explorers in the coding tool (`explore`, a boolean), which the Assistant's routes MUST
  refuse where the operator's number of explorers is 0 and beside a function named explore. A Run
  whose own snapshot declares them MUST be offered `explore`, whose tasks are 1 to the operator's
  number (at most 8) of texts of at most 4000 characters, and no other Run MUST be; another Run's
  function of that name MUST stay its Assistant's own. Each task of a call MUST become an explorer:
  a Run of the same owner with the Run's model, bound to the Run and its call by metadata that only
  the engine writes, with an Assistant that declares the coding tool in plan mode with the Run's
  environment, run through Core's own completions route with the owner's key and the Run's provider
  credential (a managed model forwarding none), so that it is admitted, billed and recorded like any
  other Run; the explorers MUST run in parallel, each for at most the operator's time. Core MUST
  admit an explorer's call only while the Run is in progress and the call is open, in plan mode with
  no network and no git, on the Run's workspace in a read-only session of its own that counts under
  the Run in its owner's limit; anything else MUST be refused. The model MUST be told each explorer's
  last report, without its reasoning and cut to its share of a call's output, or how it ended; the
  explorers that still work MUST be cancelled when the call ends or the Run's stream closes, and
  their threads and Assistant MUST be deleted once their Runs have ended, never before. The call
  MUST be one Action that keeps the number of tasks and the explorers' Runs and outcomes, and the
  ledger its outcome and counts; no task MUST be kept, and a report only in the answer. An explore
  call MUST never be handed to a client's tool runner or written by its owner. The SDK MUST map
  `coding_explore` frames to a typed event, and the CLI and its ACP mode MUST offer explorers and show
  what each does. Contract: contracts/coding-tools.md, section 10. Invariant: INV-COD-28; INV-COD-01,
  INV-COD-05, INV-COD-10 and INV-AUT-03 restated.
- **FR-057** (network credentials; tasks T047, built on 2026-12-20): An owner MUST be able to store,
  with their own key, one secret for each exact host name, as a bearer token, as basic credentials
  or as one header of their choosing, up to the operator's number (`CODING_EGRESS_CREDENTIALS`, 0 to
  50, default 0, which is off), to see what they stored and to delete it; no route and no client
  MUST ever return a secret. It MUST be stored encrypted, shown by its host, kind and times only,
  answered to another owner like a missing one, and deleted with the account. An Assistant MUST be
  able to declare the hosts whose requests carry the owner's credential (`credentials`: at most 8
  exact names, only with an allow-list, each on the session's list and none denied), which the
  Assistant's routes MUST refuse otherwise and where the setting is 0; the Run's snapshot MUST carry
  it only when it names a host, and the session's policy MUST name only the hosts that are still on
  the list. Core, and only Core, MUST hand the credentials to the egress proxy with its request to
  open the session's socket, after the admission's transaction, and MUST name no credential and no
  host that has one to the sandbox service. The proxy MUST check each entry again, hold it in
  memory for the session's life only and add exactly one header, the credential's, to a request for
  the tunnel's own host after every check of FR-025 and FR-026 has passed, dropping the session's
  own header of that name; it MUST add none to a refused request, a redirect's next host or another
  name, MUST log that a request carried one and never what it was, and MUST drop a credential at
  once when its owner replaces or deletes it or is erased (FR-119 holds where it could not be told). The
  model MUST be told which hosts carry
  the owner's credential and nothing else about it. The SDK MUST offer the owner's routes, and the
  CLI and its ACP mode MUST declare hosts and credentials, with no secret on a command line.
  Contract: contracts/network-credentials.md. Invariants: INV-COD-29, INV-COD-30; INV-COD-01,
  INV-COD-14 and INV-COD-16 restated; constitution 6.0.0 (principle IX).
- **FR-058** (the cache of anonymous downloads; tasks T083, built on 2026-12-20): The egress proxy
  MUST be able to keep, in its memory alone, the answers of anonymous downloads and give them again
  to the same owner's sessions, up to the size that the operator sets (`CODING_EGRESS_CACHE_MB`,
  whole megabytes from 0 to 4,096, default 0, which keeps nothing, read by the proxy alone); it MUST
  write nothing to a file or a volume. It MUST answer a request from the cache only after every
  check of FR-025 and FR-026 and the session's request, rate and byte bounds, MUST count the answer
  against the session's bytes and refuse it as the download would be refused once they are spent,
  and MUST send to the host a request that is not a `GET`, that is git's question what a repository
  has (FR-026), that carries `Authorization`,
  `Proxy-Authorization`, `Cache-Control`, `Pragma`, `Range` or a conditional header, that has more
  than one `Accept` or `Accept-Encoding` or a target over 2,048 characters, or whose host carries
  the owner's credential in this session or is one of the operator's private origins. It MUST keep
  an answer only when it is a 200 whose host named its lifetime (`s-maxage`, else `max-age`, less
  its `Age`; never guessed), is not marked `no-store`, `no-cache` or `private`, varies by nothing
  but `Accept`, `Accept-Encoding` and `Authorization`, arrived whole and is no larger than the
  smaller of 64 MiB and a quarter of the cache less 1 KiB; MUST give it for no more than an hour,
  whatever its host says, with its `Age` and no cookie; and MUST begin every key with the owner's
  hash, so that no owner is given, or can tell by timing that another's session downloaded, what
  another's session downloaded. One owner's answers MUST fill at most a quarter of the cache, the
  owner's oldest going first and then the least recently used of all; answers that are still
  arriving MUST hold at most the cache's size again; and an owner's erasure MUST drop the owner's
  answers at once. A request that the cache answers MUST be one log line with the outcome `cached`
  and no path, query or header. Contract: contracts/egress-and-abuse.md, section 9. Invariant:
  INV-COD-31; INV-COD-16, INV-COD-17 and INV-COD-30 restated.
- **FR-059** (what a deployment offers; tasks T085, built on 2026-12-21): Core MUST answer
  `GET /v1/coding/capabilities` for the caller alone, with the fields of contracts/capabilities.md
  always present: whether a sandbox service can be reached, the modes and environments a declaration
  may name, whether the network, the credentials, git and explorers are on for the caller's owner
  and the bound of each, how many network credentials the caller holds (counted from their rows,
  never read) and the limits of a session and a workspace. Each switch MUST be the result of the
  rule that refuses the declaration (so the answer never says yes where a declaration is refused,
  nor no where it is accepted) and each number the bound at which that rule refuses; the limits
  MUST be those that the sandbox service reads, by its names and with its defaults. The answer MUST
  hold no secret, no private origin or address of the operator's, nothing of another owner and one
  address only: the installation page of the operator's GitHub App on github.com, and only where git
  is on for the caller. It MUST need a key. The SDK MUST offer it. Contract:
  contracts/capabilities.md. Invariant: INV-COD-32; INV-COD-01, INV-COD-14, INV-COD-19, INV-COD-28
  and INV-COD-29 restated.
- **FR-060** (the sandbox's total of sessions and an owner's workspaces; tasks T087, built on
  2026-12-21): The sandbox service MUST hold at most `CODING_SESSIONS_TOTAL` live sessions at once
  (default 8; explorers' sessions and the ones being opened counted, so that no number of calls at
  once passes it) and an owner at most `CODING_WORKSPACES_PER_OWNER` workspaces (default 10, one for
  each thread; a workspace that its thread replaces, a staging directory and a link are not
  counted). A coding call past the first limit MUST be refused with `The coding sandbox has no room
  for another session now.`, and a call for a thread with no workspace past the second with `This
  account has the most coding workspaces that this deployment allows.`, neither opening anything; a
  creation, an import or a clone past the second limit MUST be refused before anything is
  transferred and again where it lands, and no two creations of one owner may both pass it; the
  sandbox MUST answer 429 and Core MUST give the owner its own words on every route. Contracts:
  contracts/workspace-session.md, sections 2, 3 and 6; contracts/coding-tools.md, section 5.
  Invariant: INV-COD-33; INV-COD-04 and INV-COD-05 restated.
- **FR-061** (erasure and coding Runs; tasks T086, built on 2026-12-21): The quarantine of an account
  that is erased MUST cancel the account's Runs that have not ended and whose own snapshot declares
  the coding tool, through the Run service as the owner's own cancel does, and no other Run, so that
  an erasure does not wait hours for a task that the owner can no longer see. A Run that cannot be
  cancelled, or that ended meanwhile, MUST stop neither the quarantine nor the others, and a failure
  MUST leave a fixed log line only. Erasure MUST still delete nothing until every Run of the account
  has recorded its end, the sandbox has drained and both proxies have confirmed what was taken away
  (FR-119). Invariant: INV-COD-34; PI-02, PI-16 and PI-18 restated.
- **FR-063** (the policy that the platform ships to the billing service; tasks T088, built on
  2026-12-21): The managed bridge policy that `pdavid provision-billing` writes MUST bound each
  managed model's completion at exactly Core's cap for it and its prompt at no less than the model's
  context window, MUST name every public model of the catalogue and no model that Core does not
  know, so that a coding call on Auto is never refused for a ceiling and a call above a cap, which
  Core refuses first, never reaches the billing service. Invariant: INV-INF-17 (accounting; spec
  007, FR-020).

Clients and self-hosted deployments (contract: contracts/clients-and-self-hosting.md):

- **FR-033** (SDK, phase 2a): The SDK MUST offer a method for each workspace route and a helper that
  packs and uploads a local directory, refusing an archive over the workspace limit before it is
  uploaded. No invariant: SDK tests (tasks.md).
- **FR-034** (stream, phase 2a): Core MUST show each coding call in the Run's stream as
  `coding_call`, `coding_output`, `coding_edit` and `coding_result` frames, capped like the model's
  view, only to the Run's owner: in the stream of the request that drives the Run and, for a Run
  that keeps running when its stream closes, in its buffer (FR-055); it MUST NOT store them in a
  table or log them. The SDK MUST map them to typed events. Invariant: INV-COD-18.
- **FR-035** (route sources, phase 1): The route MUST serve only managed models unless the operator
  turns on `local`; then it MUST also serve the open models that the deployment serves itself (base
  models with an active deployment, fine-tuned models to their owner only, and models of its own
  servers that `MODEL_LIMITS` names), each call going only to the deployment's own inference,
  accounted as the Run path accounts such a call (research E35, M17) and never reaching the
  managed billing service. No
  provider key is a source of the route (decided on 2026-12-17, research M15). A fine-tuned model
  MUST be resolved only for its owner on every path. Proposed invariants: INV-INF-13, INV-TRN-03.
- **FR-036** (model limits, phase 1): A model outside the managed registry MUST take its context
  window from its deployment's record when it has one, else from the operator's map
  (`MODEL_LIMITS`), and its completion cap from that map, else 4,096; the route, the completion
  budget of coding Runs and condensation all use them. No invariant: a configuration test
  (tasks.md).
- **FR-037** (self-host stack, phases 2a and 2b): The self-host stack MUST carry the coding agent:
  its settings in the env example with network off, the egress proxy on a network of its own with
  the sessions' socket volume, and CA files that the launcher creates once. No invariant: the
  platform package's tests (tasks.md).
- **FR-038** (CLI and editors, built on 2026-12-19): A reference CLI MUST apply an exported diff to
  the local checkout only after the user confirms, and MUST never commit or push; its Agent Client
  Protocol mode, the step after it for editors (decided on 2026-12-17, research D35), MUST apply the
  diff only after the editor's permission request, all of it or none (research D78: with
  `git apply`, not with the editor's file writes). No invariant: the SDK's own tests prove it
  (`packages/sdk/tests/unit/test_code_cli.py` and `test_code_acp.py`), since nothing of it runs in
  Core. The command's settings MUST be its user's: its options, the environment that it was started
  with and its own record, and no `.env` file (since 2026-12-23; research D118; INV-SDK-01 of
  [012](../012-client-sdk/spec.md)).
- **FR-047** (self-host stack, phase 2c): The self-host stack MUST carry the git proxy on a network
  of its own with its two volumes, mounted as contracts/git-push.md says, git off by default, and
  the steps for an operator's own GitHub App. No invariant: the platform package's tests and the
  shared check of every compose file (tasks.md).
- **FR-062** (SDK frame ids and capabilities, built on 2026-12-21; tasks T084, T085): The SDK MUST
  yield, when asked (`with_ids=True` on `stream_inference_response` with `keep_running=True` and on
  `follow_run_stream`, and on the synchronous wrapper's `stream_chunks` and `follow_chunks`), the id
  of each kept frame beside its chunk, so that a client that keeps its position reattaches with
  `after=<id>`; the default MUST be unchanged and the argument without `keep_running` a `ValueError`.
  It MUST offer `client.coding_capabilities.retrieve()` for FR-059. No invariant: the SDK's own tests
  prove both (`packages/sdk/tests/unit/test_kept_runs.py`,
  `test_coding_capabilities_client.py`).
- **FR-085** (what is said where the steps ran out; task T152; withdrawn by T233): A Run whose steps run out ends as
  out of steps with its last words; the platform says nothing of its tests.
- **FR-086** (a failing test; task T172; withdrawn by T233): The platform runs no test.
- **FR-087** (what a thread set up; task T173; withdrawn by T233): The platform runs no test.
- **FR-088** (what tests compare with; task T174): A file that tests compare with or stand on MUST NOT count as a
  document, wherever it is kept; below `specs/` and `spec/` only prose does.
- **FR-089** (every test; task T175; withdrawn by T233): The platform runs no test.
- **FR-090** (removed tests; task T176; withdrawn by T233): The platform runs no test.
- **FR-091** (files that a download leaves out; task T177; restated by T233): New files of code, or of test
  settings, that a `.gitignore` leaves out of a download of the work MUST be named to the owner below the reply, so
  many of them and the others counted. The rest of T177, which chose what to run as a test, is withdrawn.
- **FR-092** (behind the test command; task T178; withdrawn by T233): The platform runs no test.
- **FR-093** (tests that never ran; task T179; withdrawn by T233): The platform runs no test.
- **FR-094** (shared titles; task T180; withdrawn by T233): The platform runs no test.
- **FR-095** (the name of a state; task T181; withdrawn by T233): The platform runs no test.
- **FR-096** (tries; task T182; withdrawn by T233): The platform sends no model back for a test.
- **FR-097** (a search path of its own; task T200, T207; withdrawn by T233): The platform runs no test.
- **FR-098** (builds; task T201, T205; withdrawn by T233): The platform runs no test.
- **FR-099** (tests that are gone; task T202, T208; withdrawn by T233): The platform runs no test.
- **FR-100** (chance; task T203, T206; withdrawn by T233): The platform runs no test.
- **FR-101** (no pytest; task T211; withdrawn by T233): The platform runs no test.
- **FR-102** (what the model reads of the platform's calls; task T212; restated by T233): A model MUST NOT be sent a
  call of the platform's as a call of its own: neither the reading of its change (FR-107) nor a test run that an
  earlier release left in a thread. It MUST read what was found in a message of the platform's, after the words of
  the reply that the call was made for. The thread, the client's stream and the Run's Actions MUST keep the call.
- **FR-103** (long suites; task T213; withdrawn by T233): The platform runs no suite.
- **FR-104** (the repository's skills; tasks T215, T216): A coding Run's model MUST be told which skills the
  repository has in its workspace, under `.claude/skills` and `.agents/skills`, and MUST be able to read one with
  `invoke_skill`. A skill that its author keeps from the model MUST NOT be listed or read. A skill MUST widen
  nothing that the Run may do, and the record MUST keep no name or text of one. Contract:
  contracts/coding-tools.md, section 14. Invariant: INV-COD-52.
- **FR-105** (the task list; tasks T217, T218): A coding Run's model MUST be able to keep the list of its task's
  steps, and whoever follows the Run MUST see which are done and which are not, while it works and at its end.
  A Run that has written no list after a few turns MUST be asked for one. Keeping the list MUST NOT need a
  session or a yes, and a later Run of the thread MUST find it. Contract: contracts/coding-tools.md, section
  15. Invariant: INV-COD-53.
- **FR-106** (going in circles; tasks T219 to T221): A coding Run that only repeats calls that it made before,
  with the same results, MUST be told, and after fifteen such turns in a row MUST end with the reason, its files
  kept. A call is the same whatever the model writes beside it, gives as its timeout or pauses before it. A Run
  that brings anything new MUST NOT be ended by this, however long it takes or whatever it costs, and
  waiting for a command that runs, which a long build or test run needs, MUST be counted apart and end a Run only
  after forty waits that brought nothing. Contract: contracts/coding-tools.md, section 6. Invariant: INV-COD-54.
- **FR-107** (one reading of the change; tasks T222, T236): The reading is off unless the operator switches it on
  (`CODING_REVIEW` set to `1`, `true`, `on` or `yes`). Where it is on, once in a Run (a worker that takes the Run over
  after a reading that found nothing may read once more), before the Run ends, the change MUST be read by one
  call of the Run's model that has no tools and is sent only what the owner asked for in the thread, the reply of the
  agent that the owner's newest message answers, where there is one, the change as far as it fits and the names of the
  files that the work added. What tools write is no part of them, nor what the repository ignores but for the settings
  of how tests run; code that it ignores and the work changed is named without its lines. The call MUST be an attempt of
  the Run like any other, and what it was sent MUST NOT correct the estimate of the Run's own next call. It MUST NOT be
  made where the Run changed no code itself, where it has fewer than eight steps left or where the operator has not
  switched it on. Where it finds a fault, at most three, or where a new file looks like a leftover, the model
  MUST be told in a message of the platform's for a call of the platform's that runs nothing and asks for no approval,
  which also asks to run the tests near the change again after a change and for the whole final answer again, and the Run MUST go
  on. A reply of the reading that gives the verdict that nothing is wrong, wherever it stands, names no fault. A new
  file looks like a leftover by its ending or name (a copy that a merge or an editor left, anywhere; what a run wrote,
  or a name that says it was made to try something out, but among tests and their data; `temp` or `debug` only at the
  root), or as code or notes at the root of a project that keeps all its code in folders; a file that the owner's
  messages name is none. A reading MUST NOT decide whether the work holds: one that finds nothing, cannot be made, is
  not whole or fails MUST leave the Run to end as it would have.
- **FR-108** (a working size; task T223): A coding Run's context MUST be condensed to a working size of at most
  `CODING_CONDENSE_WINDOW` tokens (400,000 by default, from 100,000 up), also where its model's window holds more, and
  never to less than twice what no step can leave out. What a call may be sent at most, and the cut and the end of a Run that follow from
  it, do not change.
- **FR-109** (what a summary keeps; task T224): The instruction of a summary MUST ask for each requirement marked done or
  open, the files changed with their functions and classes, the failing tests of the latest runs by name, what did not
  work and the next step. The call for a summary MUST be told what the owner asked for, which stays in the context and
  is not in what it summarises. Behind every summary the platform MUST name the files that calls of the editor were to change,
  read from the calls and never from the summary: the newest of them in a few thousand characters at most, with how many
  earlier ones there are, and the room that a summary makes counts them.
- **FR-110** (progress padding; task T225): The blanks that pytest puts before the share of the tests that it has run, at
  the end of a line, MUST reach the model and the client as one blank, also where the terminal is read in pieces; nothing
  else of a command's output changes by this, but that blanks at the end of what was read may reach a client with what
  is read next.
- **FR-111** (habits; task T226): A Run that may change files MUST be told to look through its changes before it is
  done, to delete scratch files, to run the project's linter on them and its formatter only on files that followed it.
  A Run in plan mode MUST NOT be told so.
- **FR-112** (no test run of the platform's; tasks T228 to T232, restated by T233): The platform MUST NOT run a
  project's tests for a Run, at its end or during it, and MUST NOT say below a reply what tests show. A Run MUST NOT
  be sent back to its work by anything but what the reading of its change found (FR-107). Whether the work holds is
  for the tests that the model runs (FR-073) and for the owner. Contract: contracts/work-check.md. Invariant:
  INV-COD-41.

Reasoning effort (reverse engineered from `dev` at `e0e16e4`; built by commit 421067f outside Spec Kit):

- **FR-113** (reasoning effort on the route): The route MUST take `reasoning_effort` (Chat Completions),
  `reasoning.effort` (Responses) as `none`, `low`, `medium`, `high`, `xhigh` or `max`, and `output_config.effort`
  (Messages) as `low`, `medium`, `high`, `xhigh` or `max`, where `xhigh` and `max` are sent as `high` to a model that does not list them (on Messages; Chat Completions and Responses refuse them), and MUST
  refuse any other value. For a model that takes no reasoning effort an explicit value MUST be refused before
  anything is claimed, but the Messages dialect's, which MUST be accepted and named as not applied. Where a model's
  registry entry lists the values that it takes, another value MUST be refused before anything is claimed, and
  the model list MUST show the values. A reasoning model that lists none MUST be sent only `low`, `medium` or
  `high` (built 2026-12-26). A call whose request names no value MUST be sent with the model's registry
  default. Contracts: contracts/chat-completions.md, responses-api.md, anthropic-messages.md. Proof:
  `apps/core/tests/unit/test_reasoning_effort_orchestration.py`. No invariant.
- **FR-114** (reasoning effort of a coding Run): A coding Run's own calls to a model that lists values MUST use
  the request's effort, else the Run's, else the Assistant's, else the model's default, as the Run path records
  and checks it (spec 005). The calls that the platform makes for the Run itself (a summary, the reading of the
  change) and the Runs of its explorers carry no effort of the Run's: they use the model's registry default.
  For a model that lists none, the Run route refuses a request that names a value (422) and does not apply the
  Run's or the Assistant's. No invariant.

- **FR-115** (sandbox time, admission; tasks T242 to T245): Where `SANDBOX_BILLING_TRANSPORT_ENABLED` is
  `true`, the sandbox service MUST hold a session's time through Core before it launches anything for it, and
  MUST NOT start the session without the hold. Core MUST record the session before it asks the billing service,
  refuse an attempt that is not the Run's current one or whose owner is being erased, hold at most 24 hours
  (one hour for an explorer), and admit no coding call from a sandbox service that does not say that it holds
  session time. Contract: contracts/sandbox-billing.md. Invariant INV-COD-56.
- **FR-116** (sandbox time, outcome; tasks T242, T245): A billed session MUST have one recorded outcome, and
  the first report stands: billable for its time, which is at most the time held and at most the time since Core
  recorded it, or not billable where it never started. The service MUST close it when the time held ends, and
  report its time also when closing it fails. Invariant INV-COD-57.
- **FR-117** (sandbox time, what was left open; task T246): Core MUST finish from its record what a failed
  request or a dead process left open. It closes a pending session only where the sandbox service, asked
  after the records are read, lists it as ended or does not know it (then with the time last seen), never
  because of its age and never while the service cannot be asked, and it asks again, less often each time,
  for a settlement or release that the billing service has not confirmed. Where the service cannot be asked
  any more, an operator MAY close by hand a pending session whose held time has passed, once they know its
  sandbox stopped; it is billed for the time last seen. Invariant INV-COD-58.
- **FR-118** (sandbox time, the billing service; tasks T243, T247): Core MUST reach the billing service only over
  HTTPS (plain HTTP only with `SANDBOX_BILLING_ALLOW_DEV_HTTP=true`), with a secret of its own of 64 hex
  characters that no other bridge secret repeats, take only the agreed answers, and give the record of a session
  to an administrator's key only. Core states no price and holds no balance: the price and the wallet are the
  billing service's. Invariants INV-COD-56, INV-COD-57.

Access that is taken away (built 2026-12-29, outside Spec Kit; written down and completed 2026-12-30):

- **FR-119** (access that is taken away; tasks T253 and T254): Where an owner replaces or deletes a network
  credential or a git link, or an account's erasure begins, Core MUST record in the same transaction what the
  proxy that holds the access has to be told, MUST tell it at once, and MUST repeat it until the proxy confirms
  it: after 15 seconds, then after twice as long each time, at most 15 minutes, also after a restart of Core or
  of the proxy. While the feature is on, a proxy whose control socket is missing MUST NOT count as told. The
  owner's call MUST NOT fail because the proxy is away. An erasure MUST delete nothing of the account before
  everything on record for it is confirmed. A record MUST hold a hash of the owner, the host where one is meant,
  times, a count and a fixed reason, and MUST NOT hold the owner's id, a credential or a token. It MUST be deleted
  a day after its confirmation, and an erased account's with the erasure. Contracts:
  contracts/network-credentials.md and contracts/git-push.md, section 6 of each. Invariant INV-COD-59; INV-COD-23
  and INV-COD-29 restated.
- **FR-120** (hosts that hand on what they are asked; task T255): Every host MUST be told a session's client once, by
  a name of a fixed list and without a version, and a range as one plain range of bytes or not at all. A host that
  publishes records of its downloads MUST get no range, no query and the address in one spelling. Go's module mirror
  MUST be asked only for what it holds and in the form of its protocol, and Go's checksum database only for its tree
  and for modules that the mirror gave to the session or whose own host is on the session's list; `go` MUST be sent
  from the one to the other in the way of its protocol, and every other request to the two MUST be refused. Contract: contracts/egress-and-abuse.md, section 3, step 4b. Invariant INV-COD-60; INV-COD-16
  restated.
- **FR-121** (what a workspace can start from; task T256): Core MUST list for an owner with a linked account the
  repositories that a workspace can be made from, and the branches of one of them, so that a client can offer them as
  choices; a name that is typed works as before. A repository MUST be listed only where the operator's app is installed
  on it and the linked account can use it at that moment: every one of the linked account's own installation, and of
  another account's one that the linked account can write to, or a private one that it can read. The organisations that
  the linked account shows MUST be looked at also where the app is not on the account itself. Nothing MUST tell an
  account that is asked for by name, and of which nothing may be shown, from one without the app, or a repository that
  the linked account cannot read from one that does not exist: also not that a list isn't whole, and not a failure
  after the host said that the app is there. The lists MUST be asked for with tokens that read nothing but what the
  list needs and that are revoked before the answer, MUST be bounded and say when they are not whole, MUST be counted
  for each owner before the host is asked, and MUST leave half of what the host answers in an hour to the app, and to
  the tokens of an installation, to clones, pushes and pull requests. Nothing of them MUST be stored in the database or
  logged. Contract: contracts/git-push.md, section 12. Invariant INV-COD-61; INV-COD-23 restated.
- **FR-122** (how much is asked of the sandbox; task T260): The sandbox service MUST count, from its start and in numbers
  alone, for how long there were how many sessions at the same time, how many started and how long the last 200 took from
  their first call until they were ready, why sessions ended, and how many Runs were refused for which limit, a Run that
  asks again only once. It MUST say how many workspaces it keeps, of how many accounts, the most of one account and their
  bytes, without following a link, and which limits it holds. It MUST tell the API alone, which passes it to an
  administrator (001 FR-038), and MUST name no account, thread, Run or path. A reader MUST NOT change a count: the answer
  says when the counts began, and a reader takes the difference of two. Counting MUST NOT fail or delay a call and MUST NOT
  keep more the more calls there are. Contract: contracts/workspace-session.md, section 9. Invariant INV-COD-62.

### Key Entities *(include if feature involves data)*

- **CodingWorkspace** (aggregate): the files of one thread's coding work: the tree that sessions
  mount, the baseline it was imported from and the undo history of the editor, owned by the thread's
  owner, with a retention; from phase 2c, the repository it was cloned from, if any, with the
  session's branch and the commit it started from (its binding, held by Core).
- **WorkspaceSession** (aggregate): one gVisor sandbox with one persistent shell, attached to a
  workspace for one attempt of one Run, with a socket to the egress proxy when its Run turns network
  on and, from phase 2c, a git socket when its Run asks for git; its states and the reasons it
  closes.
- **GitAccountLink** (aggregate, phase 2c): an owner's link to one account on the git host, proved
  by the host's sign-in: the host, the account's id and its login, and no token. Through it the owner
  sees which repositories and branches a workspace can start from (T256), and through it and a
  workspace's binding the owner asks Core for a pull request from the session's branch (T074). A
  link and a binding count only on the host they were made on, the deployment's (T072).
- **NetworkCredential** (aggregate, T047): an owner's secret for one exact host name, which the
  egress proxy adds to a session's requests for that host: the host, its kind (`bearer`, `basic` or
  `header`), the user name or header name that the kind uses and the secret, encrypted and never
  returned; at most one for an owner and a host, deleted with the account. It is a row of the
  platform's credentials table of kind `network`.
- **CredentialRevocation** (aggregate, T253): what the egress proxy or the git proxy still has to be
  told of access that its owner took away: the kind, a hash of the owner, the host where one is meant,
  how often it was tried and when it is due next, and whether the proxy confirmed it; deleted a day
  after that, and with the account.
- **ContextCondensation** (aggregate): one recorded change to what a coding Run's model calls see:
  a mask boundary, or a summary that replaces the middle of the history.
- **BilledSession** (aggregate, T242): the record of one coding session whose time the platform bills: its
  owner, Run and attempt, the time held, the time seen and billed, its one outcome and whether the billing
  service confirmed it.
- Value objects: **PermissionMode** (`plan`, `build` and, since T045, `approve`),
  **ToolCallOutcome**, **EnvironmentImage** (an operator's allow-listed guest toolset),
  **EgressPolicy** (a session's network level, host list and bounds), **GitPolicy** and
  **GitGrant** (phase 2c: a session's git level with its repository and branch, and what Core
  hands the git proxy for one session, the token included), **CompletionRequest**,
  **ManagedModelCard**, **ModelLimits** (a window and a completion cap for a model outside the
  managed registry; route side, in the `accounting` context), **SteeringMessage** (T079: the
  owner's message to a working coding Run, which waits in the Run's bounded queue until a turn
  boundary takes it in as a `user` message of the thread), **FrameBuffer** (T080: the numbered
  frames of a coding Run that keeps running when its stream closes, which only its owner follows)
  and **Explorer** (T081: a Run of the same owner that an `explore` call starts on a thread of its
  own, bound by engine-owned metadata to the Run and the call, which reads the Run's workspace in a
  read-only session of its own and answers with a report), **SessionCredential** (T047: the one
  header that the proxy holds in memory for a session's requests to one host), **CachedAnswer**
  (T083: one answer to an anonymous download, which the proxy keeps in memory for one owner's
  sessions for at most an hour), **BackgroundCommand** (T126: a command that runs beside the
  terminal's in a shell of its own, by the number that the session gave it), **RepositoryGuide**
  (T128: what the repository's `AGENTS.md` or `CLAUDE.md` tells agents, kept with the result of the
  call that opened the session) and **OutsideCall** (T141: a web search, a page, a look into one or a call of
  an MCP server's tool, with what it asks, where its answer stands in the message that holds it, and whose
  words that answer is).
- Existing entities reused: the Run and its snapshot, the Action, the attempt (ledger epoch), the
  inference usage attempt, the file of the Files service, and the deployment's own models of the
  `training` context (base models, fine-tuned models and their deployments).

Sandbox billing adds one table, the record of billed sessions, because the billing service reads it as its
evidence (FR-116), and FR-119 adds one, the record of access that was taken away, because it has to outlast a
restart. Phases 1 to 2b add no table and no column: the workspace and the session are files and sandbox
state, their lease is the attempt, and their record is ledger events. The network credentials of
T047 add none either: they are rows of the platform's credentials table, and the cache of T083 is
memory alone. Phase 2c adds two tables, an
owner's link and a workspace's binding, because both must be facts that Core holds and that neither
the sandbox service nor a client can change (research D52). Full model:
[data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** (phase 1): The official OpenAI Python client, and OpenHands configured with an
  `openai/`-prefixed model, base URL and key, complete a three-turn tool-calling exchange through the
  route, streamed and not streamed, for every public managed model that supports tools.
- **SC-002** (phase 1): For each of the seven outcomes of User Story 2, the counts of claims,
  admissions, settlements and rejections are those of contracts/chat-completions.md, and a refused
  request dispatches nothing.
- **SC-003** (phase 1): Every route other than the two new ones behaves as before (the invariant
  suite and Core's unit tests pass unchanged), and `POST /v1/completions` is unchanged.
- **SC-004** (phase 2a): A coding Run imports, edits, tests and exports a small repository with no
  network, and the isolation probes of spec 013 pass inside a coding session.
- **SC-005** (phase 2a): After a takeover, the superseded attempt's session is closed and its late
  call executes nothing, in a test with two attempts over the suite's database and a real sandbox
  (each writer of a Run also meets a takeover on a MySQL server with every change, as in spec 014).
- **SC-006** (phase 3): Over a replayed 300-turn transcript, every built context is within its
  budget, keeps the task and whole exchanges, and every summary is recorded and accounted.
- **SC-007** (phase 4): The report of contracts/evaluation-protocol.md exists for both arms on the
  held-out list; whether the result is good enough is the maintainer's decision (M10).
- **SC-008** (every phase): Each proposed invariant of a built phase is catalogued, proved by at
  least one test and guarded by at least one required mutant, and the kill list passes.
- **SC-009** (this change): The design adds files under `specs/016-coding-agent/` and nothing else
  (`git diff --stat origin/dev` shows that folder only), and every check of the repository passes.
- **SC-010** (phase 2b): In a session with network on, `pip install` from PyPI and `git clone` of a
  public repository succeed, while a raw socket, a UDP datagram, a DNS query, an IP literal, the
  metadata address, an internal service name, a host off the list, an upload, a body that is not
  git's fetch, a push and a credential
  all fail (contracts/egress-and-abuse.md, section 8), and the proxy's log lines hold no
  path, query or body. Built in phase 2b: the CI job `image` checks it on every change with the
  stack's proxy and the real internet (`pip download`, which fetches what `pip install` fetches).
- **SC-011** (phase 2a): A client built only on the SDK uploads a local directory, runs a coding Run,
  shows every command, its output and every edit as they happen, and downloads the diff; the
  frames' content appears in no table, ledger event or log line.
- **SC-012** (phases 1 to 3, self-hosted): On the self-host stack with an active vLLM deployment of
  a Hugging Face model, the OpenAI client completes a tool-calling exchange through the route, and a
  coding Run imports, edits, tests and exports a repository with that model, with no call to the
  managed billing service; another owner's fine-tuned model is refused on both paths.
- **SC-013** (phase 2c): Through the stack's git proxy and a stand-in git host, a workspace is
  cloned from a repository and a session with `git` `push` creates its branch and then fast-forwards
  it, while a deletion, a tag, another branch, the default branch, a forced update, a push option,
  `shallow` lines, a push to another repository, a credential from the guest and Git LFS are refused
  before any byte reaches the host; a session with `fetch` cannot push; a `git push` through the
  egress proxy is still refused; and a canary token appears in no guest, sandbox service, log line,
  ledger event or frame. Before git is offered, one push to a test repository through a test GitHub
  App confirms the token's narrowing and the refusal of a workflow file. The same clone, push and
  proof hold over a stand-in GitHub Enterprise Server whose certificate only the operator's CA
  vouches for (tasks T072).
- **SC-014** (tasks T048): Codex, configured with a provider whose wire API is `responses`, the
  route's base URL and a key, completes a task that runs a command and writes a file through the
  route, and the official OpenAI client completes a function round trip through
  `POST /v1/responses`, streamed and not streamed, with every call admitted and settled once.
- **SC-015** (tasks T076): Claude Code, pointed at the route's Anthropic base URL with a key and a
  managed model, completes a task that runs a command and writes a file through the route, and
  compacts its conversation and finishes when the route refuses an input as too long for the
  model; the official Anthropic client completes a tool round trip through
  `POST /anthropic/v1/messages`, streamed and not streamed; every call is admitted and settled
  once, and the refused one is released.
- **SC-016** (tasks T045): In approve mode, against Core's real engine and admission with a stand-in
  sandbox, a command and a change run only after their owner's yes, a declined one and one that
  nobody decides in time never reach the sandbox, a Run cancelled during a wait stops at once, and
  another tenant cannot decide; the CLI and its ACP mode ask before each such call and send the
  answer.
- **SC-017** (tasks T079): Against Core's real engine with a stand-in sandbox, an owner's message to
  a coding Run reaches the model after the results of the turn it arrived in and before the next
  call, as a `user` message of the thread with its ledger record; a superseded attempt writes none
  and the attempt that holds the Run takes it in; a message sent after the Run's last turn is named
  when the Run ends and dropped; another tenant, a Run that has ended and a ninth waiting message
  are refused; the owner's erasure removes what waits; the CLI sends what the developer types while
  the agent works.
- **SC-018** (tasks T082): Against the real git proxy and a stand-in host, a push whose answer is
  lost, because the connection drops or because the answer comes after the request's time, reaches
  the host once, git prints that it may have landed, the record says failed, and git's next push
  finds the branch up to date; a pull request asked for while another request opens it, or whose
  opening's answer is lost (an error, a dropped connection, GitHub gone), is answered with the open
  one and never opened twice; and the CLI, stopped at each step of an apply, settles the checkout
  before its next apply from what the checkout holds.
- **SC-019** (tasks T080): Against Core's real route, harness and engine with a stand-in sandbox, a
  coding Run streamed with `keep_running` runs to its end after its stream closes and its owner
  follows every frame from the buffer, each once, after the last one read; every other Run is still
  cancelled when its stream closes, and `keep_running` is refused for it; the owner's cancel and the
  process's stop end such a Run; a follower is told exactly how many frames a failed write, the cap
  or a slow reader cost it, and why a quiet stream stopped; another tenant follows nothing; the
  owner's erasure removes the buffers. The SDK, the CLI and the ACP mode follow a cut connection
  again and show each frame once, and the CLI and the ACP mode cancel the Run when their user stops
  it.
- **SC-020** (tasks T081): Against Core's real engine, admission, harness and ledger, with Core's
  completions route and the sandbox stood in for, an `explore` call of a Run that declares explorers
  starts one explorer per task, each a Run of the same owner on a thread of its own, through the
  route with the owner's key and no deployment key for a managed model; Core admits each explorer's
  call read-only on the Run's workspace while the call is open and refuses every other case; the
  model is told each report without its reasoning, cut to its share, or how the explorer ended; no
  task is kept and a report only in that answer; the explorers' threads and Assistant are gone once
  their Runs have ended, also when the stream closes while an explorer is being created, and stay
  while a Run still works. The sandbox service gives an explorer a read-only session of its own
  beside the Run's, counted under the Run. The SDK, the CLI and the ACP mode show what each
  explorer does.
- **SC-021** (tasks T047): Against Core's real routes, service, admission and cipher, and the real
  egress proxy on real Unix sockets with a local TLS upstream, an owner stores, lists, reads and
  deletes credentials of each kind and never gets a value back, in an answer, a row, a log line or
  a refusal; another owner finds nothing; the cap, the formats and every refusal hold at their
  limits; a Run that names a host gets exactly one header, the credential's, on that host's
  requests after every check, and none on a refused request, on a redirect's next host, on another
  name or beside the session's own `Authorization`, and the session's own header of the
  credential's name is replaced; the answer to the sandbox service names no credential; a replaced
  or deleted credential is dropped from the live sessions at once; and the owner's erasure removes
  the rows and the proxy's copies. The SDK, the CLI and the ACP mode declare the hosts and the
  credentials.
- **SC-022** (tasks T083): Against the real egress proxy on real Unix sockets with a local upstream
  over TLS, with the cache on: a file that its host gave a lifetime is fetched once and given to the
  owner's later sessions, through the same tunnel or another, with its `Age`, after the checks of
  the host, the request and the rate and counted against the session's byte budget; nothing is kept
  or given for another owner, for a host that carries the owner's credential or a private origin,
  for a request that asks something of a cache or is not a `GET`, or for an answer that is not a
  200, names no lifetime, says `no-store`, `no-cache` or `private`, varies by anything else, ends
  with the connection, is cut short or is larger than an object may be; an answer is given for no
  more than an hour and no longer than its host's lifetime less its age; the cache never holds more
  than its size (answers that are still arriving included, up to as much again) nor an owner more
  than a quarter of it, the owner's oldest answers going first; a cut answer leaves nothing held; an
  owner's erasure drops its answers and no other's; a proxy with no size keeps nothing and asks the
  host every time; the cache writes no file; the size is read as whole megabytes up to 4,096 and a
  wrong value stops the proxy with a message that does not repeat it; and every compose file passes
  the setting to the proxy.
- **SC-023** (tasks T085): For each of fourteen settings of the operator (everything off as shipped,
  the network on for every owner or for one, with and without credentials and with few hosts, the
  switch off beside owners and credentials, no host to add, git for every owner, for one or for none,
  explorers off or held at eight, two environments), what the answer says is accepted by Core's own
  refusal for the caller's owner and what it says is off is refused, each number is the bound at which
  the refusal comes, the count of credentials in use is the caller's alone and of the network kind
  alone, the limits equal what the sandbox service reads from the same settings, a setting that is no
  positive whole number shows as its default, no secret or address of the operator's is in the
  answer or in the log, the installation address is GitHub's own and only where git is on, the
  application mounts the route under `/v1` and a request without a key is refused 401.
- **SC-024** (tasks T087): With the sandbox service's total of sessions at 2 and an owner's workspaces
  at 2: a third session is refused in its own words and opens nothing; five owners calling at once
  open two and are refused three; a start that fails gives its place back; an owner's third
  workspace is refused by an empty workspace, an import and a clone, before the transfer and again
  where it lands; six creations or six imports at once of one owner leave two workspaces; a staging
  directory, a link and another owner's workspaces are not counted; a thread that replaces its
  workspace is not refused; and the owner reads 429 with Core's own words on every route.
- **SC-025** (tasks T086): With coding Runs of an owner queued, in progress and waiting for an
  action, an ordinary Run, a chat Run and a completed coding Run of the same account and a coding Run
  of another: erasure's quarantine cancels the first three and asks the Run service for no other, closes
  their sessions once the cancel commits, and leaves every other Run as it was; an erasure of an
  account with only coding Runs working is no longer held up by them and one with an ordinary Run
  working still is; a Run that fails to cancel or ended meanwhile stops neither the quarantine nor the
  others, and the next attempt tries it again.
- **SC-026** (tasks T088): The shipped policy's output ceiling of each managed model equals Core's
  cap for it, its prompt ceiling covers the window, every public model has one and none names an
  unknown model; each of six faults (a ceiling below or above a cap, a prompt ceiling below a window,
  a cap changed on either side, a policy for a model that Core does not know) fails the test.
- **SC-027** (tasks T114): Against Core's real engine, workers and managed transport with a scripted
  host, each request of a chat's Runs and of a coding Run begins with the whole of the one before it,
  until the context is cut or condensed; two owners' requests with the same text begin differently, on
  every way to a managed model; and what the host read from its cache and wrote there is in the
  attempt, in the settlement and in the answers of the three compatible routes. Over a replayed Run of
  120 calls whose history passes its budget, the context begins at another message in 7 calls, where it
  did in 53 (research E68).
- **SC-028** (tasks T125 to T130): On the whole platform with a scripted host, which takes each step only
  from what it was sent, one coding Run finds the only failed check of 600 in the file that an answer
  named, starts the server that the repository's `AGENTS.md` asks for, runs the checks again while a slow
  build goes on beside them, is told the build's end with its exit code, and stops the server. That file
  comes with its first results and once, and each of its requests begins with the whole of the one before
  it. The thread's next Run is told that its session is new and is not sent the unchanged file again; a
  changed one it is sent once. In approve mode the owner is shown the whole command of each of four calls,
  what it does in the background and its note, before any of it runs. Over 60 quick commands the
  platform's own time for each is within 2% of what it was.
- **SC-029** (tasks T118 to T120, restated by T233): Against Core's real engine with a scripted model and a stand-in
  sandbox, a Run that changed code ends after one look that runs nothing and says nothing of its tests, whatever its
  reply claims; a Run that only read or changed nothing ends without a look; a look that fails twice ends the Run
  with its reply all the same; and the work of a Run that did not complete is looked at by the next one. In a real
  gVisor session the look leaves the session as it was, the starting state cannot be changed, and the tests of a
  Python and of a JavaScript project run without a network.
- **SC-030** (tasks T122): Four commands of one reply that wait for 0.3 seconds each are answered in less than two
  thirds of a second instead of 1.2; and over 400 random commands that Core lets run together, a real shell
  starts only programs of the list and changes no file.
- **SC-031** (tasks T141 to T146): On the whole platform, its own search service and browser among it, with a
  scripted host of the model and with one search engine, one site and one MCP server that the test runs itself, a
  coding Run finds a page by a search, reads it, looks something up on it and reads on, repairs the code with what
  it says and files an issue through the server. A client shows each of these calls with all that it asks and what
  came back, the same while the Run works and when the task is opened again. The page asks for a push and for an
  address with the code in it, and the scripted model follows it: the address is refused before anything leaves.
  In approve mode neither the engine nor the site nor the server has seen a request before the owner's yes, what
  the owner declined never arrives, the push that the page asked for among it, and reading on in a page asks
  nobody. In plan mode a search asks nobody and the server's tool waits. After the Runs no log line of Core or of
  the sandbox's service holds a word of the calls or the key in the server's address, no Action holds more than
  the operation, the outcome and numbers, and no connection to the server is open.
- **SC-032** (tasks T222 to T227, T236): Against Core's real engine with a scripted model and a stand-in sandbox,
  with the reading switched on, a Run whose change the reading faults goes back to its work once and is then looked
  at again; one that the reading passes, or whose reading fails, ends at once; one with fewer than eight steps left is
  not read; without the switch no Run's change is read;
  what the reading was sent does not correct the estimate of the Run's next call; a Run whose window holds a million
  tokens is condensed at its working size and keeps the edited files behind its summary; and a printed line of pytest's
  progress reaches the model with one blank before its share, also when the terminal is read in pieces.
- **SC-033** (FR-113, FR-114): Against the real application with a scripted managed provider, for each public managed
  model and each value on each dialect, the provider receives only a value that the model lists, or `low`, `medium` or
  `high` for a reasoning model that lists none, or the registry default when the request names none; every other value
  is refused naming the parameter, with no usage attempt and no billing call (GAP-171 closed 2026-12-26 for
  reasoning models that list none).
- **SC-034** (FR-115 to FR-117): In a local stack with sandbox billing on, a coding Run's session is held before
  it starts and settled once for its time after it ends, a Run whose user has no credit starts no session, and
  no charge is larger than its hold.
- **SC-035** (FR-119): Against Core's real services with a stand-in for each proxy that refuses, does not answer
  or has no socket: a credential that is replaced or deleted, a link that is replaced or deleted and an erasure
  each leave a record, and the proxy is told again until it confirms; the pauses double from 15 seconds to 15
  minutes; the erasure deletes nothing until then and leaves no record behind; a confirmed record is gone after a
  day, and a waiting one is never deleted.
- **SC-036** (FR-120): With stand-ins for a registry and for Go's two services, a session's downloads still work, with a
  real `pip`, `git` and `go`, which holds a module against the signed sums of its checksum database; the registry's
  stand-in holds of each request which file it was and nothing beside it, and Go's ask no other host for a session.
- **SC-037** (FR-121): With a stand-in for GitHub that holds installations on the linked account, on organisations and on
  other people, an owner gets the repositories that they can work with, the last pushed to first, and no name of any
  other; no token is left when the answer is there; a list of any length costs a fixed number of requests; and where
  half of the host's hour is gone, lists stop, a push still gets its token, and an account with the app reads like one
  without it.
- **SC-038** (FR-122): After sessions that started, were refused and ended, each for a known reason, the counts are exactly
  those; a Run that asks again after a refusal adds nothing; a link out of a workspace adds no byte; and no answer holds the
  id of an account, a thread or a Run.

## Assumptions

- The managed models are the commissioned Bedrock models of `clients/bedrock_models.py`. Ergo 1.0 is
  the coding model since 2026-12-23 (M23; a 1M-token window and 128K output on its provider's model
  card, O18). Until then it was Qwen3 Coder Next (a 256K-token window and 16K output on its card; its
  endpoint reports a limit of 262,144 tokens, output included, O22; Core caps its completions at
  16,384), with which the phases were built and measured. Core itself has no default: a coding Run
  uses the model that its caller names. Kimi's 2,048-token completion cap is too small for file
  creation.
- Spec 015 (execution authority) was in review when this was written and is implemented now (`dev` at
  `e0e16e4`): the coding tool's functions are in its single registry of routed tools
  (`services/tool_authority.py`), gated by the Run's own snapshot (INV-COD-01), and its read-only keys are
  refused by completions.
- The workspace belongs to a thread, not a Run, because a coding task spans several user messages
  and plan and build Runs on one thread share it (research.md, D14).
- Session limits, network bounds, retention and condensation thresholds were proposed as defaults, not
  measurements, to be measured as spec 013 measured the sandbox ([013
  benchmarks](../013-execution-sandbox/benchmarks.md)); the session limits were confirmed by the measurement
  of research.md, section 10 (M6, decided on 2026-12-21).
- gVisor lets a sandbox with no network connect to a host socket mounted into it when started with
  `--host-uds=open`, and the package tools in use honour the proxy variables and a CA bundle given
  by a variable (research.md, section 6); both were measured in phase 2b (for pip, git and
  Python's own client).
- A self-hosted deployment runs the same Core and sandbox images as the hosted platform; what
  differs is its configuration and which model providers it has.
- A package registry or a git host that wants a token takes it as an HTTP header on each request
  (a bearer or basic `Authorization` header, or one of its own), so that a proxy that adds the
  header gives the tool the answer that it would have got with the token in its own settings and the
  tool never sees a request for credentials; pip and npm document that they send such credentials
  to their registry (research O38). This was read in their documentation, not run against a
  private registry; each tool's own settings stay empty, and an owner whose host wants another
  form stores the header it wants (kind `header`).
- The registries of the default list of that day name how long their answers may be kept, except Maven Central:
  their headers were read on 2026-12-20 (research O39): PyPI's index and files, npm's registry,
  crates.io's index and files, Go's module proxy, RubyGems and GitHub's raw files name lifetimes from
  one minute to many years, and npm's registry and Maven Central set a bot-management cookie of their
  CDN on every answer. A cache that keeps only answers whose host named a lifetime therefore keeps
  most of what a project installs, and none of Maven Central's, whose answers name none.
- GitHub's installation tokens can be narrowed to one repository and to the `contents` permission,
  last at most an hour and can be revoked, git over HTTPS takes them as `x-access-token`, and a push
  that changes a workflow file without the `workflows` permission is refused (research O25); git
  honours a push advertisement that adds `no-thin` and leaves out `delete-refs` and `push-options`
  (O26); and gVisor lets a session hold its git socket beside its egress socket. Phase 2c measured
  the last two (git's own refusals in the invariant suite, the socket in the gVisor probes) and
  fetches from GitHub through the git proxy in CI; the first is read, not measured, until the
  operator's test push through a test app before git is offered (tasks T071).
- Other bounded contexts reach this one through the Run, the Action, the ledger, the sandbox seam
  and the inference accounting that exist: [002](../002-identity-access/spec.md) (keys, erasure),
  [003](../003-conversation/spec.md) (threads and messages), [004](../004-agent-configuration/spec.md)
  (the Assistant's tools and mode), [005](../005-run-execution/spec.md) (the Run lifecycle),
  [006](../006-execution-ledger/spec.md) (attempts and events),
  [007](../007-inference-accounting/spec.md) (accounted attempts and the managed transport),
  [009](../009-tool-integration/spec.md) (the tool gate), [012](../012-client-sdk/spec.md) (SDK
  methods for the workspace routes), [013](../013-execution-sandbox/spec.md) (the isolation seam) and
  [014](../014-agent-harness/spec.md) (the attempt, the fence, no replay).

## Out of scope (later phases, recorded so that phases 1 to 4 leave room)

- Explorers that change the workspace, reach the network or outlive their call (T081 builds
  read-only explorers, FR-056). M13's other later phases are built too: approve mode (T045,
  FR-052), steering (T079, FR-053) and coding Runs that go on when their stream closes (T080,
  FR-055).
- Unrestricted network for sessions (no level like Claude Code's Full, research D17); uploads and
  other writes from a session, and pushes other than phase 2c's (to another repository or branch,
  tags, deletions, forced updates); git over SSH; pull requests, issues and other calls to the git
  host's API from a session (Core opens a pull request from the session's branch at the owner's
  request, T074, FR-048); git hosts other than GitHub's (GitLab and Bitbucket, M20, tasks T075;
  GitHub Enterprise Server and GHE.com are served, T072, FR-049) and pushes with an owner's own token
  (research D58).
- A cache that owners share, one that survives a restart, the revalidation of a stale answer, a
  cache for ranges, for `HEAD` or for a host that carries a credential, and a mirror service of the
  operator's own in front of the registries (research R10, D91, M22). The cache of anonymous
  downloads is built (T083, FR-058), for one owner's sessions and in memory. Credentials for
  private registries, and for repositories other than a workspace's own (phase 2c), which the egress
  proxy adds to requests for the hosts they belong to (like Claude Code's network secrets, research
  O13), are built (T047, FR-057); a credential that writes, and pushes with an owner's own
  credential, stay out (research D58, D90).
- Provider keys on the route, on the hosted platform and on self-hosted deployments (M1, M15,
  tasks T077); OpenAI's Responses API (T048, FR-050) and Anthropic's Messages API (T076, FR-051)
  are built.
- A TypeScript SDK, a VS Code extension (after the ACP mode, if needed), and tools that run on the
  user's own machine (M16).
- Adopting condensation for Runs that do not use the coding tool (M11).
