# DeepSeek's own API

Core runs the models that DeepSeek serves itself, on the caller's own DeepSeek key. Core adds no key of
its own and bills nothing for these calls: DeepSeek charges the account that the key belongs to. The
requirements are FR-032 of [spec 005](../../../specs/005-run-execution/spec.md), the rule is INV-RUN-26.

## Models

The name is `deepseek-ai/` and then DeepSeek's own name for the model.

| Model | Context | Longest reply | Reads images |
|---|---|---|---|
| `deepseek-ai/deepseek-flash` | 1,048,576 tokens | 393,216 tokens | yes |
| `deepseek-ai/deepseek-v4-pro` | 1,048,576 tokens | 393,216 tokens | no |

These figures are DeepSeek's, read on 2027-01-01. Core needs no release for a model that DeepSeek brings
out later: it is served under its name, and DeepSeek says what it can do. `deepseek-chat` and
`deepseek-reasoner`, which DeepSeek ended on 2026-07-24, are refused with 422 and the names above.

DeepSeek's models on Together AI and Hyperbolic (`together-ai/deepseek-ai/…`, `hyperbolic/…`) are
different routes with other keys. [Inference: which model, whose key, who pays](inference.md) says what all
routes have in common.

## Your key

Register it once. Core stores it encrypted, and no answer ever contains it.

```python
import os

from projectdavid import Entity

client = Entity()  # reads ENTITIES_API_KEY and ENTITIES_BASE_URL

key = client.provider_keys.create(
    provider="deepseek-ai",
    api_key=os.environ["DEEPSEEK_API_KEY"],
    name="DeepSeek",
)
```

## A run

```python
assistant = client.assistants.create_assistant(
    name="Analyst",
    model="deepseek-ai/deepseek-flash",
    instructions="Answer briefly.",
)
thread = client.threads.create_thread()
message = client.messages.create_message(
    thread_id=thread.id,
    assistant_id=assistant.id,
    role="user",
    content="Which is larger, 9.11 or 9.9?",
)
run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)

stream = client.synchronous_inference_stream
stream.setup(
    thread_id=thread.id,
    assistant_id=assistant.id,
    message_id=message.id,
    run_id=run.id,
    provider_key_id=key.id,
    reasoning_effort="high",  # optional
)
for chunk in stream.stream_chunks(model="deepseek-ai/deepseek-flash"):
    if chunk.get("type") == "content":
        print(chunk["content"], end="", flush=True)
```

Over HTTP the same call is `POST /v1/completions` with `model`, `provider_key_id` and, if you like,
`reasoning_effort`. Everything else is as with every other provider: the events of the stream, your own
functions, Core's tools, Agent Mode, the coding tool, and the way a run ends.

## Thinking

| `reasoning_effort` | What DeepSeek is asked |
|---|---|
| not given | nothing: the model thinks as DeepSeek has it by default |
| `none` | not to think |
| `low`, `high`, `max` | to think with that effort |

The first of the request's, the run's and the assistant's value counts. Any other value is refused with
422; an assistant's own that the model does not take is left out. While a model thinks, DeepSeek pays no
attention to `temperature`.

The thinking is streamed as `reasoning` events. If a run uses tools, DeepSeek wants the thinking behind
every earlier reply of the thread back with each request, and refuses the request without it. So Core
keeps it with the reply, in `meta_data.reasoning_content` of the message. You can read it there. Core sends
it to DeepSeek and to no other provider, and it is deleted with the message.

## When a call fails

| What happened | Code | Words of `last_error` and of the error event begin with |
|---|---|---|
| The key is wrong, or the account may not use the model | `provider_config_error` | `Provider configuration error.` |
| The account has no balance | `provider_config_error` | `The account of your provider key has no balance left.` |
| DeepSeek did not answer or was too busy | none | `The model's provider did not answer or was too busy.` |
| The reply broke off on its way | none | `The model's reply did not arrive whole.` |
| DeepSeek held the reply back | none | `The model's provider withheld its reply or a part of it.` |
| A tool call was cut off at the limit of output tokens | `output_limit_exceeded` | `The model reached its output token limit` |
| The thread has images and the model reads none | none | `This DeepSeek model reads text only:` |

A reply in words that reaches its limit ends the run as `completed`, with the words that it has.

## Usage

Where the operator records usage (`INFERENCE_USAGE_PERSISTENCE=1`), a call is listed under `/v1/usage` with
its input, its output, the part of the input that DeepSeek had in its cache, and the part of the output that
was thinking.

## For operators

- Core reaches `https://api.deepseek.com`. Set `DEEPSEEK_BASE_URL` only if your deployment goes through a
  gateway of its own.
- The API container needs a way out to that host. No other setting is needed, and no package was added.
- These models are for callers who bring a key. They are not part of the managed models and have no price
  in Core.

## What was tested

Every proof runs against a stand-in that answers as DeepSeek documents it, and that refuses what DeepSeek
documents that it refuses (`tests/invariants/test_deepseek_provider.py`). No call to DeepSeek itself was
made.
