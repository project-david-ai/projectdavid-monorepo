# Quickstart: the coding agent

Every phase is built (as of `dev` at `e0e16e4`, 2026-12-26): the route runs once the operator turns
it on, a coding Run needs gVisor in the sandbox, as the Code Interpreter does by default, and git
needs the operator's GitHub App. What is left is for the operator (tasks T013, T016, T030, T043 and
T071) and what the convergence of 2026-12-26 found (tasks.md, phase 38). Each section says how a
part is used and checked.

## 1. What can be checked today

```bash
cd tests/invariants
python -m pytest test_openai_compat.py              # the proofs of phase 1 (INV-IAM-10, INV-INF-08 to 14, INV-TRN-03), T048 (INV-INF-15) and T076 (INV-INF-16)
python -m pytest test_coding_agent.py               # the proofs of phase 2a (INV-COD-01 to 11, INV-COD-18, PI-16)
python -m pytest test_coding_egress.py              # the proofs of phase 2b (INV-COD-14 to 17)
python -m pytest test_coding_*.py                   # every proof of the coding agent (INV-COD-01 to 55)
python mutation/run_kill_list.py --context accounting --context identity --context training
python mutation/run_kill_list.py --context coding   # as an ordinary user, not root
python -m pytest -m "not mutation"                  # the whole suite without the mutants
```

Read in this order: [spec.md](spec.md) (what is promised, by phase), [research.md](research.md)
(facts, decisions, maintainer items), [plan.md](plan.md) (constitution check, the proposed
amendment, the pull requests), then the contracts.

## 2. Phase 1: use a managed model from a coding agent (built 2026-12-17, off by default)

The operator sets `OPENAI_COMPAT_ENABLED=true` beside the managed switches that exist
(`BEDROCK_ENABLED`, `MANAGED_BILLING_TRANSPORT_ENABLED`, `MANAGED_BILLING_ROUTING_ENABLED`).

Most examples of this section name Qwen3 Coder Next, with which the routes were tested. The model for
coding is Ergo 1.0 since 2026-12-23 (research M23), `projectdavid/ergo-1.0`: with it, take the
window and the completion cap from the answer of `GET /v1/models`.

```bash
curl -s https://<core-host>/v1/models -H "Authorization: Bearer $PD_KEY"

curl -s https://<core-host>/v1/chat/completions \
  -H "Authorization: Bearer $PD_KEY" -H "Content-Type: application/json" \
  -d '{"model": "projectdavid/qwen3-coder-next", "stream": true,
       "stream_options": {"include_usage": true},
       "messages": [{"role": "user", "content": "Write a Python function that reverses a list."}]}'
```

```python
from openai import OpenAI

client = OpenAI(base_url="https://<core-host>/v1", api_key=PD_KEY)
reply = client.chat.completions.create(
    model="projectdavid/qwen3-coder-next",
    messages=[{"role": "user", "content": "Explain what a race condition is."}],
)
```

OpenHands: in its LLM settings, custom model `openai/projectdavid/ergo-1.0`, base URL
`https://<core-host>/v1`, API key `$PD_KEY`. Every call is billed to the key's owner like a Run's
call, and shows in `GET /v1/usage` (where the operator has turned usage persistence on) without a
Run id.

`reasoning_effort` (`reasoning.effort` on Responses) is taken where the model reasons; `GET /v1/models`
says which models do (`supports_reasoning_effort`) and, where a model lists its values, which
(`supported_reasoning_efforts`): send one of those. For a model that lists none, send `low`, `medium`
or `high` (other values are not refused there yet: task T237).

Codex speaks only OpenAI's Responses API (research O36), which the route serves at
`POST /v1/responses` since T048 ([contracts/responses-api.md](contracts/responses-api.md)). In
`~/.codex/config.toml`:

```toml
model = "projectdavid/qwen3-coder-next"
model_provider = "projectdavid"
model_context_window = 262144

[model_providers.projectdavid]
name = "Project David"
base_url = "https://<core-host>/v1"
env_key = "PROJECTDAVID_API_KEY"
wire_api = "responses"
```

Then `PROJECTDAVID_API_KEY=$PD_KEY codex`. The response header `X-ProjectDavid-Ignored-Params` names
what Codex sends and the route does not apply, among them the hosted web search, which the model is
never offered. The same route from the OpenAI client:

```python
reply = client.responses.create(
    model="projectdavid/qwen3-coder-next",
    instructions="Answer briefly.",
    input="Explain what a race condition is.",
)
print(reply.output_text)
```

Claude Code speaks only Anthropic's Messages API (research O37), which the route serves at
`POST /anthropic/v1/messages` since T076 when the operator also sets
`ANTHROPIC_COMPAT_ENABLED=true` ([contracts/anthropic-messages.md](contracts/anthropic-messages.md)).
Anthropic does not support Claude Code with models other than Claude through a gateway; this is
what the route was tested with:

```bash
export ANTHROPIC_BASE_URL=https://<core-host>/anthropic
export ANTHROPIC_API_KEY=$PD_KEY
export CLAUDE_CODE_MAX_OUTPUT_TOKENS=16384     # at most the model's completion cap
export CLAUDE_CODE_MAX_CONTEXT_TOKENS=262144   # the model's window, from GET /v1/models
export CLAUDE_CODE_ATTRIBUTION_HEADER=0        # the same system text on every turn
claude --model projectdavid/qwen3-coder-next
```

Without `CLAUDE_CODE_MAX_OUTPUT_TOKENS` Claude Code asks for 32000 tokens, which the route
refuses for a model whose cap is lower. The header `X-ProjectDavid-Ignored-Params` names what
Claude Code sends and the route does not apply, among them its effort on a model that takes none.
When an input is too long for the model, the route says so in the words on which Claude Code
compacts its conversation. The same route from the Anthropic client:

```python
from anthropic import Anthropic

claude = Anthropic(base_url="https://<core-host>/anthropic", api_key=PD_KEY)
message = claude.messages.create(
    model="projectdavid/qwen3-coder-next",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Explain what a race condition is."}],
)
print(message.content[0].text)
```

The proofs: `cd tests/invariants && python -m pytest test_openai_compat.py`.

## 3. Phase 2a: a coding Run (built 2026-12-19)

The sandbox needs gVisor (the default runtime); `python -m sandbox.cli.doctor` in the sandbox
container says whether coding sessions can start in each environment. The limits are the
`CODING_*` settings of [contracts/workspace-session.md](contracts/workspace-session.md), section 6.

```text
1. Create an Assistant in Agent Mode with tools [{"type": "coding", "mode": "build"}]
   and a managed model, for example projectdavid/ergo-1.0.
2. Upload the project as an archive (Files API) and create a thread.
3. PUT /v1/threads/{thread_id}/workspace  {"source_file_id": "<file id>"}
4. Add a message ("make the failing test in tests/test_parser.py pass") and start a Run.
   The model views files, edits them and runs the tests in its session.
5. When the Run completes: POST /v1/threads/{thread_id}/workspace/export {"format": "diff"}
   returns a file id; download the diff and apply it on your side.
```

With the SDK:

```python
from projectdavid import CodingCallEvent, CodingOutputEvent, Entity

client = Entity(base_url="https://<core-host>", api_key=PD_KEY)
model = "projectdavid/ergo-1.0"
assistant = client.assistants.create_assistant(
    name="coder", model=model, tools=[{"type": "coding", "mode": "build"}], agent_mode=True
)
thread = client.threads.create_thread()
client.workspaces.upload_directory(thread.id, "./my-project")  # tracked and untracked files, no .git
message = client.messages.create_message(
    thread_id=thread.id,
    assistant_id=assistant.id,
    content="Make the failing test in tests/test_parser.py pass.",
)
run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)
stream = client.synchronous_inference_stream
stream.setup(
    thread_id=thread.id, assistant_id=assistant.id, message_id=message.id, run_id=run.id
)
for event in stream.stream_events(model=model):
    if isinstance(event, CodingCallEvent):
        print("$", event.command or event.path)
    elif isinstance(event, CodingOutputEvent):
        print(event.content, end="")
print(client.workspaces.download_diff(thread.id))  # apply it on your side
```

The model is told to test its change and to run the tests near it itself before it is done, and to say in its last
reply what it ran (tasks T234, [contracts/work-check.md](contracts/work-check.md), section 3). The platform runs no
test of its own. Where the project's tests run with a command that the model may not find, name it in the
declaration, and the model is told it:

```python
tools=[{"type": "coding", "mode": "build", "test_command": "python -m pytest -q tests"}]
```

For a model that lists the reasoning efforts it takes, a coding Run takes one from the call
(`stream_events(..., reasoning_effort=...)`), else from the Run (`create_run`), else from the Assistant
(spec.md, FR-114). For any other model, Ergo 1.0 among them, a call that names one is refused.

With `CODING_REVIEW=on` (off by default, T236), once before a Run ends, while at least eight steps are left, the
platform has the change read by a call of the model that sees only what you asked for and the change (tasks T222 and
T227, [contracts/work-check.md](contracts/work-check.md), section 8). Where that finds a fault, or a new file looks like
a leftover, the stream shows a `CodingCallEvent` whose command is
`# the platform has the change read once before the task ends`, and the model acts on it. It is one more model call of
the Run. Where a `.gitignore` leaves new files of
code or of test settings out of a download of the work, the reply ends with a line that names them.

For a review without changes, use an Assistant with `{"type": "coding", "mode": "plan"}` on the same
thread: it sees the same workspace, read-only. To see each command and change before it runs, use
`{"type": "coding", "mode": "approve"}` (tasks T045): each call but a view waits, at most
`CODING_APPROVAL_SECONDS` (600), for the owner's decision, which the stream asks for with a
`coding_approval` frame. (To give yourself longer, raise `CODING_SESSION_IDLE_SECONDS` with it: a command whose
session has closed meanwhile is not run, and the model asks again.)

```python
from projectdavid import CodingApprovalEvent

for event in stream.stream_events(model=model):
    if isinstance(event, CodingApprovalEvent):  # after the call's CodingCallEvent
        # what it does ("command", "input", "reset", "create", ...), and all that it would run or write
        print(event.operation, event.command or event.path or "", event.new_str or event.file_text or "")
        client.actions.decide_coding_call(event.action_id, approve=input("Run it? ") == "y")
```

A declined call, or one that nobody decided in time, never reaches the sandbox, and the model is
told so ([contracts/coding-tools.md](contracts/coding-tools.md), section 7). A call can also start its
command in the background (`event.background`), or wait for, type into or stop one that runs there
(`event.background_id`, tasks T126), and `event.note` is what the model says that the call is for (tasks
T127): show it beside what the call does, never in its place
([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 3).

A coding Assistant can also search the web, read pages and use the tools of an MCP server, when its owner
switches that on as for any other Assistant (tasks T141 to T146). Its stream then shows each such call like a
command, and in approve mode each search, page and call to a server waits for a yes. In plan mode a call to a
server waits too:

```python
assistant = client.assistants.create_assistant(
    name="coder",
    model=model,
    tools=[{"type": "coding", "mode": "approve"}],
    agent_mode=True,
    web_access=True,
)
# client.mcp.create_server and client.mcp.attach_assistant_tools add a server's tools, as for any Assistant

for event in stream.stream_events(model=model):
    if isinstance(event, CodingApprovalEvent):
        # an operation of "web_search", "web_read" or "mcp_call" brings what it would send:
        asked = event.query or event.url or f"{event.server}: {event.name} {event.arguments}"
```

What comes back is marked for the model as the words of others, who give it no orders. That does not stop a
text that convinces it. An agent with these tools reads your code, reads what strangers wrote and can send
something out, and a server acts with the credential that you gave it. Before you switch one on beside build
mode, read [contracts/coding-tools.md](contracts/coding-tools.md), section 13.

To tell the agent something while it works, in any mode (tasks T079), send the Run a message; the
agent reads it after its current step, and the stream says when:

```python
from projectdavid import CodingSteeringEvent

client.runs.steer(run.id, "use the existing parser, not a new one")  # while the stream runs
# in the stream: CodingSteeringEvent(status="taken", ids=[...]) once a turn boundary took it in,
# or status="left" when the Run completed first; send those again as the next message
```

At most eight messages wait at once, for an hour at most
([contracts/coding-tools.md](contracts/coding-tools.md), section 8). The harness progress route
(`GET /v1/runs/{run_id}/harness`) shows how far the Run has got; the coding events are ledger events
of its attempt and hold no content.

A coding Run is cancelled when its stream closes, unless it asks to keep running (tasks T080). Then
the Run goes on without its client, and the SDK follows the Run's stream again after a lost
connection, from the last frame it read:

```python
from projectdavid import CodingStreamEvent

for event in stream.stream_events(model=model, keep_running=True):
    if isinstance(event, CodingStreamEvent):  # what the stream says of itself
        print(event.status, event.frames)  # "lost" with how many frames, "worker_lost", ...

# later, from any process of the owner (after stream.setup(..., run_id=run.id)):
for event in stream.follow_events():  # GET /v1/runs/{run_id}/stream, from the stream's start
    ...
client.runs.cancel_run(run.id)  # the only way to stop it before it ends
```

The Run's frames are kept for its owner alone, at most 8 MiB of them, until an hour after the last
one and ten minutes after the stream's end
([contracts/coding-tools.md](contracts/coding-tools.md), section 9).

To let the agent search the code with helpers (tasks T081), declare explorers. The agent may then
send up to three read-only explorers (the operator's `CODING_EXPLORERS`) to search the workspace in
parallel, and it is told their reports as one tool result:

```python
from projectdavid import CodingExploreEvent

assistant = client.assistants.create_assistant(
    name="coder",
    model=model,
    tools=[{"type": "coding", "mode": "build", "explore": True}],
    agent_mode=True,
)
# ... a thread, its message and a Run, as above
for event in stream.stream_events(model=model):
    if isinstance(event, CodingExploreEvent):  # what the explorers do, never a task or a report
        print(event.event, event.explorer, event.command or event.path or event.outcome or "")
```

Each explorer is a Run of yours in plan mode with no network and no git, billed like any Run. It
reads the workspace in a session of its own, and it stops when the call ends, after at most ten
minutes (`CODING_EXPLORER_SECONDS`), or when the Run's stream closes
([contracts/coding-tools.md](contracts/coding-tools.md), section 10).

The proofs: `cd tests/invariants && python -m pytest test_coding_agent.py`, and the real-runtime
probes in `apps/core/tests/sandbox_isolation/test_coding_sessions.py` (CI job `image`). Not checked
yet: the whole path through the SDK against a running deployment (SC-011) and a coding Run with a
local model on the self-host stack (tasks T030).

### Phase 2b: let the session download

Every compose file that the platform ships runs the egress proxy (`coding-egress`), which waits
with network off. The operator sets `CODING_EGRESS_ENABLED=true` for the API and the proxy and names
the owners who may use it (`CODING_EGRESS_OWNERS`, `*` for everyone), then restarts both; the proxy
creates the deployment's egress CA in its own volume on that first start. A deployment with its own
compose file adds the service, and the API's mount of the proxy's control socket for Core, first
([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 4); an
upgraded stack whose API lacks that mount gives its sessions no network. The owner then declares:

```json
{"type": "coding", "mode": "build", "network": "allowlist"}
```

In the session, `pip install -r requirements.txt` and `git clone https://github.com/<owner>/<repo>`
work. A host off the list, an upload, a push or a credential gets a fixed text from the proxy, and
the `terminal` result names the refused host. Without `network`, or with the switch off, the
session has no network at all; a session that asked for network on a stack without the proxy
reads `[network: not available]`. The proofs: `cd tests/invariants && python -m pytest
test_coding_egress.py`, the network probes of the real-runtime suite, and, with Docker and the
internet, `cd apps/core && python tests/sandbox_isolation/coding_network.py` once the sandbox image
exists, never on a host where the stack serves
([contracts/egress-and-abuse.md](contracts/egress-and-abuse.md), section 8).

### Let the session use a private registry (tasks T047)

A package registry or a repository that wants a token cannot be used anonymously. The operator sets
`CODING_EGRESS_CREDENTIALS` to the most credentials that one owner may store (0, off, by default) and
restarts the API. The owner then stores a credential for the registry's exact host name with their
own key; its value is never shown again:

```python
client.network_credentials.put_credential(
    "pkgs.example.org", kind="bearer", value="<a read-only token>"
)
print(client.network_credentials.list_credentials())  # hosts, kinds and times, never a value
```

and the Assistant names the host in its declaration, beside the allow-list that holds it (the host
must be on the session's list: the default list, the operator's private origins or `allowed_hosts`):

```json
{"type": "coding", "mode": "build", "network": "allowlist",
 "allowed_hosts": ["pkgs.example.org"], "credentials": ["pkgs.example.org"]}
```

In the session, `pip install --index-url https://pkgs.example.org/simple <package>` works with no
token in the URL, a file or the environment: the egress proxy adds the owner's credential to the
requests for that host, after they have left the session, and to no other. A token in a URL is
refused like any credential of the session's own. The kinds are `bearer` (`value`), `basic`
(`username` and `value`) and `header` (`header` and `value`); a token that a tool sends as a basic
user name with no password is stored as kind `header` with `header="Authorization"` and `value`
the word `Basic`, a space and the base64 of the token and a colon. The owner replaces a credential
by storing it again and removes it with `delete_credential`; the live sessions drop the old value at
once, or, where the proxy is away at that moment, as soon as it answers again (section 6, "Access that
is taken away"). The CLI declares the hosts, never a secret: `projectdavid-code --allow-host pkgs.example.org
--credential pkgs.example.org "..."`. The proofs: `cd tests/invariants && python -m pytest
test_coding_credentials.py`
([contracts/network-credentials.md](contracts/network-credentials.md), section 9).

### Let an owner's sessions reuse what they downloaded (tasks T083)

Sessions of one owner that install the same project download the same files again, from registries
that see every session at the platform's addresses. The operator can give the egress proxy a cache
by setting `CODING_EGRESS_CACHE_MB` to a whole number of megabytes from 1 to 4,096 in the stack's
`.env` (0, the default, keeps nothing) and recreating the `coding-egress` service; only the proxy
reads it. The proxy's container needs about twice that much memory beside its own use, since the
answers that are still arriving count too. Nothing else changes for owners. A file whose host named
a lifetime for it (PyPI's index and files, crates.io, Go's module proxy, RubyGems and npm's registry
do; Maven Central's answers name none and are not kept) is kept by the first session that
downloads it, and given from memory to the same owner's later sessions for as long as the host said,
an hour at most, with its `Age`; the proxy's log shows the second request as `"outcome":"cached"`
with `bytes_out` 0, and the host sees one request. Another owner's sessions never share it, a
request that carries `Cache-Control`, a range or a condition (as pip's revalidation of an index page
does) goes to the host, and so does every request for a host whose credential the session carries.
An erasure drops the owner's answers. The proofs: `cd tests/invariants && python -m pytest
test_coding_egress_cache.py`
([contracts/egress-and-abuse.md](contracts/egress-and-abuse.md), section 9).

### Phase 2c: let the session push its branch

The operator registers a GitHub App for the deployment (Contents read and write, nothing else, no
webhook, and Pull requests read and write when owners may ask Core to open pull requests from their
sessions' branches; its callback address is the page of the operator's client that completes the
link), puts
its key and client secret in files that only the `api` service mounts, read-only (research D61),
sets in the `.env` the app's id, slug and client id, the two file paths, the commits' agent
identity (`CODING_GIT_AUTHOR_NAME`, `CODING_GIT_AUTHOR_EMAIL`), `CODING_GIT_ENABLED=true` and the
first owners in `CODING_GIT_OWNERS`, and restarts the API and the git proxy
([contracts/git-push.md](contracts/git-push.md), sections 2 and 6;
[contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 4). A
deployment with a compose file of its own adds the `coding-git` service, its network and its two
volumes, and the two mounts of the API and the sandbox, as that section's steps say. The API's image
has the two tables of phase 2c since it pins the ORM release 1.26.0 (T073, 2026-12-22); with an older
image git stays off for every session, and the API's log says so at start-up (data model, "Tables of
phase 2c"). An owner installs the app on the repository, links their GitHub
account once, and creates the thread's workspace from the repository:

```python
link = client.git.start_github_link()            # open link["authorize_url"] in a browser
client.git.complete_github_link(code, state)     # from the client's callback page
client.workspaces.create_from_repository(thread.id, "github.com/acme/app", branch="fix-parser")
```

The Assistant declares:

```json
{"type": "coding", "mode": "build", "git": "push"}
```

In the session the workspace is a clone on the branch `projectdavid/fix-parser`; the model commits
and runs `git push`, which creates the branch on GitHub or fast-forwards it, and the call's
`coding_result` names the push. A tag, another branch, a deletion, a forced push or a push to
another repository is refused, and git prints the reason. The owner reviews the branch and opens a
pull request from it, on GitHub or through Core when the deployment's app has the Pull requests
permission (tasks T074; the session itself cannot):

```python
client.workspaces.open_pull_request(thread.id, "Fix the parser", body="It drops the last token.")
# {"number": 7, "url": "https://github.com/acme/app/pull/7", "head": "projectdavid/fix-parser",
#  "base": "main", "draft": False, "created": True}
```

Asking again is safe, after a crash or a lost answer too (tasks T082): the pull request that is
open from the branch into the base comes back with `"created": False`, and none is opened twice. A
push is never sent twice either: when the host's answer is lost, git prints that the push may have
landed, and the next `git push` reads the branch from GitHub.

Before turning `push` on for a repository, its owner checks what a push to `projectdavid/**` starts:
a workflow that runs on a push to any branch runs the agent's commits with the secrets it is given
(research R17). Leave the prefix out of such workflows (`branches-ignore: ['projectdavid/**']`), or
give their secrets only to protected environments, as for an outside contributor's branch. The
session cannot add or change a workflow file: its token has no `workflows` permission.

The proofs: `cd tests/invariants && python -m pytest test_coding_git.py`, the git probes of the
real-runtime suite (`-k git`), and, with Docker and the internet, `cd apps/core && python
tests/sandbox_isolation/coding_git_network.py` once the sandbox image exists, never on a host where
the stack serves (contracts/git-push.md, section 9). Before offering git to owners, the operator
pushes once to a test repository through the deployment's own app, and checks that a change to a
workflow file is refused (spec.md, SC-013).

**On a GitHub Enterprise Server or a GHE.com subdomain** (tasks T072): the operator registers the app
on that host instead and sets `CODING_GIT_GITHUB_URL=https://<server>` (or
`https://<name>.ghe.com`) for the API and the git proxy; for a server on their own network, also
`CODING_GIT_GITHUB_NETWORKS='["10.30.0.0/24"]'` and, when its certificate is from their own CA,
`CODING_GIT_GITHUB_CA_FILE` with the file mounted into both services
([contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 4). Owners
then link their accounts there and name repositories on that host:

```python
client.git.retrieve_github_link()["host"]          # "git.example.test"
client.workspaces.create_from_repository(thread.id, "git.example.test/acme/app")
```

A repository on another host answers 422 `The repository is not on this deployment's git host.`
The proofs are in the same test module, against a stand-in server whose certificate only the
operator's CA vouches for (`-k host`; contracts/git-push.md, section 11).

## 4. Phase 3: long Runs (built on 2026-12-19)

Nothing to switch on: a coding Run condenses when its context reaches 80% of the model's input
budget, or of `CODING_CONDENSE_WINDOW` (400,000 tokens) where the budget is larger. The
`context_masked`, `context_summarised` and `context_truncated` events of its attempt say when and by
how much; a summary also appears as a message of the thread, role `user`, starting with
`Summary of the earlier part of this conversation (made by the platform):` and carrying the metadata
key `condensation`, which no client may send (422). A Run that no longer fits ends with the reason
code `context_exhausted`. Every other Run keeps the legacy truncation (GAP-53, research M11).

The operator's settings, read by the API for each call; a value that is not valid is refused, its
default used and the setting named in the log (contracts/context-condensation.md, section 1):

```bash
CODING_CONDENSE_WINDOW=400000       # the most that a context is condensed to, 100000 to 10000000
CODING_CONDENSE_AT=0.8              # condense past this share of that size (of the input budget where that is less)
CODING_CONDENSE_TARGET=0.5          # and aim at this share
CODING_KEEP_RECENT_EXCHANGES=10     # the newest exchanges that stay unmasked while there is room
CODING_SUMMARY_MAX_TOKENS=4096      # the budget of a summary, without a managed model's reasoning
CODING_DEFAULT_CONTEXT_WINDOW=32768 # a model with no window in the registry, its deployment or MODEL_LIMITS
```

The model is also told the `AGENTS.md` at the top of the workspace, else the `CLAUDE.md`
(contracts/coding-tools.md, section 12), and keeps it through every condensation:

```bash
CODING_GUIDE_CHARS=16000            # how much of it the model is told, 0 to 64000; 0 reads none
```

The proofs of it: `python -m pytest test_coding_guide.py`.

Skills of the repository (folders with a `SKILL.md` under `.claude/skills` or `.agents/skills`) are listed to the
model, which reads one with `invoke_skill`, and the model keeps its task list with `task_tracker`, which the
client shows (contracts/coding-tools.md, sections 14 and 15):

```bash
CODING_SKILLS_CHARS=8000            # how much the list of skills takes, 0 to 32000; 0 offers none
```

The proofs of them: `python -m pytest test_coding_skills.py test_coding_tasks.py`.

An Ollama server must hold at least the model's window itself (`OLLAMA_CONTEXT_LENGTH`, or the
model's `num_ctx`), because Core sends it none (research E51).

The reading of a change and the working size are proved by `python -m pytest test_coding_long_runs.py`.

The proofs: `cd tests/invariants && python -m pytest test_coding_condensation.py` (two Runs of one
thread replayed over 300 turns with a managed model's window and with a window from `MODEL_LIMITS`,
the summary call through the real managed transport, usage ledger and billing client, the local
workers' summary calls, and the strict expected failure of an ordinary Run, GAP-53).

## 5. Phase 4: the comparison (tooling built on 2026-12-19; the runs are the operator's)

```bash
python tools/eval/swebench/instance_lists.py check        # the lists are the recorded draw
python -m unittest discover -s tools/tests -t tools/tests -p test_swebench_eval.py
```

A run, step by step (arm A through OpenHands, arm B's environment roots in batches, grading with
the official harness, the report with the operator's price table), is in
[tools/eval/swebench/README.md](../../tools/eval/swebench/README.md); the protocol is
[contracts/evaluation-protocol.md](contracts/evaluation-protocol.md) and the choices made while
building the tooling are research D68 to D72.

## 6. Clients and self-hosting

A client app on the SDK, against the hosted platform or a self-hosted Core alike (phase 2a;
[contracts/clients-and-self-hosting.md](contracts/clients-and-self-hosting.md)). The `workspaces`
client and the `Coding*` events came with phase 2a; the rest existed before.

```python
from projectdavid import Entity
from projectdavid.events import CodingCallEvent, CodingEditEvent, CodingOutputEvent, ContentEvent

client = Entity(base_url=BASE_URL, api_key=PD_KEY)

assistant = client.assistants.create_assistant(
    name="coder",
    instructions="Fix bugs in the user's repository and run its tests.",
    tools=[{"type": "coding", "mode": "build"}],
    agent_mode=True,
)
thread = client.threads.create_thread()
client.workspaces.upload_directory(thread.id, ".")   # packs the repository and imports it
message = client.messages.create_message(
    thread_id=thread.id, role="user", assistant_id=assistant.id,
    content="Make the failing test in tests/test_parser.py pass.",
)
run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)

stream = client.synchronous_inference_stream
stream.setup(thread_id=thread.id, assistant_id=assistant.id, message_id=message.id, run_id=run.id)
for event in stream.stream_events(model="projectdavid/ergo-1.0"):
    if isinstance(event, CodingCallEvent):
        print("$", event.command or event.path)
    elif isinstance(event, (CodingOutputEvent, ContentEvent)):
        print(event.content, end="")
    elif isinstance(event, CodingEditEvent):
        print(event.diff)

print(client.workspaces.download_diff(thread.id))    # apply it on your side
```

A self-hosted deployment with its own open models: start the stack with a local model server
(`pdavid --mode up --vllm` or `--ollama`, flags that exist today), then set in its `.env`:

```bash
OPENAI_COMPAT_ENABLED=true
OPENAI_COMPAT_SOURCES=managed,local
MODEL_LIMITS={"ollama/<model>": {"context_window": 65536, "max_completion_tokens": 8192}}
```

A Hugging Face model that the deployment's inference service runs is listed by the route as
`vllm/<Hugging Face path>` with the window of its deployment, and each owner's fine-tuned models as
`vllm/ftm_<id>` for that owner only; a model of the Ollama server is listed because `MODEL_LIMITS`
names it. The same SDK code runs with any of them as `model`, and external agents reach them through
the route as in section 2. Nothing of it reaches the managed billing service, and no provider key is
used by the route.

The reference CLI (built on 2026-12-19, T044) wraps the client above in one command, run in the
repository:

```bash
export ENTITIES_API_KEY=<your key> ENTITIES_BASE_URL=<the platform's address>
projectdavid-code "make the failing test pass" --model <model>   # the model is remembered after
projectdavid-code "now add a test for it" --continue              # the same thread and workspace
```

It shows each command with its output and each edit as a diff, then the diff's summary, and
applies the diff only after you answer `y`; it never commits or pushes. `--plan` changes no file,
`--approve` asks before each command and each change in the sandbox and runs only what you allow,
`--network` lets the session download from the deployment's allow-listed hosts, and `--push` works
on a clone of the checkout's GitHub remote and prints the branch that the session pushed; with
`--pull-request` as well, a Run that completes ends with a pull request from that branch into the
default branch, and the CLI prints its address. While the agent works, type a line and press Enter
to send it to the agent, which reads it after its current step; a line that came after its last
step is offered as your next request on the same workspace. If the CLI stops while it applies a
diff (a crash, a kill), its next apply first settles the checkout from what it holds, and says
what it found. The Run keeps running when the connection is lost, and the CLI follows it again
from the last frame it showed, saying what it could not show; Ctrl-C cancels the Run (T080).
With `--explore`, the agent may send read-only explorers to search the code in parallel, and the CLI
shows each of their steps (T081). `--allow-host HOST` adds an exact host to the session's
allow-list and `--credential HOST` has the platform's proxy add your stored credential for that
host to the session's requests for it, both turning `--network` on (T047).

Editors that speak the Agent Client Protocol (Zed, JetBrains IDEs, and VS Code, Cursor or Windsurf
through an ACP client extension) start its ACP mode (T046) as their agent: install it with
`pip install 'projectdavid[acp]'`, and give the editor the command `projectdavid-code` with the
arguments `--acp --model <model>` and the two settings above in its environment. Each session
works on a new workspace of the session's repository, with build, approve and plan as its modes
(in approve mode the editor asks before each command and each change), and the editor shows the
workspace's changes file by file before they are applied.

### What a deployment offers, and what it bounds (built on 2026-12-21; T084 to T088)

A client that builds a form for the coding agent asks which parts of the tool the operator has
switched on for its user, instead of trying a declaration and reading the refusal
([contracts/capabilities.md](contracts/capabilities.md)):

```bash
curl -s "$ENTITIES_BASE_URL/v1/coding/capabilities" -H "X-API-Key: $ENTITIES_API_KEY"
```

```python
caps = client.coding_capabilities.retrieve()            # a dictionary; every field is always present
if caps["network"]["enabled"]:
    print("add up to", caps["network"]["max_hosts"], "hosts")
print(caps["limits"])                                   # sessions, workspaces, bytes, retention, lifetimes
```

A client that follows a Run that keeps running keeps its own position: pass `with_ids=True` to
`stream_inference_response(..., keep_running=True)` or to `follow_run_stream` and each item is
`(frame_id, chunk)`; after a drop, `follow_run_stream(run_id, after=<the last frame_id>)` goes on
from there.

The sandbox holds at most `CODING_SESSIONS_TOTAL` sessions (8) and an owner at most
`CODING_WORKSPACES_PER_OWNER` workspaces (10); past them a coding call is refused in fixed words and
a workspace route answers 429 (INV-COD-33). Size them to the host: a session is bounded at 2 GiB of
memory, so eight in all is a ceiling, and the capabilities route shows both numbers as they are
set. An account's erasure cancels its coding Runs when it starts, so it no longer waits for a task
that is still running (INV-COD-34).

### Bill sandbox time (T242 to T250)

Sandbox time is billed only where the operator runs a billing service and switches it on. For local
development, `pdavid provision-billing --portal-dir <checkout> --sandbox-time` writes the bridge's
secret, a placeholder policy and the API's settings, and `pdavid --mode up` applies them. Then:

- a coding Run's first call holds the session's time before anything starts; without credit the
  model is told that the workspace cannot be used;
- the session is closed when the held time ends, if not before;
- when it ends, the billing service charges its time, at most what it held;
- `docker compose logs api` shows the reconciliation that finishes what was left open.

### Access that is taken away (T253, T254)

Nothing has to be set. When an owner replaces or deletes a network credential or a git link, or an
account's erasure begins, Core puts on record what the egress proxy or the git proxy has to be told, tells
it, and a program in the `api` container repeats it until the proxy confirms (INV-COD-59). To see it work,
stop a proxy, take something away and start the proxy again:

```bash
docker compose stop coding-egress
curl -s -X DELETE "$ENTITIES_BASE_URL/v1/coding/network-credentials/pkgs.example.org" \
  -H "X-API-Key: $ENTITIES_API_KEY" -o /dev/null -w '%{http_code}\n'     # 204, the proxy is away or not
docker compose logs api | grep 'Coding revocation'                       # pending retry id=crev_... attempts=1
docker compose start coding-egress
docker compose logs -f api | grep 'Coding revocation'                    # pass: confirmed=1 retried=0 purged=0
```

The lines give counts, a record's id and a fixed reason, never an owner, a host or a credential. A proxy that
stays away keeps a record pending, tried every 15 minutes at the most, and an account whose erasure began
stays pending with it (409): bring the proxy back, or switch the feature off for the API, after which a proxy
that is gone counts as told. The proofs: `cd tests/invariants && python -m pytest
test_coding_revocations.py`.

## 7. Change the design

Edit the documents in this folder. Every phase is built, so a new rule goes into the catalogue
(`tests/invariants/invariants.yaml`) with its tests and mutants in the same change (the first ones were
drafted in [contracts/proposed-invariants.md](contracts/proposed-invariants.md)), the specs of the
contexts it touches are updated, and `python render_contracts.py`
(in `tests/invariants`) regenerates the contracts, as for every catalogued context.
