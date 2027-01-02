# Agents

## Assistants

An assistant holds an agent's settings: the model, the instructions and the tools that its Runs use. Only its owner
changes it.

### Create an assistant (Create)
`POST /v1/assistants`

Makes an assistant that belongs to your account. `tools` says what it may use: a tool of the platform by its type, or a
function of your own, which your program runs.

#### With web search

```json
{
  "name": "Research assistant",
  "model": "projectdavid/ergo-1.0",
  "instructions": "Answer in short paragraphs and name your sources.",
  "tools": [{"type": "web_search"}]
}
```

```python
assistant = client.assistants.create_assistant(
    name="Research assistant",
    model="projectdavid/ergo-1.0",
    instructions="Answer in short paragraphs and name your sources.",
    tools=[{"type": "web_search"}],
)
print(assistant.id)
```

```answer
{"description": "", "max_tokens": null, "meta_data": null}
```

#### With your documents

```json
{
  "name": "Handbook",
  "model": "projectdavid/ergo-1.0",
  "instructions": "Answer from the handbook alone.",
  "tools": [{"type": "file_search"}],
  "tool_resources": {"file_search": {"vector_store_ids": ["vect_abc123"]}}
}
```

```python
assistant = client.assistants.create_assistant(
    name="Handbook",
    model="projectdavid/ergo-1.0",
    instructions="Answer from the handbook alone.",
    tools=[{"type": "file_search"}],
    tool_resources={"file_search": {"vector_store_ids": ["vect_abc123"]}},
)
```

```answer
{"description": "", "max_tokens": null, "meta_data": null}
```

#### With a function of yours

```json
{
  "name": "Forecaster",
  "model": "projectdavid/ergo-1.0",
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "get_weather",
        "description": "The weather in a city now.",
        "parameters": {
          "type": "object",
          "properties": {"city": {"type": "string"}},
          "required": ["city"]
        }
      }
    }
  ]
}
```

```python
assistant = client.assistants.create_assistant(
    name="Forecaster",
    model="projectdavid/ergo-1.0",
    tools=[
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "The weather in a city now.",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            },
        }
    ],
)
```

```answer
{"description": "", "instructions": "", "max_tokens": null, "meta_data": null}
```

### List your assistants (List)
`GET /v1/assistants`

Every assistant of your account, whole and without pages. For a long list take the
[summaries](#list-assistant-summaries).

```python
for assistant in client.assistants.list():
    print(assistant.id, assistant.name)
```

### List assistant summaries (List summaries)
`GET /v1/assistants/summaries?limit=20`

Your assistants a page at a time, the newest first, without instructions and tools. Filters hold together: each one
that you give has to match.

### Get an assistant (Get)
`GET /v1/assistants/{assistant_id}`

One assistant that you own or that somebody shares with you.

```python
assistant = client.assistants.retrieve_assistant("asst_abc123")
```

### Update an assistant (Update)
`PUT /v1/assistants/{assistant_id}`

Changes the fields that you send and keeps the others. `tools` and `users` are replaced as a whole, and an empty list
empties them. Tools of an MCP server stay: [detach](#detach-tools-from-an-assistant) those.

```json
{"instructions": "Answer in one paragraph.", "max_tokens": 4096}
```

```python
assistant = client.assistants.update_assistant(
    "asst_abc123",
    instructions="Answer in one paragraph.",
    max_tokens=4096,
)
```

### Delete an assistant (Delete)
`DELETE /v1/assistants/{assistant_id}`

Takes the assistant out of every list; no new Run can use it. With `permanent=true` its record is destroyed too.

```python
client.assistants.delete_assistant("asst_abc123")
```

### Share an assistant (Share)
`POST /v1/users/{user_id}/assistants/{assistant_id}`

Lets another account use your assistant in its own Runs. Only you can change it.

```python
client.assistants.associate_assistant_with_user("user_def456", "asst_abc123")
```

```answer
{"message": "Assistant associated with user successfully"}
```

### Stop sharing an assistant (Stop sharing)
`DELETE /v1/users/{user_id}/assistants/{assistant_id}`

Takes the assistant back from an account that you shared it with.

```python
client.assistants.disassociate_assistant_from_user("user_def456", "asst_abc123")
```

## Threads

A thread is one conversation. It keeps its messages, and every Run in it reads them.

### Create a thread (Create)
`POST /v1/threads`

Starts an empty conversation that belongs to your account. `meta_data` is yours to fill; `end_user` in it names the
person that an assistant with [memory](#memory) serves.

```json
{"meta_data": {"title": "Trip to Paris", "end_user": "ann"}}
```

```python
thread = client.threads.create_thread(
    meta_data={"title": "Trip to Paris"}, end_user="ann"
)
print(thread.id)
```

### Get a thread (Get)
`GET /v1/threads/{thread_id}`

One thread that you own or take part in.

```python
thread = client.threads.retrieve_thread("thread_abc123")
```

### List thread ids (List ids)
`GET /v1/threads/user/{user_id}?limit=20`

The ids of your threads, the newest first. `user_id` is your own; any other answers 404.

```python
thread_ids = client.threads.list_threads("user_abc123", limit=20)
```

```answer
["thread_abc123"]
```

### List threads (List)
`GET /v1/threads/user/{user_id}/records?limit=20`

Your threads, the newest first, each with its metadata and whether somebody has written in it yet. `user_id` is your
own; any other answers 404.

```python
threads = client.threads.list_thread_records("user_abc123")
```

```answer
[
  {
    "id": "thread_abc123",
    "object": "thread",
    "created_at": 1798790400,
    "meta_data": {"title": "Trip to Paris", "end_user": "ann"},
    "tool_resources": {},
    "owner_id": "user_abc123",
    "materialized": true
  }
]
```

### Update a thread (Update)
`PUT /v1/threads/{thread_id}`

Changes the fields that you send. `meta_data` is merged into what is there; `participant_ids` and `tool_resources` are
replaced as a whole.

```json
{"meta_data": {"title": "Trip to Rome"}}
```

```python
thread = client.threads.update_thread(
    "thread_abc123", meta_data={"title": "Trip to Rome"}
)
```

```answer
{"meta_data": {"title": "Trip to Rome", "end_user": "ann"}}
```

### Update a thread's metadata (Update metadata)
`PUT /v1/threads/{thread_id}/metadata`

Merges the object that you send into the thread's metadata: keys that you leave out stay.

```json
{"title": "Trip to Rome"}
```

```python
thread = client.threads.update_thread_metadata(
    "thread_abc123", {"title": "Trip to Rome"}
)
```

```answer
{
  "meta_data": {"title": "Trip to Rome", "end_user": "ann"}
}
```

### Delete a thread (Delete)
`DELETE /v1/threads/{thread_id}`

Deletes the conversation for good: its messages, its scratchpad and its coding workspace, and what its Runs kept of
them.

```python
client.threads.delete_thread("thread_abc123")
```

## Messages

A message is one entry of a thread: what a person wrote, what an assistant answered, or what a tool returned.

### Create a message (Create)
`POST /v1/messages`

Adds a message to one of your threads. It asks nothing of a model yet: [create a Run](#create-a-run) for that. A picture
is [uploaded](#upload-a-file) first and named in `attachments`; a document belongs into a
[vector store](#vector-stores).

#### Text

```json
{
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "role": "user",
  "content": "What should I see in Paris in one day?"
}
```

```python
message = client.messages.create_message(
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    content="What should I see in Paris in one day?",
)
print(message.id)
```

#### With a picture

```json
{
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "role": "user",
  "content": "What does this chart show?",
  "attachments": [{"type": "image", "file_id": "file_abc123"}]
}
```

```python
message = client.messages.create_message(
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    content=[
        {"type": "text", "text": "What does this chart show?"},
        {"type": "image_file", "image_file": {"file_id": "file_abc123"}},
    ],
)
```

### List messages (List)
`GET /v1/threads/{thread_id}/messages?limit=20&order=desc`

The messages of one of your threads, a page at a time, in the order they were written or from the last one back.

```python
page = client.messages.list_messages("thread_abc123", limit=20, order="desc")
for message in page.data:
    print(message.role, message.content)
```

### Get a message (Get)
`GET /v1/messages/{message_id}`

One message of one of your threads.

```python
message = client.messages.retrieve_message("message_abc123")
```

### Delete a message (Delete)
`DELETE /v1/messages/{message_id}`

Deletes the message for good. Later Runs of its thread no longer read it.

```python
client.messages.delete_message("message_abc123")
```

### Submit a tool's result (Submit a tool result)
`POST /v1/messages/tools`

Hands in what a function of yours returned, so that the Run can go on. `tool_id` is the id of the
[action](#actions) that asked for it. A call keeps its first answer: the same one again changes nothing, another one
answers 409.

```json
{
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "role": "tool",
  "tool_id": "act_abc123",
  "content": "Paris: mild, 18 °C"
}
```

```python
client.messages.submit_tool_output(
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    tool_id="act_abc123",
    content="Paris: mild, 18 °C",
)
```

```answer
{"tool_call_id": "call_abc123"}
```

### List formatted messages (List formatted)
`GET /v1/threads/{thread_id}/formatted_messages`

A thread's messages as a model reads them: role and content, in one list, without the other fields.

```python
messages = client.messages.get_formatted_messages("thread_abc123")
```

```answer
[{"role": "user", "content": "What should I see in Paris in one day?"}]
```

### Save an assistant's message (Save an answer)
`POST /v1/messages/assistant`

Writes an answer into a thread that did not come from a Run, such as one of an earlier conversation that you bring
along. A Run saves its own answers.

```json
{
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "role": "assistant",
  "content": "Start at the Louvre, then walk along the Seine."
}
```

```python
client.messages.save_assistant_message_chunk(
    thread_id="thread_abc123",
    role="assistant",
    content="Start at the Louvre, then walk along the Seine.",
    assistant_id="asst_abc123",
    sender_id="asst_abc123",
    is_last_chunk=True,
)
```

```answer
{"completed_at": 1798790412}
```

## Runs

A Run has an assistant answer a thread: it calls the model, uses tools and goes on until the answer is there. A thread
has one active Run at a time.

### Create a Run (Create)
`POST /v1/runs`

Prepares the answer; [a completion](#create-a-completion) starts it. What you leave out comes from the assistant. A
thread with an unfinished Run answers 409.

```json
{"assistant_id": "asst_abc123", "thread_id": "thread_abc123"}
```

```python
run = client.runs.create_run(
    assistant_id="asst_abc123", thread_id="thread_abc123"
)
print(run.id)
```

```answer
{
  "status": "queued",
  "started_at": null,
  "completed_at": null,
  "current_turn": 0,
  "meta_data": {}
}
```

### Get a Run (Get)
`GET /v1/runs/{run_id}`

One of your Runs: how far it is, and where usage is recorded, the tokens that it used.

```python
run = client.runs.retrieve_run("run_abc123")
print(run.status)
```

### List Runs (List)
`GET /v1/runs?limit=20&order=desc`

Your Runs, a page at a time. `thread_id` and `status` narrow the list.

```python
page = client.runs.list_all_runs(limit=20, order="desc")
```

### List the Runs of a thread (List of a thread)
`GET /v1/threads/{thread_id}/runs?limit=20`

Your Runs in one thread, a page at a time.

```python
page = client.runs.list_runs("thread_abc123", limit=20)
```

### List the Runs of an assistant (List of an assistant)
`GET /v1/assistants/{assistant_id}/runs?limit=20`

Your Runs of one assistant, a page at a time, the newest first.

### Cancel a Run (Cancel)
`POST /v1/runs/{run_id}/cancel`

Stops a Run that has not ended. It cannot be resumed. A Run that has ended answers 400.

```python
client.runs.cancel_run("run_abc123")
```

```answer
{"status": "cancelled", "cancelled_at": 1798790405, "completed_at": null}
```

### Update a Run's metadata (Update metadata)
`PUT /v1/runs/{run_id}/metadata`

Merges the object that you send into the Run's metadata: keys that you leave out stay. The object may also stand under
the one key `metadata`.

```json
{"ticket": "4711"}
```

```answer
{"meta_data": {"project": "demo", "ticket": "4711"}}
```

### Update a Run's fields (Update fields)
`PATCH /v1/runs/{run_id}/fields`

For a program that drives a Run itself: writes `started_at`, `last_error`, `incomplete_details` or `meta_data`, which is
merged. `usage`, `completed_at`, `failed_at` and `current_turn` are the platform's and answer 422. Other keys are
ignored.

```json
{"meta_data": {"ticket": "4711"}}
```

```python
client.runs.update_run_fields("run_abc123", meta_data={"ticket": "4711"})
```

```answer
{"meta_data": {"project": "demo", "ticket": "4711"}}
```

### Follow a Run's events (Events)
`GET /v1/runs/{run_id}/events`

For a program that started the Run elsewhere: a stream of server-sent events that ends with the first thing that
concerns you. Either the Run has ended, in an event named after its status, or functions of yours are asked for, each in
an event `action_required`. The SDK runs your function and hands in the result.

```python
def run_tool(name: str, arguments: dict) -> str:
    return "Paris: mild, 18 °C"


client.runs.watch_run_events(
    run_id="run_abc123",
    tool_executor=run_tool,
    actions_client=client.actions,
    messages_client=client.messages,
    assistant_id="asst_abc123",
    thread_id="thread_abc123",
)
```

```answer
event: action_required
data: {"action_id": "act_abc123", "tool_call_id": "call_abc123", "action_status": "pending", "function_arguments": {"city": "Paris"}, "tool_name": "get_weather", "run_id": "run_abc123", "run_status": "action_required"}
```

### Follow a coding Run's stream (Coding stream)
`GET /v1/runs/{run_id}/stream`

The stream of a coding Run that was started with `keep_running`, again from its start or from behind the frame that
`after` names. Closing it leaves the Run at work. 404 when nothing of the stream is kept any more.

```python
stream = client.synchronous_inference_stream
stream.setup(
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    message_id="message_abc123",
    run_id="run_abc123",
)
for event in stream.follow_events():
    print(event)
```

```answer
id: 1798790400123-7
data: {"type": "content", "content": "I read the parser first.", "run_id": "run_abc123"}

id: 1798790400123-8
data: [DONE]
```

### Send a message to a coding Run (Steer)
`POST /v1/runs/{run_id}/steering`

Tells a coding Run something while it works. The Run reads it before its next call of the model. At most eight messages
wait at a time. 409 for a Run that has ended or has no coding tool.

```json
{"content": "Leave the tests as they are, please."}
```

```python
client.runs.steer("run_abc123", "Leave the tests as they are, please.")
```

```answer
{"id": "steer_5f0c1b7e9a3d4c285f0c1b7e", "run_id": "run_abc123", "waiting": 1}
```

### Get an agent's progress (Progress)
`GET /v1/runs/{run_id}/harness`

How far a Run in Agent Mode is: its turn and budget, its attempts, its actions, its newest checkpoint and its outcome. A
Run in the standard mode answers with its mode alone.

```python
progress = client.runs.get_progress("run_abc123")
```

```answer
{
  "object": "agent_run.progress",
  "run_id": "run_abc123",
  "agent_mode": false,
  "status": "completed"
}
```

### List execution attempts (Attempts)
`GET /v1/runs/{run_id}/execution?limit=25`

The attempts at executing a Run and the Runs that it delegated to, the oldest first, each with the assistants that
worked in it.

```python
page = client.runs.get_execution("run_abc123", limit=25)
```

```answer
{
  "object": "list",
  "root_run_id": "run_abc123",
  "data": [
    {
      "id": "6b1f0a2c9d8e4f7ab3c5d6e7f8091a2b",
      "run_id": "run_abc123",
      "root_run_id": "run_abc123",
      "epoch_number": 1,
      "state": "ended",
      "created_at": 1798790400,
      "started_at": 1798790400,
      "last_seen_at": 1798790412,
      "ended_at": 1798790412,
      "terminal_status": "completed",
      "actors": []
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```

### List delegations (Delegations)
`GET /v1/runs/{run_id}/delegations?limit=25`

Which Run handed work to which, for a Run whose assistant works with others.

```python
page = client.runs.list_delegations("run_abc123", limit=25)
```

```answer
{"object": "list", "root_run_id": "run_abc123", "data": [], "has_more": false, "next_cursor": null}
```

### List execution events (Execution events)
`GET /v1/runs/{run_id}/execution-events?limit=25`

The record of what a Run did: turns, calls and their outcomes, each event with a digest that covers the one before, so
that a change would show.

```python
page = client.runs.list_execution_events("run_abc123", limit=25)
```

```answer
{"object": "list", "root_run_id": "run_abc123", "data": [], "has_more": false, "next_cursor": null}
```

### Set a Run's status (Set status)
`PUT /v1/runs/{run_id}/status`

For an administrator's key: writes the status of a Run. To stop a Run of your own, [cancel](#cancel-a-run) it.

```json
{"status": "completed"}
```

```python
client.runs.update_run_status("run_abc123", "completed")
```

## Inference (Completions)

A completion asks a model. With a Run it answers a thread, uses the assistant's tools and streams. In the stateless mode
it gives one reply and keeps no conversation. Which models there are, whose key they need, what a call costs and how it
can fail: [Inference](https://github.com/project-david-ai/projectdavid-monorepo/blob/main/apps/core/docs/inference.md).

### Create a completion (Create)
`POST /v1/completions`

Executes a [Run](#create-a-run) and streams what it does as server-sent events; [Streaming](#streaming) lists them. With
`stream` set to false the answer comes whole, when the Run has ended.

A Run answers once: 409 while it is at work, and after it has ended. One that waits for a function of yours goes on when
you ask again, after you [submitted the result](#submit-a-tool-s-result).

With `stateless` set to true the model gives one reply without a thread. This is for models on your own provider key and
on the operator's own servers; the others are asked through the [compatible APIs](#openai-compatible).

#### A Run, streamed

```json
{
  "model": "projectdavid/ergo-1.0",
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "message_id": "message_abc123",
  "run_id": "run_abc123"
}
```

```python
from projectdavid import ContentEvent, Entity

client = Entity()

stream = client.synchronous_inference_stream
stream.setup(
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    message_id="message_abc123",
    run_id="run_abc123",
)
for event in stream.stream_events(model="projectdavid/ergo-1.0"):
    if isinstance(event, ContentEvent):
        print(event.content, end="", flush=True)
```

```answer
data: {"type": "status", "status": "started", "run_id": "run_abc123"}

data: {"type": "content", "content": "Start at the Louvre, ", "run_id": "run_abc123"}

data: {"type": "content", "content": "then walk along the Seine.", "run_id": "run_abc123"}

data: {"type": "status", "status": "processing", "run_id": "run_abc123"}

data: {"type": "status", "status": "complete", "run_id": "run_abc123"}

data: [DONE]
```

#### A Run, whole

```json
{
  "model": "projectdavid/ergo-1.0",
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "message_id": "message_abc123",
  "run_id": "run_abc123",
  "stream": false
}
```

```python
answer = client.inference.create_completion_sync(
    model="projectdavid/ergo-1.0",
    thread_id="thread_abc123",
    assistant_id="asst_abc123",
    message_id="message_abc123",
    run_id="run_abc123",
)
print(answer["choices"][0]["message"]["content"])
```

```answer
{
  "run_id": "run_abc123",
  "content": "Start at the Louvre, then walk along the Seine.",
  "type": "content",
  "model": "projectdavid/ergo-1.0",
  "elapsed_s": 2.418
}
```

#### One reply, without a thread

```json
{
  "stateless": true,
  "model": "together-ai/openai/gpt-oss-120b",
  "provider_key_id": "pkey_abc123",
  "prompt": "Name three museums in Paris.",
  "max_tokens": 200
}
```

```python
reply = client.inference.create_stateless_completion(
    model="together-ai/openai/gpt-oss-120b",
    provider_api_key="the-key-of-the-provider",
    prompt="Name three museums in Paris.",
    max_tokens=200,
)
print(reply["choices"][0]["text"])
```

```answer
{
  "object": "text_completion",
  "created": 1798790412,
  "model": "together-ai/openai/gpt-oss-120b",
  "choices": [
    {
      "index": 0,
      "text": "The Louvre, the Musée d'Orsay and the Musée Rodin.",
      "finish_reason": "stop"
    }
  ]
}
```

# Tools

## Actions

An action is one call of a tool that a Run made, with its arguments and what became of it.

### List pending actions (List pending)
`GET /v1/actions/pending/{run_id}`

The calls of a Run that wait for your program. Run each function and [submit its result](#submit-a-tool-s-result).

```python
for action in client.actions.get_pending_actions("run_abc123"):
    print(action["tool_name"], action["function_arguments"])
```

```answer
[
  {
    "action_id": "act_abc123",
    "tool_call_id": "call_abc123",
    "action_status": "pending",
    "function_arguments": {"city": "Paris"},
    "tool_name": "get_weather",
    "run_id": "run_abc123",
    "run_status": "action_required"
  }
]
```

### List actions by status (List by status)
`GET /v1/runs/{run_id}/actions/status?status=pending`

The calls of a Run that have one status.

```python
actions = client.actions.get_actions_by_status("run_abc123", status="completed")
```

```answer
[
  {
    "id": "act_abc123",
    "run_id": "run_abc123",
    "tool_id": null,
    "tool_name": "get_weather",
    "tool_call_id": "call_abc123",
    "turn_index": null,
    "decision": null,
    "confidence_score": null,
    "triggered_at": "2027-01-01T08:00:05",
    "expires_at": null,
    "is_processed": null,
    "processed_at": null,
    "status": "pending",
    "function_args": {"city": "Paris"},
    "result": null
  }
]
```

### Get an action (Get)
`GET /v1/actions/{action_id}`

One call, with its arguments and its result.

```python
action = client.actions.get_action("act_abc123")
```

### Create an action (Create)
`POST /v1/actions`

For a program that drives a Run itself: records a call of a tool.

```json
{"run_id": "run_abc123", "tool_name": "get_weather", "function_args": {"city": "Paris"}}
```

```python
action = client.actions.create_action(
    tool_name="get_weather",
    run_id="run_abc123",
    function_args={"city": "Paris"},
)
```

```answer
{
  "tool_call_id": null,
  "is_processed": null,
  "processed_at": null,
  "status": "pending",
  "function_args": null,
  "result": null
}
```

### Update an action (Update)
`PUT /v1/actions/{action_id}`

Says how a call of your function ended. 409 for a call that the platform runs, and for another end than the one that is
recorded.

```json
{"status": "completed", "result": {"city": "Paris", "celsius": 18}}
```

```python
from projectdavid_common.schemas.actions_schema import ActionStatus

from projectdavid import Entity

client = Entity()

action = client.actions.update_action(
    "act_abc123",
    status=ActionStatus.completed,
    result={"city": "Paris", "celsius": 18},
)
```

```answer
{
  "turn_index": null,
  "triggered_at": null,
  "is_processed": null,
  "function_args": null
}
```

### Delete an action (Delete)
`DELETE /v1/actions/{action_id}`

Deletes the record of a call.

### Decide on a coding call (Approve or decline)
`POST /v1/actions/{action_id}/decision`

Allows or refuses a call of a coding agent that asks before it acts. Only the owner of the Run decides, once, while the
call waits: 409 afterwards.

```json
{"decision": "approve"}
```

```python
client.actions.decide_coding_call("act_abc123", approve=True)
```

```answer
{"action_id": "act_abc123", "decision": "approved"}
```

## MCP (MCP servers)

Servers that speak the [Model Context Protocol](https://modelcontextprotocol.io) bring tools of other services to your
assistants. Register a server, look at its tools, and attach those that an assistant may use.

### Register an MCP server (Register)
`POST /v1/mcp/servers`

Keeps the address of a server for your account. A server that takes a token gets it in `auth`; it is stored encrypted,
and no answer shows it again. One that asks a person to sign in is registered without a token: then
[start the sign-in](#start-a-sign-in-to-an-mcp-server).

```json
{
  "name": "Issue tracker",
  "url": "https://mcp.example.com/mcp",
  "auth": {"type": "bearer", "token": "the-token-of-the-server"}
}
```

```python
server = client.mcp.create_server(
    name="Issue tracker",
    url="https://mcp.example.com/mcp",
    bearer_token="the-token-of-the-server",
)
```

### List MCP servers (List)
`GET /v1/mcp/servers`

The servers that your account registered.

```python
servers = client.mcp.list_servers()
```

### Get an MCP server (Get)
`GET /v1/mcp/servers/{server_id}`

One of your registered servers.

```python
server = client.mcp.retrieve_server("mcpreg_abc123")
```

### Update an MCP server (Update)
`PATCH /v1/mcp/servers/{server_id}`

Renames a server, changes its time limit, or switches it off and on. Its address stays: register another server for
another address.

```json
{"enabled": false}
```

```python
server = client.mcp.update_server("mcpreg_abc123", enabled=False)
```

### Replace an MCP server's token (Replace token)
`PUT /v1/mcp/servers/{server_id}/credential`

Stores a new token for the server. The old one is no longer used.

```json
{"type": "bearer", "token": "the-new-token"}
```

```python
client.mcp.rotate_server_credential("mcpreg_abc123", bearer_token="the-new-token")
```

### Delete an MCP server (Delete)
`DELETE /v1/mcp/servers/{server_id}`

Removes the server with its token or sign-in. Its tools are gone from every assistant.

```python
client.mcp.delete_server("mcpreg_abc123")
```

### List an MCP server's tools (List tools)
`GET /v1/mcp/servers/{server_id}/tools`

Asks the server which tools it offers now, a page at a time: give `next_cursor` back as `cursor`. Looking attaches
nothing. 409 with a code when the server wants a sign-in first.

```python
for tool in client.mcp.discover_tools("mcpreg_abc123"):
    print(tool.remote_name)
```

### Attach tools to an assistant (Attach tools)
`POST /v1/assistants/{assistant_id}/mcp-tools`

Gives an assistant tools of a server, by the names that the server uses. The server is asked whether it still offers
them.

```json
{"server_id": "mcpreg_abc123", "tools": ["search_issues"]}
```

```python
client.mcp.attach_assistant_tools(
    "asst_abc123", server_id="mcpreg_abc123", tools=["search_issues"]
)
```

### List an assistant's MCP tools (List attached tools)
`GET /v1/assistants/{assistant_id}/mcp-tools`

The tools of MCP servers that an assistant may use.

```python
tools = client.mcp.list_assistant_tools("asst_abc123")
```

### Detach tools from an assistant (Detach tools)
`DELETE /v1/assistants/{assistant_id}/mcp-tools`

Takes tools of a server away from an assistant.

```json
{"server_id": "mcpreg_abc123", "tools": ["search_issues"]}
```

```python
client.mcp.detach_assistant_tools(
    "asst_abc123", server_id="mcpreg_abc123", tools=["search_issues"]
)
```

### List sign-in servers (List sign-in servers)
`GET /v1/mcp/sign-in`

The servers at whose sign-in service this platform is known already, and the rights that it may ask for there. For any
other server the platform registers itself, or you bring a client of your own.

```python
for known in client.mcp.sign_in_servers():
    print(known.url, known.scopes)
```

### Start a sign-in to an MCP server (Start sign-in)
`POST /v1/mcp/servers/{server_id}/sign-in`

For a server that opens a person's account, such as Gmail. Open `authorization_url` in the person's browser. After they
allowed it, the browser comes to your `redirect_uri` with `code` and `state` in its address:
[complete the sign-in](#complete-a-sign-in-to-an-mcp-server) with them within ten minutes.

```json
{"redirect_uri": "https://app.example.com/signed-in"}
```

```python
started = client.mcp.start_sign_in(
    "mcpreg_abc123", redirect_uri="https://app.example.com/signed-in"
)
print(started.authorization_url)
```

### Complete a sign-in to an MCP server (Complete sign-in)
`POST /v1/mcp/sign-in/complete`

Hands in what the browser brought back, once. From then on your agents use the server with this sign-in, and the
platform renews it.

```json
{"code": "the-code", "state": "the-state", "iss": "https://accounts.example.com"}
```

```python
signed_in = client.mcp.complete_sign_in(
    code="the-code", state="the-state", iss="https://accounts.example.com"
)
```

### Get the sign-in to an MCP server (Get sign-in)
`GET /v1/mcp/servers/{server_id}/sign-in`

Whether you are signed in to the server, at which service and with which rights. `ended` is true when the service ended
the sign-in and a new one is needed.

```python
signed_in = client.mcp.retrieve_sign_in("mcpreg_abc123")
```

### Sign out of an MCP server (Sign out)
`DELETE /v1/mcp/servers/{server_id}/sign-in`

Forgets the sign-in, also for a Run that is at work. `revoked` says whether the service ended it as well; if not, take
the access back in your account there.

```python
revoked = client.mcp.sign_out("mcpreg_abc123")
```

### Get the AWS role of a server (Get AWS role)
`GET /v1/mcp/servers/{server_id}/aws-role`

For AWS's own MCP server: what the role in your AWS account needs so that agents may read there, and the role that is
set.

### Set the AWS role of a server (Set AWS role)
`PUT /v1/mcp/servers/{server_id}/aws-role`

Opens your AWS account to AWS's MCP server with a role that you made, to read only. The platform tries the role first
and refuses one that would also open for other accounts of this platform.

```json
{"role_arn": "arn:aws:iam::123456789012:role/ProjectDavidRead"}
```

### Remove the AWS role of a server (Remove AWS role)
`DELETE /v1/mcp/servers/{server_id}/aws-role`

Takes the role back. Connections that are open end within ten minutes.

## Scratchpads

A scratchpad is a thread's notebook: one text that is rewritten, and entries that are only added. Research agents plan
in it, and your program can read along.

### Create a scratchpad (Create)
`POST /v1/scratchpads`

Makes the scratchpad of one of your threads. A thread has one.

```json
{"thread_id": "thread_abc123"}
```

```python
scratchpad = client.scratchpads.create_scratchpad("thread_abc123")
```

```answer
{"meta_data": {}}
```

### List scratchpads (List)
`GET /v1/scratchpads`

The scratchpads of your threads.

```python
scratchpads = client.scratchpads.list_scratchpads()
```

### Get a scratchpad (Get)
`GET /v1/scratchpads/{scratchpad_id}`

One scratchpad without what is written in it.

```python
scratchpad = client.scratchpads.retrieve_scratchpad("scratchpad_abc123")
```

### Get a thread's scratchpad (Get of a thread)
`GET /v1/threads/{thread_id}/scratchpad`

The scratchpad of one of your threads.

```python
scratchpad = client.scratchpads.retrieve_scratchpad_by_thread("thread_abc123")
```

### Update a scratchpad's metadata (Update metadata)
`PATCH /v1/scratchpads/{scratchpad_id}`

Replaces the metadata of a scratchpad.

```json
{"meta_data": {"topic": "Paris"}}
```

```python
client.scratchpads.update_scratchpad(
    "scratchpad_abc123", meta_data={"topic": "Paris"}
)
```

### Delete a scratchpad (Delete)
`DELETE /v1/scratchpads/{scratchpad_id}`

Deletes a scratchpad with its text and its entries.

```python
client.scratchpads.delete_scratchpad("scratchpad_abc123")
```

### Get a scratchpad's text (Get text)
`GET /v1/scratchpads/{scratchpad_id}/content`

The text as it is now.

```python
content = client.scratchpads.get_content("scratchpad_abc123")
```

### Set a scratchpad's text (Set text)
`PUT /v1/scratchpads/{scratchpad_id}/content`

Replaces the text.

```json
{"content": "1. Find three museums\n2. Compare opening hours"}
```

```python
client.scratchpads.set_content(
    "scratchpad_abc123", "1. Find three museums\n2. Compare opening hours"
)
```

### Clear a scratchpad's text (Clear text)
`DELETE /v1/scratchpads/{scratchpad_id}/content`

Empties the text and keeps the entries.

```python
client.scratchpads.clear_content("scratchpad_abc123")
```

### Add an entry (Add entry)
`POST /v1/scratchpads/{scratchpad_id}/entries`

Adds a note behind the others. An entry is never changed.

```json
{"content": "The Louvre is closed on Tuesdays."}
```

```python
client.scratchpads.append_entry(
    "scratchpad_abc123", "The Louvre is closed on Tuesdays."
)
```

### List entries (List entries)
`GET /v1/scratchpads/{scratchpad_id}/entries`

The entries in the order they were added.

```python
entries = client.scratchpads.list_entries("scratchpad_abc123")
```

### Clear the entries (Clear entries)
`DELETE /v1/scratchpads/{scratchpad_id}/entries`

Removes every entry and keeps the text.

```python
client.scratchpads.clear_entries("scratchpad_abc123")
```

```answer
{"scope": "entries"}
```

### Clear a scratchpad (Clear)
`POST /v1/scratchpads/{scratchpad_id}/clear`

Empties the text and removes the entries. The scratchpad itself stays.

```python
client.scratchpads.clear_scratchpad("scratchpad_abc123")
```

```answer
{"scope": "all"}
```

## Memory

An assistant with the tool `{"type": "memory"}` keeps short notes about the person that a thread's `end_user` names, and
reads them in that person's later threads. You read and delete the notes here; only agents write them.

### List memories (List)
`GET /v1/memories?end_user=ann&limit=20`

The notes that agents keep for your account, a page at a time: all of them, or those about one person.

```python
memories = client.memories.list_memories(end_user="ann", limit=20)
```

### Delete a memory (Delete)
`DELETE /v1/memories/{memory_id}`

Deletes one note.

```python
client.memories.delete_memory("mem_abc123")
```

### Delete a person's memories (Delete many)
`DELETE /v1/memories?end_user=ann`

Deletes every note about one person, or with `all=true` every note of your account. One of the two is needed: 400
without.

```python
client.memories.delete_memories(end_user="ann")
```

# Knowledge

## Files

Documents and pictures that you upload, and what agents make for you. Attach a file to a message, or to a vector store
to have it searched.

### Upload a file (Upload)
`POST /v1/uploads`

Stores a file under your account, 500 MB at most unless the operator set another limit. Its type is read from the
ending of its name: text, code, Office documents, PDF, pictures, sound and archives are taken.

```form
file=@handbook.pdf
purpose=assistants
```

```python
file = client.files.upload_file("handbook.pdf", purpose="assistants")
print(file.id)
```

### List files (List)
`GET /v1/files?limit=50`

Your files, a page at a time, the newest first.

```answer
{
  "object": "list",
  "data": [
    {
      "id": "file_abc123",
      "object": "file",
      "bytes": 48213,
      "created_at": "2027-01-01T08:00:00",
      "filename": "handbook.pdf",
      "purpose": "assistants",
      "status": "uploaded",
      "expires_at": null
    }
  ],
  "first_id": "file_abc123",
  "last_id": "file_abc123",
  "has_more": false
}
```

### Get a file (Get)
`GET /v1/files/{file_id}`

What is known of one file: its name, its size and its purpose.

```python
file = client.files.retrieve_file("file_abc123")
```

### Get a download link (Get download link)
`GET /v1/files/{file_id}/signed-url?expires_in=600`

A link that downloads the file without a key until it expires, after a day at most. Whoever has the link can use it.

```python
url = client.files.get_signed_url("file_abc123", expires_in=600)
```

```answer
{
  "signed_url": "https://files.example.com/v1/files/download?file_id=file_abc123&expires=1798791000&signature=3f9a…"
}
```

### Get a file's content (Get content)
`GET /v1/files/{file_id}/base64`

The bytes of a file as Base64 text. 413 for a large file: take a [download link](#get-a-download-link).

```python
content = client.files.get_file_as_base64("file_abc123")
```

```answer
{"file_id": "file_abc123", "base64": "JVBERi0xLjcK…"}
```

### Hide a file (Hide)
`PATCH /v1/files/{file_id}/soft-delete`

Takes a file out of your lists and keeps its bytes in the storage. To remove it for good, [delete](#delete-a-file) it.

```python
client.files.soft_delete_file("file_abc123")
```

### Delete a file (Delete)
`DELETE /v1/files/{file_id}`

Deletes a file for good, with its bytes, and takes it out of your vector stores. 503 when that could not be confirmed:
ask again.

```python
client.files.delete_file("file_abc123")
```

## Vector Stores (Vector stores)

A vector store holds documents so that an assistant can search them by meaning. Attach a file, wait until it is
`completed`, and name the store in the assistant's `tool_resources.file_search.vector_store_ids`.

### Create a vector store (Create)
`POST /v1/vector-stores`

Makes an empty store. Its `id` is in the answer. With `embedding_model` the platform reads the files that you attach by
itself; without it the store takes vectors that you computed. 409 for a `shared_id` that you used before, and at the
number of stores that an account may have.

```json
{
  "name": "Handbook",
  "shared_id": "handbook-2027",
  "vector_size": 1024,
  "distance_metric": "COSINE",
  "embedding_model": "microsoft/harrier-oss-v1-0.6b@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee"
}
```

```python
store = client.vectors.create_vector_store("Handbook")
print(store.id)
```

```answer
{"updated_at": null, "file_count": 0}
```

### List vector stores (List)
`GET /v1/vector-stores`

Your vector stores.

```python
stores = client.vectors.list_my_vector_stores()
```

### Get a vector store (Get)
`GET /v1/vector-stores/{vector_store_id}`

One of your vector stores, with the number of its files.

```python
store = client.vectors.retrieve_vector_store_sync("vect_abc123")
```

### Get a vector store by collection (Get by collection)
`GET /v1/vector-stores/lookup/collection?name=pdvs_abc123`

One of your vector stores by its `collection_name`.

### Delete a vector store (Delete)
`DELETE /v1/vector-stores/{vector_store_id}`

Takes a store away from every list and every search at once. Its vectors are destroyed after a time of grace, two days
unless the operator set another, and with `permanent=true` now. Nothing brings it back. Your files stay.

```python
client.vectors.delete_vector_store("vect_abc123")
```

### Attach a file to a vector store (Attach a file)
`POST /v1/vector-stores/{vector_store_id}/files`

Has the platform read an [uploaded file](#upload-a-file) into the store: text, code, PDF, CSV, Word and PowerPoint, 100 MB
at most. The answer comes at once, the reading follows: [look at the file](#get-a-file-of-a-vector-store) until its
`status` is `completed`.

In a store that you fill with vectors yourself the same call keeps a record of a file of yours.

#### An uploaded file

```json
{"source_file_id": "file_abc123"}
```

```python
attachment = client.vectors.attach_file("vect_abc123", "file_abc123")
client.vectors.wait_for_ingestion("vect_abc123", attachment.id)
```

```answer
{
  "processed_at": null,
  "status": "queued",
  "indexed_chunk_count": null,
  "attempt_count": 0
}
```

#### A record of your own

```json
{"file_id": "handbook-2027", "file_name": "handbook.pdf", "file_path": "docs/handbook.pdf"}
```

```answer
{
  "source_file_id": null,
  "indexed_chunk_count": null,
  "attempt_count": 0,
  "source_available": null
}
```

### List the files of a vector store (List files)
`GET /v1/vector-stores/{vector_store_id}/files`

Every file of a store and how far its reading is.

```python
files = client.vectors.list_store_files("vect_abc123")
```

### Get a file of a vector store (Get a file)
`GET /v1/vector-stores/{vector_store_id}/files/{file_id}`

One attachment: `status` says whether it can be searched, `error_message` why it can't.

```python
attachment = client.vectors.retrieve_vector_store_file("vect_abc123", "vsf_abc123")
```

### Detach a file from a vector store (Detach a file)
`DELETE /v1/vector-stores/{vector_store_id}/files/{file_id}`

Takes a file out of the store. The uploaded file stays.

```python
client.vectors.delete_file_from_vector_store("vect_abc123", "vsf_abc123")
```

### Search a vector store (Search)
`POST /v1/vector-stores/{vector_store_id}/search`

Finds the passages that mean what you ask, the best first. A store that you fill with vectors yourself is asked with a
vector.

#### By words

```json
{"query_text": "How many days of leave do I have?", "top_k": 5}
```

```python
hits = client.vectors.search_vector_store(
    "vect_abc123", "How many days of leave do I have?", top_k=5
)
```

#### By a vector

```json
{"query_vector": [0.12, -0.08, 0.33], "top_k": 5}
```

### Add vectors (Add vectors)
`POST /v1/vector-stores/{vector_store_id}/vectors`

Puts texts with vectors of your own into a store that has no `embedding_model`. An `Idempotency-Key` makes a repeated
request count once.

```json
{"texts": ["Leave is 25 days a year."], "vectors": [[0.12, -0.08, 0.33]], "metadata": [{"page": 4}]}
```

### Remove a file by its path (Remove by path)
`DELETE /v1/vector-stores/{vector_store_id}/files?file_path=docs/handbook.pdf`

Removes the vectors of one file from a store that you fill yourself, by the path that you gave it.

### Update the status of a file (Set file status)
`PATCH /v1/vector-stores/{vector_store_id}/files/{file_id}`

Says how far you are with a file in a store that you fill yourself. In a store with an `embedding_model` the status is
the platform's: 409.

```json
{"status": "completed"}
```

# Coding

## Coding workspaces (Workspaces)

A workspace holds the files that a coding agent works on, one for each thread. It is deleted some days after its last
use; [the limits](#get-coding-capabilities) say when.

### Create a workspace (Create)
`PUT /v1/threads/{thread_id}/workspace`

Makes the workspace of a thread, or replaces the one it had: from a repository that your
[linked account](#start-the-link-to-github) can use, from an uploaded archive (`.zip`, `.tar`, `.tar.gz`), or empty when
you send neither. 409 while an agent works in it.

#### From a repository

```json
{"repository": "github.com/acme/app", "branch": "fix-parser", "base": "main"}
```

```python
workspace = client.workspaces.create_from_repository(
    "thread_abc123", "github.com/acme/app", branch="fix-parser", base="main"
)
```

#### From an archive

```json
{"source_file_id": "file_abc123"}
```

```python
workspace = client.workspaces.import_archive("thread_abc123", "file_abc123")
```

### Get a workspace (Get)
`GET /v1/threads/{thread_id}/workspace`

Its size, its times and its repository. No file is shown here.

```python
workspace = client.workspaces.retrieve("thread_abc123")
```

### Export a workspace (Export)
`POST /v1/threads/{thread_id}/workspace/export`

Makes a [file](#files) of it: the changes since the start as a `diff`, or everything as an `archive`.

```json
{"format": "diff"}
```

```python
diff = client.workspaces.download_diff("thread_abc123")
```

### Open a pull request (Open a pull request)
`POST /v1/threads/{thread_id}/workspace/pull-request`

Proposes on GitHub the branch that the agent pushed. 200 with the open one when there is one from that branch already.

```json
{"title": "Parse empty lines", "body": "Empty lines no longer end the file.", "draft": false}
```

```python
pull_request = client.workspaces.open_pull_request(
    "thread_abc123",
    "Parse empty lines",
    body="Empty lines no longer end the file.",
)
print(pull_request["url"])
```

### Delete a workspace (Delete)
`DELETE /v1/threads/{thread_id}/workspace`

Deletes the workspace and every file in it: what was not exported or pushed is gone. 409 while an agent works in it.

```python
client.workspaces.delete("thread_abc123")
```

## Git links (GitHub account)

The link says which GitHub account is yours, so that agents reach only what that account may use. The platform keeps no
token of it.

### Start the link to GitHub (Start)
`POST /v1/git/links/github`

Answers the address of GitHub's sign-in. Open it in your browser; GitHub sends it back to the application with `code`
and `state`.

```python
started = client.git.start_github_link()
print(started["authorize_url"])
```

### Complete the link to GitHub (Complete)
`POST /v1/git/links/github/complete`

Hands in what the browser brought back, once.

```json
{"code": "the-code", "state": "the-state"}
```

```python
link = client.git.complete_github_link(code="the-code", state="the-state")
```

### Get the link to GitHub (Get)
`GET /v1/git/links/github`

The linked account. 404 when there is none.

```python
link = client.git.retrieve_github_link()
```

### Remove the link to GitHub (Remove)
`DELETE /v1/git/links/github`

Forgets the account. Agents at work lose their access to its repositories at once.

```python
client.git.delete_github_link()
```

## Git repositories (Repositories)

What a [workspace](#create-a-workspace) can start from.

### List repositories (List)
`GET /v1/git/repositories`

The repositories that your linked account can use through the platform's GitHub app, the last pushed to first. `account`
narrows the list to one person or organisation.

```python
found = client.git.list_repositories()
for repository in found["repositories"]:
    print(repository["repository"])
```

### List branches (List branches)
`GET /v1/git/repositories/{owner}/{name}/branches`

The branches of one repository, the default branch first.

```python
found = client.git.list_branches("acme/shop")
print(found["default_branch"], found["branches"])
```

## Coding network credentials (Network credentials)

Secrets for hosts that a coding agent downloads from, such as a private package registry. The platform adds the secret
to the agent's requests to that host; the agent never sees it.

### Store a network credential (Store)
`PUT /v1/coding/network-credentials/{host}`

Keeps the secret for one exact host. `kind` says how it is sent: `bearer` as a token, `basic` with a `username`,
`header` in a `header` that you name. 201 for a new one, 200 when it takes the place of another.

```json
{"kind": "bearer", "value": "the-token-of-the-registry"}
```

```python
client.network_credentials.put_credential(
    "npm.example.com", kind="bearer", value="the-token-of-the-registry"
)
```

### List network credentials (List)
`GET /v1/coding/network-credentials`

The hosts that you stored a secret for, the oldest first. No answer shows a secret.

```python
credentials = client.network_credentials.list_credentials()
```

### Get a network credential (Get)
`GET /v1/coding/network-credentials/{host}`

How the secret for one host is sent, without the secret.

```python
credential = client.network_credentials.retrieve_credential("npm.example.com")
```

### Delete a network credential (Delete)
`DELETE /v1/coding/network-credentials/{host}`

Forgets the secret for one host. Agents at work lose it at once.

```python
client.network_credentials.delete_credential("npm.example.com")
```

## Coding capabilities (Capabilities)

### Get coding capabilities (Get)
`GET /v1/coding/capabilities`

What this platform offers your coding agents now: whether they have network and git, in which modes they work, and the
limits of sessions and workspaces.

```python
capabilities = client.coding_capabilities.retrieve()
```

# Account

## Provider Keys (Provider keys)

Your own keys of model providers. Register a key once and name it by its id in a request: the provider then charges you
directly.

### Register a provider key (Register)
`POST /v1/provider-keys`

Stores a key encrypted. No answer shows it again. The same key again answers 200 with the registration that is there.

```json
{"provider": "together-ai", "api_key": "the-key-of-the-provider", "name": "Together"}
```

```python
key = client.provider_keys.create(
    provider="together-ai", api_key="the-key-of-the-provider", name="Together"
)
print(key.id)
```

### List provider keys (List)
`GET /v1/provider-keys`

The keys that you registered, without the keys themselves.

```python
keys = client.provider_keys.list()
```

### Get a provider key (Get)
`GET /v1/provider-keys/{provider_key_id}`

One registration, without the key itself.

```python
key = client.provider_keys.retrieve("pkey_abc123")
```

### Rename a provider key (Rename)
`PATCH /v1/provider-keys/{provider_key_id}`

Changes the name. To change the key, register the new one and revoke this one.

```json
{"name": "Together, production"}
```

```python
key = client.provider_keys.update("pkey_abc123", name="Together, production")
```

### Revoke a provider key (Revoke)
`DELETE /v1/provider-keys/{provider_key_id}`

Ends the key here for good. A key that got out has to be ended at the provider too.

```python
client.provider_keys.revoke("pkey_abc123")
```

## API Keys (API keys)

The keys of your account on this platform. `user_id` is your own.

### Create an API key (Create)
`POST /v1/users/{user_id}/apikeys`

Makes a key and shows it this once: store it now. With `read_only=true` it may look at what you have and change, run or
revoke nothing.

```json
{"key_name": "Production", "expires_in_days": 90}
```

```python
created = client.keys.create_key(
    "user_abc123", key_name="Production", expires_in_days=90
)
print(created.plain_key)
```

```answer
{
  "plain_key": "ea_Ab3dE…",
  "details": {
    "prefix": "ea_Ab3dE",
    "key_name": "Production",
    "user_id": "user_abc123",
    "created_at": "2027-01-01T08:00:00",
    "expires_at": "2027-04-01T08:00:00",
    "last_used_at": null,
    "is_active": true
  }
}
```

### List API keys (List)
`GET /v1/users/{user_id}/apikeys`

Your keys by their prefixes, with their last use. `include_inactive` adds those that were revoked.

```python
keys = client.keys.list_keys("user_abc123")
```

### Get an API key (Get)
`GET /v1/users/{user_id}/apikeys/{key_prefix}`

One key by its prefix, the first characters that the lists show.

```python
key = client.keys.get_key_details("user_abc123", "ea_Ab3dE")
```

### Revoke an API key (Revoke)
`DELETE /v1/users/{user_id}/apikeys/{key_prefix}`

Ends a key at once and for good.

```python
client.keys.revoke_key("user_abc123", "ea_Ab3dE")
```

## Usage

What your account asked of models, in tokens. 503 where the operator records no usage.

### Get a usage summary (Summary)
`GET /v1/usage?start_us=1798761600000000`

The tokens of every recorded call of the time that you name, added up. What the provider counted and what was estimated
stand apart. With `group_by` the answer has the same counts for each provider, model, assistant, thread or day.

```python
summary = client.usage.summary(start_us=1798761600000000)
```

```answer
{
  "input_tokens": 2048,
  "output_tokens": 256,
  "total_tokens": 2304,
  "cached_input_tokens": 1024,
  "reasoning_output_tokens": 64,
  "cache_write_input_tokens": 0,
  "attempt_count": 1,
  "in_flight_attempts": 0,
  "unavailable_attempts": 0,
  "provider_reported": {
    "input_tokens": 2048,
    "output_tokens": 256,
    "total_tokens": 2304,
    "cached_input_tokens": 1024,
    "reasoning_output_tokens": 64,
    "cache_write_input_tokens": 0,
    "attempt_count": 1,
    "coverage": {
      "input_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0},
      "output_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0},
      "total_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0},
      "cached_input_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0},
      "reasoning_output_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0},
      "cache_write_input_tokens": {"observed_attempts": 1, "final_attempts": 1, "unknown_attempts": 0}
    }
  },
  "estimated": {
    "input_tokens": null,
    "output_tokens": null,
    "total_tokens": null,
    "cached_input_tokens": null,
    "reasoning_output_tokens": null,
    "cache_write_input_tokens": null,
    "attempt_count": 0,
    "coverage": {
      "input_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1},
      "output_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1},
      "total_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1},
      "cached_input_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1},
      "reasoning_output_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1},
      "cache_write_input_tokens": {"observed_attempts": 0, "final_attempts": 0, "unknown_attempts": 1}
    }
  },
  "scope": "tenant",
  "coverage_scope": "recorded_attempts_only",
  "group_by": null,
  "groups": []
}
```

### List model calls (List calls)
`GET /v1/usage/attempts?limit=50`

Every recorded call of a model, the newest first: give `next_cursor` back as `after`.

```python
page = client.usage.list_attempts(limit=50)
```

### Get a model call (Get a call)
`GET /v1/usage/attempts/{attempt_id}`

One recorded call of a model: its model, its Run, its tokens and how it ended.

```python
attempt = client.usage.retrieve_attempt("4f1b2c6e0a7d4f1b9c3e5d2a8b6f7c01")
```

## Health

### Check the health (Check)
`GET /v1/health`

Whether the platform answers and reaches its database, and with `check_storage=true` its file storage. Needs no key.

```answer
{"database": true, "status": "healthy"}
```

# Compatible APIs

## OpenAI-compatible

The platform's models for programs that speak OpenAI's API. Point the program at `/v1` of this address and give it your
key as `Authorization: Bearer`. Nothing is kept: no thread, no Run.

### Create a chat completion (Chat completions)
`POST /v1/chat/completions`

One reply to a list of messages, in the words of OpenAI's
[Chat Completions](https://platform.openai.com/docs/api-reference/chat), streamed with `stream: true`. A field that the
platform cannot honour is refused by its name.

```json
{
  "model": "projectdavid/ergo-1.0",
  "messages": [{"role": "user", "content": "Name three museums in Paris."}]
}
```

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["ENTITIES_BASE_URL"] + "/v1",
    api_key=os.environ["ENTITIES_API_KEY"],
)
completion = client.chat.completions.create(
    model="projectdavid/ergo-1.0",
    messages=[{"role": "user", "content": "Name three museums in Paris."}],
)
print(completion.choices[0].message.content)
```

```answer
{
  "id": "chatcmpl-abc123",
  "object": "chat.completion",
  "created": 1798790412,
  "model": "projectdavid/ergo-1.0",
  "choices": [
    {
      "index": 0,
      "message": {"role": "assistant", "content": "The Louvre, the Musée d'Orsay and the Musée Rodin."},
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 14,
    "completion_tokens": 17,
    "total_tokens": 31,
    "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
    "completion_tokens_details": {"reasoning_tokens": 0}
  }
}
```

### Create a response (Responses)
`POST /v1/responses`

The same reply in the words of OpenAI's [Responses API](https://platform.openai.com/docs/api-reference/responses).

```json
{"model": "projectdavid/ergo-1.0", "input": "Name three museums in Paris."}
```

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["ENTITIES_BASE_URL"] + "/v1",
    api_key=os.environ["ENTITIES_API_KEY"],
)
response = client.responses.create(
    model="projectdavid/ergo-1.0",
    input="Name three museums in Paris.",
)
print(response.output_text)
```

```answer
{
  "id": "resp_abc123",
  "object": "response",
  "created_at": 1798790412,
  "status": "completed",
  "background": false,
  "error": null,
  "incomplete_details": null,
  "instructions": null,
  "max_output_tokens": null,
  "metadata": {},
  "model": "projectdavid/ergo-1.0",
  "output": [
    {
      "id": "msg_abc123",
      "type": "message",
      "status": "completed",
      "role": "assistant",
      "content": [
        {
          "type": "output_text",
          "text": "The Louvre, the Musée d'Orsay and the Musée Rodin.",
          "annotations": [],
          "logprobs": []
        }
      ]
    }
  ],
  "parallel_tool_calls": true,
  "previous_response_id": null,
  "reasoning": {"effort": null, "summary": null},
  "store": false,
  "temperature": null,
  "text": {"format": {"type": "text"}},
  "tool_choice": "auto",
  "tools": [],
  "top_p": null,
  "truncation": "disabled",
  "usage": {
    "input_tokens": 14,
    "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
    "output_tokens": 17,
    "output_tokens_details": {"reasoning_tokens": 0},
    "total_tokens": 31
  },
  "user": null
}
```

### List models (List models)
`GET /v1/models`

The models that you can use here, each with its window, its longest reply and what it takes.

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["ENTITIES_BASE_URL"] + "/v1",
    api_key=os.environ["ENTITIES_API_KEY"],
)
for model in client.models.list():
    print(model.id)
```

```answer
{
  "object": "list",
  "data": [
    {
      "id": "projectdavid/ergo-1.0",
      "object": "model",
      "created": 1797465600,
      "owned_by": "projectdavid",
      "context_window": 1048568,
      "max_completion_tokens": 131072,
      "supports_tools": true,
      "supports_vision": false,
      "supports_reasoning_effort": true,
      "supported_reasoning_efforts": ["low", "medium", "high"]
    }
  ]
}
```

### Get a model (Get a model)
`GET /v1/models/{model}`

One model of the list.

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["ENTITIES_BASE_URL"] + "/v1",
    api_key=os.environ["ENTITIES_API_KEY"],
)
model = client.models.retrieve("projectdavid/ergo-1.0")
```

```answer
{
  "id": "projectdavid/ergo-1.0",
  "object": "model",
  "created": 1797465600,
  "owned_by": "projectdavid",
  "context_window": 1048568,
  "max_completion_tokens": 131072,
  "supports_tools": true,
  "supports_vision": false,
  "supports_reasoning_effort": true,
  "supported_reasoning_efforts": ["low", "medium", "high"]
}
```

## Anthropic-compatible

The platform's models for programs that speak Anthropic's API, such as Claude Code. Point the program at `/anthropic` of
this address and give it your key.

### Create a message for an Anthropic client (Messages)
`POST /anthropic/v1/messages`

One reply to a list of messages, in the words of Anthropic's
[Messages API](https://platform.claude.com/docs/en/api/messages), streamed with `stream: true`.

```json
{
  "model": "projectdavid/ergo-1.0",
  "max_tokens": 1024,
  "messages": [{"role": "user", "content": "Name three museums in Paris."}]
}
```

```python
import os

from anthropic import Anthropic

client = Anthropic(
    base_url=os.environ["ENTITIES_BASE_URL"] + "/anthropic",
    api_key=os.environ["ENTITIES_API_KEY"],
)
message = client.messages.create(
    model="projectdavid/ergo-1.0",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Name three museums in Paris."}],
)
print(message.content[0].text)
```

```answer
{
  "id": "msg_abc123",
  "type": "message",
  "role": "assistant",
  "model": "projectdavid/ergo-1.0",
  "content": [{"type": "text", "text": "The Louvre, the Musée d'Orsay and the Musée Rodin."}],
  "stop_reason": "end_turn",
  "stop_sequence": null,
  "usage": {
    "input_tokens": 14,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0,
    "output_tokens": 17
  }
}
```

# Administration

## Users

Accounts of this platform. An account reads and updates itself; the rest needs an administrator's key.

### Create a user (Create)
`POST /v1/users`

Makes an account. For an administrator.

```json
{"email": "ann@example.com", "full_name": "Ann Example"}
```

```python
user = client.users.create_user(email="ann@example.com", full_name="Ann Example")
```

```answer
{
  "given_name": null,
  "family_name": null,
  "email_verified": false,
  "oauth_provider": "local"
}
```

### Get a user (Get)
`GET /v1/users/{user_id}`

Your own account, or any for an administrator.

```python
user = client.users.retrieve_user("user_abc123")
```

### Update a user (Update)
`PUT /v1/users/{user_id}`

Changes the profile of your own account, or of any for an administrator. Only an administrator changes an email address
or whether it is verified.

```json
{"full_name": "Ann Example"}
```

```python
user = client.users.update_user("user_abc123", full_name="Ann Example")
```

### Erase a user (Erase)
`DELETE /v1/users/{user_id}`

Erases an account with all that belongs to it. For an administrator. 204 when it is done, 409 while it goes on: ask
again until it is done.

```python
client.users.delete_user("user_abc123")
```

## Admin (Accounts and keys)

What a portal needs to give people access, and what its operator watches. Every operation needs an administrator's key,
which also manages the [API keys](#api-keys) of any account.

### Provision an account (Provision)
`POST /v1/admin/users/provision`

Makes sure that an account with this email address and reference exists, and gives it a new key in place of the one with
the same name.

```json
{
  "email": "ann@example.com",
  "full_name": "Ann Example",
  "external_reference": "portal-4711",
  "key_name": "portal"
}
```

```answer
{
  "user": {
    "id": "user_def456",
    "email": "ann@example.com",
    "full_name": "Ann Example",
    "given_name": null,
    "family_name": null,
    "picture_url": null,
    "email_verified": true,
    "oauth_provider": "project-black-bird",
    "created_at": "2027-01-01T08:00:00",
    "updated_at": "2027-01-01T08:00:00"
  },
  "key": {
    "plain_key": "ea_Ab3dE…",
    "details": {
      "prefix": "ea_Ab3dE",
      "key_name": "portal",
      "user_id": "user_def456",
      "created_at": "2027-01-01T08:00:00",
      "expires_at": null,
      "last_used_at": null,
      "is_active": true
    }
  }
}
```

### Create an API key for a user (Create a key)
`POST /v1/admin/users/{target_user_id}/keys`

Makes a key for any account and shows it this once.

```json
{"key_name": "Support", "expires_in_days": 30}
```

```python
created = client.keys.create_key_for_user(
    "user_abc123", key_name="Support", expires_in_days=30
)
```

```answer
{
  "plain_key": "ea_Ab3dE…",
  "details": {
    "prefix": "ea_Ab3dE",
    "key_name": "Support",
    "user_id": "user_abc123",
    "created_at": "2027-01-01T08:00:00",
    "expires_at": "2027-01-31T08:00:00",
    "last_used_at": null,
    "is_active": true
  }
}
```

### Protect a service key (Protect a key)
`PUT /v1/admin/users/{target_user_id}/keys/{key_prefix}/protection`

Marks an account's key as one that a portal holds: the account's owner neither sees nor revokes it.

### List service keys (List protected keys)
`GET /v1/admin/users/{target_user_id}/keys/protection`

Which protected keys of an account work, by their prefixes. A portal that was restored from a backup
finds here the keys that it made after it.

### End a service key (End a protected key)
`DELETE /v1/admin/users/{target_user_id}/keys/{key_prefix}/protection`

Ends a protected key for good, when its portal replaces it. 404 for a key that is not protected.

### Inspect a service key (Inspect)
`GET /v1/admin/users/{target_user_id}/protected-resources?key_prefix=ea_Ab3dE`

What a portal made for an account: the state of its protected key and of its Playground assistant.

### Get an account's access (Get access)
`GET /v1/admin/users/{target_user_id}/access`

Whether the account exists, which of its keys work, and when one was last used.

### Suspend an account (Suspend)
`POST /v1/admin/users/{target_user_id}/access/close`

Stops the keys of an account and cancels its unfinished Runs. Nothing is deleted. Keep `keys` of the answer:
[ending the suspension](#end-a-suspension) takes them.

### End a suspension (End a suspension)
`POST /v1/admin/users/{target_user_id}/access/open`

Lets the keys work again that suspending the account stopped, and no other.

```json
{"keys": ["ea_Ab3dE"]}
```

### List a user's vector stores (List vector stores)
`GET /v1/vector-stores/admin/by-user?owner_id=user_abc123`

The vector stores of any account.

```python
stores = client.vectors.get_stores_by_user("user_abc123")
```

### Read the platform's capacity (Read capacity)
`GET /v1/admin/capacity`

How much room the machine has, and what is asked of the sandbox, in numbers alone: nothing names an account. Ask every few
minutes and compare two answers: the counts go on from the sandbox's start, and no reader sets them back. An answer without
a `sandbox` says that the sandbox did not answer. `coding_tasks` are those that worked in the last day, by how they ended or
what they do now.

```answer
{
  "read_at": 1798848000,
  "machine": {
    "disk": {
      "used_bytes": 35433480192,
      "free_bytes": 64424509440,
      "used_inodes": 650000,
      "free_inodes": 12400000
    },
    "memory": {
      "total_bytes": 16374562816,
      "available_bytes": 7194070220,
      "swap_total_bytes": 0,
      "swap_free_bytes": 0
    },
    "processors": {
      "count": 2,
      "busy_seconds": 181440.5,
      "idle_seconds": 3447360.0,
      "stolen_seconds": 363.2
    }
  },
  "sandbox": {
    "executions": 1,
    "shells": 0,
    "coding": {
      "state": "ready",
      "started_at": 1798761600,
      "limits": {
        "sessions_total": 8,
        "sessions_per_owner": 2,
        "session_memory_bytes": 2147483648,
        "session_cpus": 2,
        "workspaces_per_owner": 10,
        "workspace_bytes": 1073741824,
        "idle_seconds": 600,
        "lifetime_seconds": 14400,
        "retention_seconds": 259200
      },
      "sessions": {
        "live": 1,
        "opened": 42,
        "closed": {"idle": 2, "run_ended": 39},
        "seconds_at": {"0": 84000.0, "1": 2100.5, "2": 300.0},
        "start_seconds": [0.84, 0.79]
      },
      "refused": {"owner": 1, "total": 0, "workspaces": 0, "failed": 0},
      "workspaces": {
        "count": 12,
        "owners": 5,
        "most_per_owner": 4,
        "bytes": 734003200,
        "removed": 7
      }
    }
  },
  "coding_tasks": {
    "since": 1798761600,
    "by_status": {"completed": 31, "failed": 2, "cancelled": 4, "in_progress": 1}
  }
}
```

# Platform services

## Tools: Web Browsing (Web tools)

The web reader, the search and the scratchpad as agents use them, one step at a time. For the web they need an
administrator's key; the scratchpad is that of a thread of yours.

### Read a web page (Read)
`POST /v1/tools/web/read`

Opens a page and answers its first part as text.

```json
{"url": "https://example.com/article"}
```

```python
text = client.tools.web_read("https://example.com/article")
```

```answer
{
  "content": "--- 🌐 WEB BROWSER: https://example.com/article ---\n--- 📊 SOURCE: Remote Browserless | VIEW: Page 0 of 1 ---\n--- 📏 SIZE: 86 chars total ---\n\nOpening hours\n\nThe museum opens at 9 and closes at 18.…"
}
```

### Scroll a web page (Scroll)
`POST /v1/tools/web/scroll`

Another part of a page that was read before.

```json
{"url": "https://example.com/article", "page": 1}
```

```python
text = client.tools.web_scroll("https://example.com/article", page=1)
```

```answer
{
  "content": "--- 🌐 WEB BROWSER: https://example.com/article ---\n--- 📊 SOURCE: Remote Browserless | VIEW: Page 1 of 1 ---\n--- 📏 SIZE: 86 chars total ---\n\nOn Tuesday the museum is closed.…"
}
```

### Search in a web page (Search in a page)
`POST /v1/tools/web/search`

Where a word stands in all parts of a page that was read before.

```json
{"url": "https://example.com/article", "query": "Tuesday"}
```

```python
text = client.tools.web_search("https://example.com/article", query="Tuesday")
```

```answer
{
  "content": "--- 🔍 SEARCH RESULTS: 'Tuesday' in https://example.com/article ---\n--- 📄 FOUND IN PAGE 1 ---\n…"
}
```

### Search the web (Search)
`POST /v1/tools/web/serp`

Asks the platform's search engine.

```json
{"query": "museums in Paris", "count": 5}
```

```python
text = client.tools.web_serp("museums in Paris", count=5)
```

```answer
{
  "content": "🔍 SEARCH RESULTS for 'museums in Paris' (1 found | Tier 1 → requires 2 sources):\n\n1. **Museums in Paris**  [via bing]\n   URL: https://example.com/article\n   Three to begin with.…"
}
```

### Read a thread's plan (Read the plan)
`POST /v1/tools/scratchpad/read`

The scratchpad of a thread as an agent reads it.

```json
{"thread_id": "thread_abc123"}
```

```python
text = client.tools.scratchpad_read("thread_abc123")
```

```answer
{
  "content": "--- 📝 RESEARCH SCRATCHPAD ---\n\nWORKING BODY\n------------\n1. Find three museums\n2. Compare opening hours\n\nAPPENDED ENTRIES\n----------------\n[1] The Louvre is closed on Tuesdays."
}
```

### Rewrite a thread's plan (Rewrite the plan)
`POST /v1/tools/scratchpad/update`

Replaces the scratchpad's text as an agent does.

```json
{"thread_id": "thread_abc123", "content": "1. Find three museums"}
```

```python
client.tools.scratchpad_update("thread_abc123", "1. Find three museums")
```

```answer
{
  "status": "success",
  "message": "Scratchpad updated successfully."
}
```

### Add to a thread's plan (Add a note)
`POST /v1/tools/scratchpad/append`

Adds a note to the scratchpad as an agent does.

```json
{"thread_id": "thread_abc123", "note": "The Louvre is closed on Tuesdays."}
```

```python
client.tools.scratchpad_append("thread_abc123", "The Louvre is closed on Tuesdays.")
```

```answer
{
  "status": "success",
  "message": "Note appended successfully."
}
```

## Tools: Sandbox Authorization (Computer)

### Open a computer session (Open a session)
`GET /v1/computer/session?room_id=thread_abc123`

A short-lived ticket to watch or use the shell that an assistant with the computer tool works in, and the address of its
WebSocket.

```python
session = client.computer.create_session("thread_abc123")
```

```answer
{"room_id": "thread_abc123", "token": "the-ticket", "ws_url": "wss://api.example.com/ws/computer"}
```

## Services (Checks and records)

What the platform's own programs ask of it: a portal and a billing service.

### Validate an API key (Validate a key)
`GET /v1/auth/validate-key`

Whose key the request carries. 401 when it is not valid.

```answer
{"user_id": "user_abc123", "valid": true}
```

### Bootstrap a Playground assistant (Playground assistant)
`POST /v1/assistants/playground/bootstrap`

Makes sure that the account has the portal's built-in assistant for `chat` or for `coding`, and answers it. Needs the
protected key that a portal holds; 403 for any other.

```json
{"model": "projectdavid/ergo-1.0"}
```

```python
assistant = client.assistants.bootstrap_playground_assistant(
    model="projectdavid/ergo-1.0"
)
```

```answer
{
  "id": "asst_playground_5a2e084061eae2209d14bb47650ce453f9b053745e55d047",
  "name": "Playground",
  "description": "Internal Playground assistant",
  "instructions": "",
  "tools": [],
  "meta_data": null,
  "max_tokens": null
}
```

### Get a tool invocation (Tool invocation)
`GET /v1/tool-invocations/{attempt_id}`

The record of one billed call of a tool, for a billing service to verify. An administrator's key.

```answer
{
  "attempt_id": "5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e",
  "owner_user_id": "user_abc123",
  "tool_name": "file_search",
  "run_id": "run_abc123",
  "thread_id": "thread_abc123",
  "assistant_id": "asst_abc123",
  "action_id": "act_abc123",
  "tool_call_id": "call_abc123",
  "price_version": "2027-01",
  "stores_requested": 1,
  "stores_succeeded": 1,
  "stores_failed": 0,
  "result_count": 5,
  "terminal_status": "completed",
  "billing_outcome": "billable",
  "started_at_us": 1798790400000000,
  "finished_at_us": 1798790401000000
}
```

### Get a sandbox session's record (Sandbox session)
`GET /v1/sandbox-billing/{session_id}`

The record of one billed coding session, for a billing service to verify. An administrator's key.

```answer
{
  "session_id": "5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e",
  "owner_user_id": "user_abc123",
  "run_id": "run_abc123",
  "attempt_id": "6b1f0a2c9d8e4f7ab3c5d6e7f8091a2b",
  "max_seconds": 14400,
  "price_version": "2027-01",
  "billed_ms": 93000,
  "terminal_status": "completed",
  "billing_outcome": "billable",
  "started_at_us": 1798790400000000,
  "finished_at_us": 1798790493000000
}
```

### Greet (Greeting)
`GET /`

Answers a greeting, as a sign that something listens here. Needs no key.

```answer
{"message": "Welcome to the API!"}
```
