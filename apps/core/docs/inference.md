# Inference: which model, whose key, who pays

How a request reaches a model through Core, what it costs and how it can fail. Every example on this page runs as a
test against the real application, and the tables are compared with the code
([test_inference_docs.py](../../../tests/invariants/test_inference_docs.py), INV-INF-32). What other programs build on
is specified in one contract each; [the last section](#11-which-document-says-what) lists them.

## 1. Three kinds of model

The first part of a model's name says who serves the model and whose key Core uses.

| | Managed | On your provider key | On the deployment's own servers |
|---|---|---|---|
| Names | `projectdavid/…` | `together-ai/…`, `hyperbolic/…`, `deepseek-ai/…` | `ollama/…`, `vllm/…` |
| Core calls the model with | the operator's credential | your key | no credential of its own |
| Who is charged | you, by the operator: credit is held before a call and charged after it | you, by the provider | nobody |
| Key in the request | none; one is refused | the id of your registered key | none |
| Recorded under `/v1/usage` | always | when the operator records usage | never |
| A single reply without a thread | the compatible routes | the stateless mode | the stateless mode; the compatible routes where the operator offers it |

What follows the first part is the provider's own name for the model, slashes included:
`together-ai/openai/gpt-oss-120b`. Any other first part is refused with 422. A bare `gpt-oss-120b` names nobody who
serves it, so no Run can use it. Core also takes the older names of the managed models, which begin with `bedrock/`, and
answers with the names of this page.

## 2. The managed models

| Model | Window | Longest reply | Images | Effort of a Run | `stop` | `temperature`, `top_p` |
|---|---|---|---|---|---|---|
| `projectdavid/ergo-1.0` | 1,048,568 | 131,072 | no | `medium`, fixed | no | set by the model |
| `projectdavid/kimi-k3.1` | 1,000,000 | 262,144 | yes | yours, else `low` | no | set by the model |
| `projectdavid/kimi-k3` | 1,000,000 | 262,144 | yes | yours, else `low` | no | set by the model |
| `projectdavid/gpt-oss-120b` | 128,000 | 16,000 | no | `medium`, fixed | no | 0 to 1 |
| `projectdavid/gpt-oss-20b` | 128,000 | 16,000 | no | `medium`, fixed | no | 0 to 1 |
| `projectdavid/qwen3-next-80b-a3b` | 256,000 | 8,192 | no | none | yes | 0 to 1 |
| `projectdavid/qwen3-coder-next` | 262,144 | 16,384 | no | none | yes | 0 to 1 |
| `projectdavid/qwen3-vl-235b-a22b` | 256,000 | 2,048 | yes | none | no | 0 to 1 |

- Window and reply are counted in tokens. The window holds the input and the reply together.
- `GET /v1/models` lists the models with their limits for a program to read ([section 4](#4-calling-a-model)).
- `stop` exists on the compatible routes alone, which also take the efforts `low`, `medium` and `high` for Ergo and
  GPT-OSS.
- A Run that names `temperature` or `top_p` for a model that sets its own, or a value above 1, is refused with 422. An
  Assistant's value is left out or held to 1 instead, because the Assistant may also be used with other models.
- All of them are there where the operator has switched managed inference on. Where it is off, a call answers 503
  `Inference provider unavailable.`
- Core knows no price. Those of the hosted service are at <https://projectdavid.co.uk/models>.

## 3. Keys

**Your Project David key** says who you are. It goes into the header `X-API-Key`; the compatible routes also take
`Authorization: Bearer`. The SDK reads it from `ENTITIES_API_KEY`, and the address of Core from `ENTITIES_BASE_URL`. A
read-only key reads and runs no model (403).

**A provider key** pays a provider for the models of the second kind. Register it once. Core stores it encrypted, no
answer contains it again, and a request names it by its id:

```python
import os

from projectdavid import ContentEvent, Entity, ToolCallRequestEvent

client = Entity()

key = client.provider_keys.create(
    provider="together-ai", api_key=os.environ["TOGETHER_API_KEY"], name="Together"
)
print(key.id)
```

| Models | `provider_key_id` | `api_key`, a key in the request itself |
|---|---|---|
| `projectdavid/…` | refused | refused |
| `hyperbolic/…` | required | refused |
| `together-ai/…`, `deepseek-ai/…` | use this | taken from older programs; not both |
| `ollama/…`, `vllm/…` | refused | not used |

Refused is 422, before anything runs. An id that is not yours, that you revoked or that belongs to another provider is
404 `Provider key unavailable.`, without saying which. `client.provider_keys.revoke(key.id)` ends a key at Core for
good; a key that got out has to be ended at the provider too.

The operator's credential is used for managed models and nothing else. Where it is kept is in
[section 10](#10-for-operators).

## 4. Calling a model

### In a thread, with a Run

A Run lets an Assistant answer a message of a thread. It uses the Assistant's tools, and the answer stays in the thread.

```python
MODEL = "projectdavid/ergo-1.0"

guide = client.assistants.create_assistant(
    name="Guide", model=MODEL, instructions="Answer in one sentence."
)


def ask(content, model=MODEL, assistant=guide, **options):
    """Ask a question in a new thread, and print the answer while it comes."""
    thread = client.threads.create_thread()
    message = client.messages.create_message(
        thread_id=thread.id, assistant_id=assistant.id, role="user", content=content
    )
    run = client.runs.create_run(
        assistant_id=assistant.id, thread_id=thread.id, model=model
    )
    stream = client.synchronous_inference_stream
    stream.setup(
        thread_id=thread.id,
        assistant_id=assistant.id,
        message_id=message.id,
        run_id=run.id,
        **options,
    )
    for event in stream.stream_events(model=model):
        if isinstance(event, ContentEvent):
            print(event.content, end="", flush=True)
        elif isinstance(event, ToolCallRequestEvent):
            event.execute(lambda name, arguments: FUNCTIONS[name](**arguments))
    return client.runs.retrieve_run(run.id)


run = ask("How is Paris in May?")
print(run.status.value)
```

On your own key only the model's name and the key's id are new:

```python
ask("How is Paris in May?", "together-ai/openai/gpt-oss-120b", provider_key_id=key.id)
```

The same without the SDK:

```bash
post() {
  curl -sS "$ENTITIES_BASE_URL$1" -d "$2" \
    -H "X-API-Key: $ENTITIES_API_KEY" -H "Content-Type: application/json"
}

assistant=$(post /v1/assistants '{"name": "Guide", "model": "projectdavid/ergo-1.0"}' | jq -r .id)
thread=$(post /v1/threads '{}' | jq -r .id)
both="\"thread_id\": \"$thread\", \"assistant_id\": \"$assistant\""
message=$(post /v1/messages "{$both, \"role\": \"user\", \"content\": \"How is Paris?\"}" | jq -r .id)
run=$(post /v1/runs "{$both, \"id\": \"\", \"created_at\": 0, \"expires_at\": 0}" | jq -r .id)

post /v1/completions "{$both, \"message_id\": \"$message\", \"run_id\": \"$run\",
  \"model\": \"projectdavid/ergo-1.0\"}"
```

The form of a new Run asks for an id and two times. Core sets its own, whatever they say.

The answer is the stream of [section 5](#5-what-the-stream-says). With `"stream": false` it is one JSON object, after
the whole Run: `run_id`, `content`, `type`, `model` and `elapsed_s`.

### A single reply, without a thread

Models of the second and third kind answer in the stateless mode. Nothing is stored, and no tool is used:

```bash
curl -sS "$ENTITIES_BASE_URL/v1/completions" \
  -H "X-API-Key: $ENTITIES_API_KEY" -H "Content-Type: application/json" \
  -d "{\"stateless\": true, \"model\": \"together-ai/openai/gpt-oss-120b\",
       \"provider_key_id\": \"$PROVIDER_KEY_ID\", \"prompt\": \"Name three rivers.\",
       \"max_tokens\": 200}"
```

It takes a `prompt` or up to 32 `messages`, and `max_tokens` up to 4,096 (256 if you say nothing). In the SDK it is
`client.inference.create_stateless_completion(...)`, which takes the key itself (`provider_api_key`) and not its id, so
it serves Together AI and DeepSeek, not Hyperbolic.

A managed model answers 503 there. It is asked through a compatible route:

### From a program that speaks OpenAI's or Anthropic's API

| Route | The API that it follows |
|---|---|
| `GET /v1/models` | OpenAI's list of models, with the limits |
| `POST /v1/chat/completions` | OpenAI's Chat Completions |
| `POST /v1/responses` | OpenAI's Responses |
| `POST /anthropic/v1/messages` | Anthropic's Messages |

```bash
curl -sS "$ENTITIES_BASE_URL/v1/chat/completions" \
  -H "Authorization: Bearer $ENTITIES_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "projectdavid/kimi-k3.1", "messages": [{"role": "user", "content": "Say hello."}]}'
```

Give the program the address of Core and your Project David key. The settings for the OpenAI library, Codex, Claude Code
and OpenHands, and what each route takes, are in its contract: [Chat Completions](../../../specs/016-coding-agent/contracts/chat-completions.md),
[Responses](../../../specs/016-coding-agent/contracts/responses-api.md),
[Messages](../../../specs/016-coding-agent/contracts/anthropic-messages.md). These routes keep no conversation and run no
tool, and they are there where the operator has switched them on.

## 5. What the stream says

A Run streams server-sent events: lines of `data: {…}`, and `data: [DONE]` at the end. A comment line, `: keepalive`,
comes every 15 seconds in between.

| `type` | In the SDK | What it is |
|---|---|---|
| `status` | `stream_chunks` only | `started`, `processing` and `complete`; `cancelled` when the Run was cancelled |
| `content` | `ContentEvent` | the next piece of the answer |
| `reasoning` | `ReasoningEvent` | the next piece of the model's thinking |
| `tool_call` | `stream_chunks` only | a function call as the model wrote it |
| `tool_call_manifest` | `ToolCallRequestEvent` | the same call as Core asks it of you, with the id that its result needs |
| `error` | `WebStatusEvent` with the status `failed` | the Run failed: words in `content`, and a `code` ([section 8](#8-when-a-call-fails)) that only `stream_chunks` shows |

Core's own tools add frames of their own while they work. Ignore a type that you don't know.

A caller that closes the stream cancels the Run. A coding Run that was started with `keep_running` goes on.

## 6. Functions, images, effort, cancelling

**Functions.** Declare them on the Assistant. The stream hands you each call, `execute` sends your result, and the Run
goes on by itself:

```python
FUNCTIONS = {"get_weather": lambda city: f"{city}: mild, 18 °C"}

forecaster = client.assistants.create_assistant(
    name="Forecaster",
    model=MODEL,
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
ask("How is the weather in Paris?", assistant=forecaster)
```

**Images.** The models with "yes" in the table read PNG and JPEG: at most 4 in a request, 5 MiB each, 10 MiB together,
16 million pixels and 8,192 pixels a side.

```python
import base64
from pathlib import Path

picture = base64.b64encode(Path("chart.png").read_bytes()).decode()
ask(
    [
        {"type": "text", "text": "What does this chart show?"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{picture}"}},
    ],
    "projectdavid/kimi-k3.1",
)
```

**Effort.** `none`, `low`, `medium`, `high`, `xhigh` or `max`, for the models that take yours. The first of the
request's, the Run's and the Assistant's counts:

```python
ask("Plan a week in Paris.", "projectdavid/kimi-k3.1", reasoning_effort="high")
```

**The longest reply.** An Assistant without `max_tokens` may use all of the model's. Set it to hold less credit for a
call, and not above the number in the table: a Run with a higher one fails.

**Cancelling.** `client.runs.cancel_run(run.id)` stops a Run, and its stream ends with the status `cancelled`.

## 7. What happens around a call

| Step | Managed | On your provider key |
|---|---|---|
| The request comes | a key in it is refused | your registered key is looked up and decrypted for this call |
| Before the call | it is recorded, then credit is held for the most that it can cost | it is recorded, where the operator records usage |
| The call | with the operator's credential; it runs to its end, whoever still reads it | with your key; it ends when its reader leaves |
| After the reply | the provider's count is recorded, the call is charged by it, and the rest of the hold is free again | the provider's count is recorded; the provider charges you |
| The provider fails | the hold is free again at once if the model can't have answered; else the billing service settles it from the record | nothing of Core's is open |

How a managed call is paid:

1. **The most it can read.** A token is at least one byte, so Core counts the bytes of the messages and the tools, adds
   16,384 for each image and 1,024 on top, and stops at the model's window.
2. **The hold.** The operator's billing service holds credit for that input and for the longest reply. If your credit
   is enough for the input and not for the whole reply, it may allow a shorter one, and the model is asked for no more
   than that. If it allows none, no model is called: `insufficient_credit`.
3. **The charge.** What the provider counted is charged, never more than was held. A reply that you stop reading, or a
   Run that you cancel, is charged for what the model wrote.

A Run that uses tools calls the model once for each step, and every call is held and charged by itself. Core keeps no
balance and no price: both are the billing service's ([contract](../../../specs/007-inference-accounting/contracts/managed-billing.md)).

## 8. When a call fails

Before the model is asked, the request gets a status:

| Status | When | What to do |
|---|---|---|
| 401 | there is no Project David key, or Core doesn't know it | check `X-API-Key` |
| 403 | the key is read-only, or the thread or the Assistant isn't the Run's | use a full key; send the ids of the Run |
| 404 | the Run or the provider key isn't there for you | check the id |
| 409 | the Run is being answered, or it has ended | wait for it; for another answer create a new Run |
| 422 | the model's name, a setting or the kind of key doesn't fit | the text says what |
| 503 | managed inference is off here, or Core can't read stored keys | ask the operator |

Once the Run has begun, its stream ends with an `error` frame, the Run is `failed`, and its `last_error` says why as
well. Without a stream the answer is 402 for `insufficient_credit` and 500 for the rest, with the same words and code.

| `code` | The words contain | What to do |
|---|---|---|
| `insufficient_credit` | `Insufficient available credit for this request.` | add credit, or send less |
| `context_window_exceeded` | `This conversation exceeds the model's context window.` | start a new thread, or take a model with a larger window |
| `output_limit_exceeded` | `The model reached its output token limit before completing the answer.` | a function call was cut off: ask for less at once |
| `output_limit_exceeded`, or none | `The model finished its turn without an answer or a tool call.` | it was asked twice. With the code, it had spent the whole reply on thinking, or on a call that was cut off: ask for less at once. Without it: try again, or take another model |
| `provider_config_error` | `Provider configuration error.` | check your key, and that its account may use the model |
| `provider_config_error` | `The account of your provider key has no balance left.` | add credit at the provider |
| none | `Stream error: the run was stopped by an internal error.` | try again with a new Run; this is also what a busy or failing provider looks like |

DeepSeek's own API has more words for its failures ([guide](deepseek-provider.md)), and so has a coding Run.

**A reply that reaches its limit** ends the Run as `completed`, with the words it has. The compatible routes say
`length`, as their APIs do.

**Trying again.** A Run is executed once, so the same request sent twice is not charged twice: the second one gets 409.
After a failure create a new Run in the same thread, where the message still is. Core does not repeat a failed call by
itself, except for a coding Run, which makes a few more tries.

## 9. Usage

```python
month = client.usage.summary(group_by="model")
for group in month.groups:
    print(group.key, group.input_tokens, group.output_tokens)

for call in client.usage.list_attempts(limit=10).data:
    print(call.requested_model, call.transport_status, call.total_tokens)
```

The counts are the provider's: input, output and their total, and, where it reports them, the input that it read from or
wrote to its cache and the output that was thinking. `null` is not zero: nothing was reported. Filters, paging and the
fields are in the [contract](../../../specs/007-inference-accounting/contracts/models-keys-and-usage.md).

## 10. For operators

The settings down to `INTERNAL_TLS_CA_FILE` are for the managed models alone.

| Setting | Meaning |
|---|---|
| `BEDROCK_ENABLED` | `true`: Core may call the managed models' host, Amazon Bedrock |
| `BEDROCK_BASE_URL` | `https://bedrock-runtime.<region>.amazonaws.com/openai/v1`, and no other form |
| `BEDROCK_API_KEY_FILE` | absolute path of a file with the Bedrock API key |
| `BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE` | `true`: the other way to ask Kimi's host for its cache ([contract](../../../specs/007-inference-accounting/contracts/prompt-caching.md)) |
| `MANAGED_BILLING_TRANSPORT_ENABLED` | `true`: Core may speak to your billing service, without which no managed call is sent |
| `MANAGED_BILLING_ROUTING_ENABLED` | `true`: callers may use the managed models |
| `MANAGED_BILLING_BRIDGE_URL` | address of the billing service, `https` |
| `MANAGED_BILLING_BRIDGE_SECRET_FILE` | absolute path of a file with the secret that both share, 64 lowercase hex characters |
| `MANAGED_BILLING_ALLOW_DEV_HTTP` | `true`: plain HTTP to the billing service, for local development |
| `INTERNAL_TLS_CA_FILE` | certificate authority of the billing service's address, if it is your own |
| `OPENAI_COMPAT_ENABLED`, `ANTHROPIC_COMPAT_ENABLED` | `true`: the compatible routes are there |
| `INFERENCE_USAGE_PERSISTENCE` | `1`: calls on callers' keys are recorded too, and `/v1/usage` answers |
| `PROJECT_DAVID_CREDENTIAL_KEY`, `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY` | protect the stored provider keys; how to replace them is in [SECURITY.md](../SECURITY.md) |
| `TOGETHER_BASE_URL`, `HYPERBOLIC_BASE_URL` | address of the provider's API. Without it every call to that provider fails; the commands that prepare a deployment set both |
| `DEEPSEEK_BASE_URL` | another address for DeepSeek's API, if the deployment goes through a gateway |
| `OLLAMA_BASE_URL`, `VLLM_BASE_URL` | addresses of your own model servers |

A managed setting that is missing or malformed stops the managed calls and nothing else. Keep the two files out of the
checkout, `.env`, the image, command lines and logs. Mount them read-only into the `api` service, and into no other:

```yaml
services:
  api:
    environment:
      BEDROCK_API_KEY_FILE: /run/secrets/bedrock_api_key
    secrets: [bedrock_api_key]
secrets:
  bedrock_api_key:
    file: /etc/projectdavid/bedrock_api_key
```

`pdavid provision-billing` prepares the billing part of a local deployment
([guide](../../../LOCAL_DEV_BILLING_SETUP.md)).

## 11. Which document says what

Each contract has one place. Change it there.

| Contract | Place |
|---|---|
| The managed models and their limits | the registry, [bedrock_models.py](../src/api/entities_api/clients/bedrock_models.py); section 2 and the [data model](../../../specs/007-inference-accounting/data-model.md) are compared with it |
| Model names, provider keys, usage | [models-keys-and-usage.md](../../../specs/007-inference-accounting/contracts/models-keys-and-usage.md) |
| Hold, charge and release; the billing service's requests | [managed-billing.md](../../../specs/007-inference-accounting/contracts/managed-billing.md) |
| The providers' prompt caches | [prompt-caching.md](../../../specs/007-inference-accounting/contracts/prompt-caching.md) |
| The compatible routes and their clients | [chat-completions.md](../../../specs/016-coding-agent/contracts/chat-completions.md), [responses-api.md](../../../specs/016-coding-agent/contracts/responses-api.md), [anthropic-messages.md](../../../specs/016-coding-agent/contracts/anthropic-messages.md) |
| Runs, their states and their settings | [spec 005](../../../specs/005-run-execution/spec.md) |
| DeepSeek's own API | [deepseek-provider.md](deepseek-provider.md) |
| The rules, each with its proofs | [invariants.md](../../../specs/007-inference-accounting/contracts/invariants.md) |
