
# projectdavid — Python SDK

[![PyPI](https://img.shields.io/pypi/v/projectdavid)](https://pypi.org/project/projectdavid/)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](https://polyformproject.org/licenses/noncommercial/1.0.0/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![Lint, Test, Tag, Publish Status](https://github.com/frankie336/projectdavid/actions/workflows/test_tag_release.yml/badge.svg)](https://github.com/frankie336/projectdavid/actions/workflows/test_tag_release.yml)

The `projectdavid` package is the Python SDK for Project David.

It provides Python interfaces for working with Project David resources including assistants, threads, messages, runs, inference streams, tools, files, vector stores, and Scratchpads.

The SDK communicates with a running Project David platform instance and provides validated client objects over the platform HTTP APIs.

---

## Installation

```bash
pip install projectdavid
```

Requirements:

```text
Python 3.10+
A running Project David platform instance
A Project David API key
```

---

## Client

Create an SDK client with `Entity`:

```python
from dotenv import load_dotenv
from projectdavid import Entity

load_dotenv()

client = Entity()
```

`Entity` reads your Project David API key from `ENTITIES_API_KEY` and the address of the Project David API from `ENTITIES_BASE_URL`. Both can also be given to it: `Entity(base_url=..., api_key=...)`.

A local platform deployment commonly exposes the API at:

```text
http://localhost:80
```

---

## SDK Resources

`Entity` exposes resource clients for the major Project David API surfaces.

Typical interfaces include:

```text
client.assistants
client.threads
client.messages
client.runs
client.files
client.vectors
client.scratchpads
client.tools
client.synchronous_inference_stream
client.provider_keys
client.usage
```

These clients provide Python methods over the corresponding platform resources.

---

## Quick Start

```python
from dotenv import load_dotenv
from projectdavid import ContentEvent, Entity

load_dotenv()

client = Entity()

MODEL = "projectdavid/ergo-1.0"

# ------------------------------------------------------------------
# Create an assistant
# ------------------------------------------------------------------

assistant = client.assistants.create_assistant(
    name="my_assistant",
    model=MODEL,
    instructions="You are a helpful AI assistant.",
)

# ------------------------------------------------------------------
# Create a thread
# ------------------------------------------------------------------

thread = client.threads.create_thread()

# ------------------------------------------------------------------
# Add a user message
# ------------------------------------------------------------------

message = client.messages.create_message(
    thread_id=thread.id,
    role="user",
    content="Tell me about the latest trends in AI.",
    assistant_id=assistant.id,
)

# ------------------------------------------------------------------
# Create a run
# ------------------------------------------------------------------

run = client.runs.create_run(
    assistant_id=assistant.id,
    thread_id=thread.id,
)

# ------------------------------------------------------------------
# Configure inference
# ------------------------------------------------------------------

stream = client.synchronous_inference_stream

stream.setup(
    thread_id=thread.id,
    assistant_id=assistant.id,
    message_id=message.id,
    run_id=run.id,
)

# ------------------------------------------------------------------
# Stream the response
# ------------------------------------------------------------------

for event in stream.stream_events(model=MODEL):
    if isinstance(event, ContentEvent):
        print(event.content, end="", flush=True)
```

`projectdavid/ergo-1.0` is a managed model: the operator of the platform serves it and charges your credit. A model on your own account at a provider needs the provider's key as well, see [Authentication](#authentication).

See the [Quick Start guide](https://docs.projectdavid.co.uk/docs/sdk-quick-start) for the event-driven interface, tool calling, and additional usage examples.

---

## Authentication

Project David distinguishes between platform authentication and model-provider authentication.

Your Project David API key says who you are. The client sends it with every request, and it is no key of a model provider.

A provider key pays a model provider for the models that you use on your own account there. Managed models need none and refuse one. Register a provider key once; Project David stores it encrypted and never shows it again:

```python
import os

key = client.provider_keys.create(
    provider="together-ai",
    api_key=os.environ["TOGETHER_API_KEY"],
    name="Together",
)
```

and name it by its id when you run a model of that provider:

```python
OWN_MODEL = "together-ai/openai/gpt-oss-120b"

message = client.messages.create_message(
    thread_id=thread.id,
    role="user",
    content="And what is new in robotics?",
    assistant_id=assistant.id,
)
run = client.runs.create_run(
    assistant_id=assistant.id,
    thread_id=thread.id,
    model=OWN_MODEL,
)
stream.setup(
    thread_id=thread.id,
    assistant_id=assistant.id,
    message_id=message.id,
    run_id=run.id,
    provider_key_id=key.id,
)
for event in stream.stream_events(model=OWN_MODEL):
    if isinstance(event, ContentEvent):
        print(event.content, end="", flush=True)
```

---

## Logging

The SDK logs through Python's `logging`, under the name `projectdavid`, and prints nothing. A program that sets up no logging sees the SDK's warnings and errors on standard error. To see each step, or less, set it up as for any library:

```python
import logging

logging.basicConfig(level=logging.INFO)
logging.getLogger("projectdavid").setLevel(logging.WARNING)  # only this library's warnings
```

At `INFO` a line says what was done and for which id. At `DEBUG` lines can hold whole requests and answers, conversations included.

---

## Assistants

Assistants define model configuration, instructions, and available tools.

```python
assistant = client.assistants.create_assistant(
    name="research_assistant",
    model="projectdavid/ergo-1.0",
    instructions="Research the requested topic and report your findings.",
)
```

Platform tools can be attached through the assistant tool definition.

For example:

```python
assistant = client.assistants.create_assistant(
    name="research_assistant",
    model="projectdavid/ergo-1.0",
    instructions="Research the requested topic and record useful findings.",
    tools=[
        {"type": "web_search"},
        {"type": "scratchpad"},
    ],
)
```

The full platform-tool definitions are resolved by the runtime.

---

## Threads

Threads provide persistent conversational state.

```python
thread = client.threads.create_thread()
```

A thread can be used across multiple messages and runs.

---

## Messages

Messages are created against threads.

```python
message = client.messages.create_message(
    thread_id=thread.id,
    role="user",
    content="Explain the current architecture.",
    assistant_id=assistant.id,
)
```

Messages provide the conversational input associated with a run.

---

## Runs

Runs associate an assistant with a thread for an inference operation.

```python
run = client.runs.create_run(
    assistant_id=assistant.id,
    thread_id=thread.id,
)
```

The returned run ID is used when configuring inference and correlating streamed events.

---

## Streaming

Project David exposes inference as a structured stream.

The SDK supports both lower-level chunk streaming and typed event streaming.

A stream is configured with:

```python
stream = client.synchronous_inference_stream

stream.setup(
    thread_id=thread.id,
    assistant_id=assistant.id,
    message_id=message.id,
    run_id=run.id,
)
```

with `provider_key_id` besides where the model is on your own provider key. Chunk-based consumption:

```python
for chunk in stream.stream_chunks(model=MODEL):
    print(chunk)
```

A failed run ends its stream with a chunk of the type `error`, whose `code` says what failed where that is known.

The event-driven interface exposes structured events for different parts of the inference lifecycle.

Depending on the run, these can include:

```text
ContentEvent
ReasoningEvent
ToolCallRequestEvent
WebStatusEvent
ResearchStatusEvent
ScratchpadEvent
CodeExecutionOutputEvent
CodeExecutionGeneratedFileEvent
```

See the [Stream Contract](https://docs.projectdavid.co.uk/docs/sdk-stream-contract) for the current wire and SDK event definitions.

---

## Platform Tools

Project David includes runtime-managed tools that can be attached to assistants.

They are:

```text
code_interpreter
computer
file_search
web_search
scratchpad
```

A tool is declared using its placeholder definition:

```python
assistant = client.assistants.create_assistant(
    name="tool_assistant",
    model="projectdavid/ergo-1.0",
    instructions="Use the available tools when required.",
    tools=[
        {"type": "code_interpreter"},
    ],
)
```

The runtime expands the placeholder into the full platform tool definition when the run is executed.

---

## Function Calling

Assistants can also use application-defined function tools.

Function tools allow the model to request operations implemented by the application rather than by the Project David platform itself.

See the [Function Calls documentation](https://docs.projectdavid.co.uk/docs/12_sdk-function-calls) for the tool schema and execution flow.

---

## MCP Tools

Project David supports MCP-backed tools through the SDK and orchestration runtime.

MCP tools are discovered and executed through the platform tool infrastructure while preserving the normal Project David run and streaming model.

See the SDK MCP documentation for the current registration and execution interfaces.

Some MCP servers act for a person, such as Google's for Gmail, Drive and Calendar. The person signs in, in a browser:

```python
server = client.mcp.create_server(name="Gmail", url="https://gmailmcp.googleapis.com/mcp/v1self")
start = client.mcp.start_sign_in(
    server,
    redirect_uri="https://app.example/back",
    scopes=["https://www.googleapis.com/auth/gmail.readonly"],
)
print(start.authorization_url)  # open it in the person's browser
```

The browser then comes to your `redirect_uri` with `code`, `state` and `iss` in its address:

```python
signed_in = client.mcp.complete_sign_in(code=code, state=state, iss=iss)
```

From then on the person's agents use the server with that sign-in, and Core renews it. `client.mcp.retrieve_sign_in(server)`
says whether it still holds, and `client.mcp.sign_out(server)` ends it.

---

## Scratchpads

The SDK exposes Scratchpads as first-class resources.

```python
scratchpad = client.scratchpads.create_scratchpad(
    thread_id=thread.id,
)
```

Scratchpads provide persistent working state associated with a thread.

The resource client includes operations for:

```text
create_scratchpad
retrieve_scratchpad
retrieve_scratchpad_by_thread
list_scratchpads
update_scratchpad
delete_scratchpad

get_content
set_content
clear_content

append_entry
list_entries
clear_entries

clear_scratchpad
```

Scratchpads are also exposed to assistants through the `scratchpad` platform tool.

The model-facing runtime operations are:

```text
read_scratchpad
update_scratchpad
append_scratchpad
```

These two interfaces serve different purposes:

```text
ScratchpadsClient
    → application-facing resource API

scratchpad platform tool
    → model-facing runtime API
```

---

## Deep Research

Deep Research uses Project David's delegated-worker orchestration. It is a setting of the assistant and not a platform tool: create the assistant with `deep_research=True`.

A supervisor can delegate research tasks to ephemeral workers, while shared Scratchpad state provides coordination between the supervisor and workers.

The public client consumes the parent run stream.

Worker events that form part of the public stream contract are relayed back through the parent run.

These include:

```text
ScratchpadEvent
WebStatusEvent
ContentEvent
ReasoningEvent
ResearchStatusEvent
```

Raw worker tool-call mechanics remain internal to the orchestration runtime.

---

## Web Search

The `web_search` platform tool provides web research operations to assistants.

The runtime can expose operations including:

```text
perform_web_search
read_web_page
search_web_page
scroll_web_page
```

Web tool lifecycle activity is streamed as `WebStatusEvent`.

For example:

```text
running
success
warning
error
```

See the platform-tool documentation for the detailed web-search contract.

---

## Code Interpreter

The `code_interpreter` platform tool provides a Python execution environment that assistants can use for analysis and file generation.

Attach it to an assistant with:

```python
assistant = client.assistants.create_assistant(
    name="analysis_assistant",
    model="projectdavid/ergo-1.0",
    instructions="Use Python when useful.",
    tools=[
        {"type": "code_interpreter"},
    ],
)
```

Code execution can emit stream events for candidate code, execution output, and generated files.

See the [Code Interpreter documentation](https://docs.projectdavid.co.uk/docs/sdk-code-interpreter) for the streaming contract.

---

## Coding Agent CLI

`projectdavid-code` asks the platform's coding agent to change the repository you are in. The work runs in a sandbox on the platform; at the end you review its diff and apply it here. Nothing is committed or pushed from your machine.

```bash
export ENTITIES_API_KEY=<project_david_api_key>
export ENTITIES_BASE_URL=<platform_address>
projectdavid-code "make the failing test pass" --model <model>
```

| Option | What it does |
|---|---|
| `--plan` | plan mode: the agent reads and runs commands but changes no file |
| `--approve` | approve mode: the agent asks you before each command and each change, and runs only what you allow |
| `--network` | the session may download from the deployment's allow-listed hosts |
| `--continue` | carry on the last thread of this directory, its workspace and its conversation |
| `--push` | work on a clone of the checkout's GitHub remote; the session pushes its own branch |
| `-y`, `--yes` | apply the diff without asking |

The model is remembered after its first use (or set `PROJECTDAVID_CODE_MODEL`). Ctrl-C cancels the Run, and nothing is applied.

The command takes these settings from the environment that you start it in, never from a `.env` file. Start it as `projectdavid-code`, the program that pip installs, not as a module of the SDK.

While the agent works, type a line and press Enter to send it to the agent: it reads the line after its current step. A line that came after the agent's last step is offered as your next request on the same workspace. In code, `client.runs.steer(run_id, text)` sends such a message, and the Run's stream answers with a `CodingSteeringEvent` that names the messages it took in (`taken`) or did not take in before it ended (`left`).

For work of several steps the agent keeps a task list, which the command prints each time it changes; when the Run has ended it says which tasks are done and which are not. In code, a `CodingTasksEvent` carries the whole list. Skills of your repository (folders with a `SKILL.md` under `.claude/skills` or `.agents/skills`) are listed to the agent, which reads one when its task is one that the skill is for.

### In an editor

`projectdavid-code --acp` is the same agent for editors that speak the Agent Client Protocol (Zed, JetBrains IDEs, and others through ACP client extensions):

```bash
pip install "projectdavid[acp]"
```

Give the editor the command `projectdavid-code` with the arguments `--acp --model <model>`, and `ENTITIES_API_KEY` and `ENTITIES_BASE_URL` in its environment. Each session works on a new workspace of the session's repository, with build, approve and plan as its modes (in approve mode the editor asks you before each command and each change in the sandbox); the editor shows the workspace's changes file by file, and they reach your files only after you allow them.

---

## Files

The SDK includes clients for working with files managed by the Project David platform.

Files can be used by platform components such as file search, code execution, and other tools that operate on uploaded or generated content.

See the [Files documentation](https://docs.projectdavid.co.uk/docs/10_sdk-files).

---

## Vector Stores

Vector stores provide indexed document storage for retrieval workflows.

The SDK exposes vector-store operations independently from assistant and thread management.

See the [Vector Store documentation](https://docs.projectdavid.co.uk/docs/11_sdk-vector-store).

---

## Inference Providers

Project David separates orchestration from provider-specific inference. The first part of a model's name says who serves it:

| Model | Served by | Key |
|---|---|---|
| `projectdavid/…` | the operator of the platform, who charges your credit | none |
| `together-ai/…`, `hyperbolic/…`, `deepseek-ai/…` | the provider, who charges you | `provider_key_id` |
| `ollama/…`, `vllm/…` | the platform's own servers | none |

A run takes its model from the assistant, or from `create_run(model=...)`. Give the same name to `stream_events` or `stream_chunks`.

What you used is under `client.usage`:

```python
for group in client.usage.summary(group_by="model").groups:
    print(group.key, group.input_tokens, group.output_tokens)
```

The reference is [Inference: which model, whose key, who pays](https://github.com/project-david-ai/projectdavid-monorepo/blob/main/apps/core/docs/inference.md): the managed models and their limits, images, effort, what a call costs, failures and what to do about them, and the routes for programs that speak OpenAI's or Anthropic's API.

---

## Environment Variables

| Variable | Description |
|---|---|
| `ENTITIES_API_KEY` | your Project David API key |
| `ENTITIES_BASE_URL` | the address of the Project David API; `http://localhost:80/` where it is not set |

Example:

```env
ENTITIES_API_KEY=<project_david_api_key>
ENTITIES_BASE_URL=http://localhost:80
```

---

## Documentation

| Topic | Link |
|---|---|
| Full Documentation | [docs.projectdavid.co.uk](https://docs.projectdavid.co.uk/docs) |
| Quick Start | [SDK Quick Start](https://docs.projectdavid.co.uk/docs/sdk-quick-start) |
| Assistants | [Assistants](https://docs.projectdavid.co.uk/docs/sdk-assistants) |
| Threads | [Threads](https://docs.projectdavid.co.uk/docs/sdk-threads) |
| Messages | [Messages](https://docs.projectdavid.co.uk/docs/sdk-messages) |
| Runs | [Runs](https://docs.projectdavid.co.uk/docs/sdk-runs) |
| Inference | [Inference](https://docs.projectdavid.co.uk/docs/sdk-inference) |
| Tools | [Tools](https://docs.projectdavid.co.uk/docs/sdk-tools) |
| Function Calls | [Function Calls](https://docs.projectdavid.co.uk/docs/12_sdk-function-calls) |
| Code Interpreter | [Code Interpreter](https://docs.projectdavid.co.uk/docs/sdk-code-interpreter) |
| Files | [Files](https://docs.projectdavid.co.uk/docs/10_sdk-files) |
| Vector Store | [Vector Store](https://docs.projectdavid.co.uk/docs/11_sdk-vector-store) |
| Stream Contract | [Stream Contract](https://docs.projectdavid.co.uk/docs/sdk-stream-contract) |
| Providers | [Providers](https://docs.projectdavid.co.uk/docs/providers) |

The source documentation is maintained in:

[projectdavid_docs](https://github.com/project-david-ai/projectdavid_docs/tree/master/src/pages/sdk)

---

## Related Repositories

| Repository | Description |
|---|---|
| [projectdavid-core](https://github.com/project-david-ai/projectdavid-core) | FastAPI API and orchestration runtime |
| [projectdavid-platform](https://github.com/project-david-ai/projectdavid-platform) | Deployment and service packaging |
| [entities-common](https://github.com/project-david-ai/entities-common) | Shared validation models and utilities |
| [projectdavid_docs](https://github.com/project-david-ai/projectdavid_docs) | Project documentation |
| [entities_cook_book](https://github.com/project-david-ai/entities_cook_book) | Example integrations and tested usage patterns |

---

## License

[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0/)

You do not need a commercial licence to use this SDK with the hosted Project David service, including for
commercial work: the [Terms of Use](https://projectdavid.co.uk/terms) cover that. For any other commercial
use, contact [licensing@projectdavid.co.uk](mailto:licensing@projectdavid.co.uk).
