## Overview

Build assistants that hold a conversation, search your documents, use tools and write code, with one key for all of it.

Four things work together:

- An **assistant** has the settings: a model, instructions and tools.
- A **thread** is one conversation.
- A **message** is what somebody said in it.
- A **Run** has an assistant answer a thread.

Every address of this reference begins with `https://api.example.com`. Requests and answers are JSON.

### An answer in five calls

Install the SDK for Python and tell it the address and your key:

```bash
pip install projectdavid

export ENTITIES_BASE_URL="https://api.example.com"
export ENTITIES_API_KEY="ea_…"
```

```python
from projectdavid import ContentEvent, Entity

client = Entity()

assistant = client.assistants.create_assistant(
    name="Guide", model="projectdavid/ergo-1.0", instructions="Answer briefly."
)
thread = client.threads.create_thread()
message = client.messages.create_message(
    thread_id=thread.id,
    assistant_id=assistant.id,
    content="What should I see in Paris in one day?",
)
run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)

stream = client.synchronous_inference_stream
stream.setup(
    thread_id=thread.id,
    assistant_id=assistant.id,
    message_id=message.id,
    run_id=run.id,
)
for event in stream.stream_events(model=assistant.model):
    if isinstance(event, ContentEvent):
        print(event.content, end="", flush=True)
```

The next question goes into the same thread, and the assistant remembers what was said.

### Where to go next

- Let an assistant [search your documents](#create-a-vector-store), [call your own functions](#create-an-assistant) or
  [use an MCP server](#register-an-mcp-server).
- Read about the models, whose key they need, what they cost and how a call can fail:
  [Inference](https://github.com/project-david-ai/projectdavid-monorepo/blob/main/apps/core/docs/inference.md).
- Use a program that speaks OpenAI's or Anthropic's API already: [compatible APIs](#openai-compatible).

## Authentication

Every request carries your key in the header `X-API-Key`:

```bash
curl "$ENTITIES_BASE_URL/v1/assistants" -H "X-API-Key: $ENTITIES_API_KEY"
```

A key belongs to one account and sees what belongs to that account. What another account has is answered like something
that does not exist: with 404, or as an empty list. Another account itself and its keys answer 403.

A key is shown once, when it is made. Keep it on your server and out of pages that a browser loads.

A **read-only key** begins with `ro_`. It may look at everything that you have, and it can create, change, run and revoke
nothing: 403. [Create one](#create-an-api-key) with `read_only=true`.

The [compatible APIs](#openai-compatible) also take the key as `Authorization: Bearer`, because the programs that speak
them send it so.

## Errors

A request that fails has a status that says why, and a JSON body whose `detail` says it in words:

```json
{"detail": "Thread already has a non-terminal run."}
```

| Status | What it means | What to do |
|---|---|---|
| 400 | The request can't be done as it is. | Read `detail`. |
| 401 | There is no key, or it isn't known. | Check `X-API-Key`. |
| 402 | Your credit isn't enough. | Add credit. |
| 403 | This key may not do that. | Use a full key, or an administrator's. |
| 404 | It doesn't exist, or it isn't yours. | Check the id. |
| 409 | Something else is going on, or it happened already. | Look at the object, then try again. |
| 413 | What you sent or asked for is too large. | Send less, or take a download link. |
| 422 | A field is missing or has a value that doesn't fit. | `detail` names the field. |
| 429 | Too much at once. | Wait a moment, or as long as `Retry-After` says, then ask again. |
| 500 | Something failed here. | Try again; if it stays, tell us. |
| 503 | A part of the platform is busy or switched off. | Try again later. |

Each key may make 300 requests a minute, 50 of them at once, unless whoever runs this deployment set other numbers.
Ten more wait for their turn, two seconds at most, so a program that asks for one thing after the other is slowed
down and never refused. What goes beyond that gets 429, and nothing was done with it.

With 422 the `detail` is often a list, with the place of each field that doesn't fit:

```json
{
  "detail": [
    {"type": "missing", "loc": ["body", "thread_id"], "msg": "Field required"}
  ]
}
```

Where a program may want to act on the reason, a `code` stands beside `detail`, such as `insufficient_credit`. The
compatible APIs answer errors in the form of the API that they follow.

## Lists

A long list comes a page at a time. `limit` says how many, and `after` names the last one that you have:

```bash
curl "$ENTITIES_BASE_URL/v1/runs?limit=100&after=run_abc123" -H "X-API-Key: $ENTITIES_API_KEY"
```

| Field of the answer | What it says |
|---|---|
| `data` | the page |
| `has_more` | whether there is another |
| `first_id`, `last_id` | the ends of this page; `last_id` is the next `after` |

Three kinds of list have their own mark for the next page instead of an id: give `next_cursor` back as the parameter that
the operation names, and keep the filters as they were. A few short lists come whole, as a plain array.

Times are seconds since 1970 where a field is a number, microseconds where its name ends in `_us`, and ISO 8601 in UTC
where it is text.

## Streaming

[A completion](#create-a-completion) of a Run is a stream of server-sent events: lines that begin with `data: `, each
with one JSON object, and `data: [DONE]` at the end. A line `: keepalive` comes every 15 seconds in between.

```
data: {"type": "status", "status": "started", "run_id": "run_abc123"}

data: {"type": "content", "content": "Start at the Louvre, ", "run_id": "run_abc123"}

data: [DONE]
```

| `type` | In the SDK | What it is |
|---|---|---|
| `content` | `ContentEvent` | the next piece of the answer |
| `reasoning` | `ReasoningEvent` | the next piece of the model's thinking |
| `tool_call_manifest` | `ToolCallRequestEvent` | a function of yours is asked for, with the id that its result needs |
| `tool_call` | | the same call as the model wrote it |
| `status` | | `started`, `processing`, `complete` or `cancelled` |
| `error` | `WebStatusEvent` with the status `failed` | the Run failed: words in `content`, often with a `code` |

The platform's own tools add frames of their own while they work. Ignore a type that you don't know.

Closing the stream cancels the Run. A coding Run that was started with `keep_running` goes on, and its stream can be
[taken up again](#follow-a-coding-run-s-stream).

### Functions of your own

When the assistant wants a function of yours, run it and hand in the result. In the SDK that is one call, and the stream
goes on by itself:

```python
from projectdavid import ContentEvent, ToolCallRequestEvent


def run_tool(name: str, arguments: dict) -> str:
    return "Paris: mild, 18 °C"


for event in stream.stream_events(model="projectdavid/ergo-1.0"):
    if isinstance(event, ToolCallRequestEvent):
        event.execute(run_tool)
    elif isinstance(event, ContentEvent):
        print(event.content, end="", flush=True)
```

Without the SDK: [submit the result](#submit-a-tool-s-result) under the id of the action, and ask for the
[completion](#create-a-completion) of the same Run again.
