# Contract: OpenAI-compatible chat completions (phase 1)

Built in phase 1 (merged into `dev` on 2026-12-18; the as-built notes are in
[tasks.md](../tasks.md), T006 to T016). The route is a client edge over Core's managed transport: it
speaks OpenAI Chat Completions to the caller and runs every completion as one accounted attempt of
the key's owner. A self-hosted deployment may also serve its own open models through it (section 4,
"The local source", and [clients-and-self-hosting.md](clients-and-self-hosting.md), section 4).
Rules: INV-IAM-10, INV-INF-08 to INV-INF-14 and INV-TRN-03
([proposed-invariants.md](proposed-invariants.md)). Facts it rests on: research.md E1 to E7, E28,
E33, E34, O2, O12. OpenAI's Responses API is the same completion in a second dialect, added by
tasks T048 on 2026-12-19 ([responses-api.md](responses-api.md), INV-INF-15), and Anthropic's
Messages API the same completion in a third dialect, under a prefix and a switch of its own,
added by tasks T076 on 2026-12-20 ([anthropic-messages.md](anthropic-messages.md), INV-INF-16).

## 1. Routes and switches

| Method and path | Purpose |
|---|---|
| `POST /v1/chat/completions` | one completion, streamed or not |
| `POST /v1/responses` | the same completion in the Responses API's terms ([responses-api.md](responses-api.md); T048) |
| `POST /anthropic/v1/messages` | the same completion in Anthropic's terms, mounted only when `ANTHROPIC_COMPAT_ENABLED` is `true` ([anthropic-messages.md](anthropic-messages.md); T076) |
| `GET /v1/models` | the models the key's owner may use through the route |
| `GET /v1/models/{model}` | one of them (the id may contain `/`) |

- `OPENAI_COMPAT_ENABLED` (default `false`). When it is not `true` the route's paths are not
  mounted and answer like any unknown path. `ANTHROPIC_COMPAT_ENABLED` (default `false`) mounts
  the Anthropic dialect alone, which uses the settings below as the other paths do
  ([anthropic-messages.md](anthropic-messages.md)).
- When it is `true` but the managed path is off (`BEDROCK_ENABLED`,
  `MANAGED_BILLING_TRANSPORT_ENABLED` and `MANAGED_BILLING_ROUTING_ENABLED` not all `true`),
  completions of managed models answer 503 `service_unavailable` and the list holds no managed
  model; it is empty unless the operator turns on another source.
- `OPENAI_COMPAT_SOURCES` (default `managed`) names the sources the route serves: `managed`, and,
  for self-hosted deployments, `local`, the open models that the deployment serves itself
  ([clients-and-self-hosting.md](clients-and-self-hosting.md), section 4; INV-INF-13). Provider keys
  are not a source (research M15).
- `POST /v1/completions` and every other route are unchanged.

## 2. The key

- The key is read from `Authorization: Bearer <key>` or from `X-API-Key: <key>`. When both are sent
  they must be the same key; otherwise 401.
- The key is verified by the one key check that exists (prefix lookup, hash, expiry, request
  tracking, the erasure fence). The billed account is the key's owner.
- Every refusal is 401 with the fixed text `Invalid or inactive API Key.` and the code
  `invalid_api_key`, whatever the reason (unknown, expired, revoked, owner under erasure, headers
  that disagree).
- Read-only keys (spec 015, in review) may list models and are refused for completions with 403
  `permission_denied`.
- A bearer sent to any other route is ignored, as today.

## 3. Request: `POST /v1/chat/completions`

The body is JSON of at most `OPENAI_COMPAT_MAX_BODY_BYTES` (default 4 MiB; larger is 413). Every
field below is checked before the attempt is claimed, so a refused request spends nothing.

### Honoured

| Field | Rule |
|---|---|
| `model` | required; an id from `GET /v1/models` (for example `projectdavid/qwen3-coder-next`), or a managed model's earlier id (section 8); otherwise 404 `model_not_found` |
| `messages` | required; 1 to `OPENAI_COMPAT_MAX_MESSAGES` (default 4,096) |
| message roles | `system`, `developer` (sent as `system`), `user`, `assistant`, `tool`; `function` is refused |
| message content | a string, or a list of parts. Text parts are concatenated in order (OpenHands sends lists, research O2); `cache_control` on a text part is ignored; an image part is accepted only for a model the registry marks as vision, and only as Core sends one to it: the data of a PNG or a JPEG in the URL itself, at most four in a request, each of at most 5 MiB and 16 million pixels (section 7); any other part is refused |
| `assistant` messages | may carry `tool_calls` (type `function`, `id`, `function.name`, `function.arguments` as a string) with empty or null content; a message of the route's own (section 5) is accepted as it came |
| `tool` messages | need a `tool_call_id` that answers a call of the closest preceding `assistant` message; otherwise 400 (a provider would refuse it after admission) |
| `tools` | 0 to `OPENAI_COMPAT_MAX_TOOLS` (default 128) tools of type `function`; a name matches `^[A-Za-z0-9_-]{1,64}$`; `parameters` is a JSON Schema object; `strict` is accepted and not applied |
| `tool_choice` | `auto`, `none`, `required`, or a named function that is declared; passed through |
| `stream` | `true` or `false` (default `false`) |
| `stream_options.include_usage` | when `true`, a usage chunk precedes `[DONE]` |
| `max_completion_tokens`, `max_tokens` | either (the same value if both); 1 to the model's completion cap; absent means the cap |
| `reasoning_effort` | `none`, `low`, `medium`, `high`, `xhigh` or `max` (spec.md, FR-113; since commit 421067f); for a model that takes no effort 400 `unsupported_parameter`; where the model list gives `supported_reasoning_efforts`, one of those, else 400 `invalid_value`; a model that takes an effort and lists none takes only `low`, `medium` or `high`, else 400 `invalid_value`; absent means the model's registry default |
| `stop` | a string or a list of 1 to 4 non-empty strings, sent to the provider as a list, for Qwen3 Next 80B A3B and Qwen3 Coder Next (decided on 2026-12-18, research M8 and O22); otherwise 400. `null`, `""` and `[]` mean none, for every model |

### Accepted and not applied

`temperature`, `top_p`, `presence_penalty`, `frequency_penalty`, `seed`, `parallel_tool_calls`,
`user`, `metadata`, `store`, `service_tier`, `prompt_cache_key`, `prompt_cache_retention`,
`safety_identifier`, a message's `name` and the `reasoning_content` of an assistant's message, which the
route itself puts there (section 5; named `messages.reasoning_content`, and shown to no model; tasks T138,
GAP-115). The managed transport keeps each model's verified
provider defaults (research E5), so these change nothing; a Run's own `temperature` and `top_p` do
reach the managed models that take them ([005](../../005-run-execution/spec.md), FR-020), and these
routes carry neither. The response names every one that was
sent in the header `X-ProjectDavid-Ignored-Params`, so that nothing is dropped silently. Nothing is
stored whatever `store` says. The prompt cache and safety hints replace `user` in OpenAI's API and
are treated as `user` is; OpenHands sends its conversation id as `prompt_cache_key` with every
request (decided on 2026-12-19, research O23 and D43).

### Refused with 400 naming the parameter

`n` other than 1, `logprobs`, `top_logprobs`, `logit_bias`, `response_format` other than
`{"type": "text"}`, `stop` for any other model (the provider documents it for GPT-OSS only,
research O19, and a live check found Ergo 1.0's turn ended with an empty answer, O22),
`prediction`, `modalities`, `audio`, `web_search_options`, `functions`, `function_call`, a
provider credential of any name, and any field not listed in this section.

## 4. Order of work and billing

1. Read and verify the key (section 2).
2. Parse and check the request (section 3); 400, 404 or 413 here spend nothing.
3. Take an in-flight slot of the owner (`OPENAI_COMPAT_MAX_IN_FLIGHT`, default 8); none free is 429
   `rate_limit_exceeded` with `Retry-After`.
4. Open the accounting scope with the owner, the requested model, no Run and no provider key; the
   managed transport then reserves and claims the attempt (the erasure fence runs here again) and
   asks the billing service to admit a hold. Insufficient credit is 402 `insufficient_quota` and the
   provider is not called.
5. Dispatch to the provider through the managed transport, unchanged. For a model whose host may serve the
   start of a prompt again the transport puts the owner's mark, one line, before the caller's messages and
   tools, so that no owner's request is served from another's (INV-INF-18, 007). It counts among the
   prompt's tokens: 51 characters, and as many again when the request has tools.
6. Stream or collect the reply (sections 5 and 6).
7. Finalise the attempt with the provider's final usage, and ask the billing service to settle it. A call that
   was not served is rejected instead (the hold is released).
8. Only then send `[DONE]`, or the non-streamed body. A settlement that the billing service does not acknowledge
   does not keep the reply back: the hold stays, and that service settles it from the attempt's record (research
   D134).
9. Release the slot when the call ends (also when anything above fails; the slot expires on its
   own if the process dies).

Which calls count as not served is stated once, in section 4 of
[the billing bridge's contract](../../007-inference-accounting/contracts/managed-billing.md): a request that the
provider names invalid or too long (section 7), one that it turns away or refuses to serve, one that it fails before a
reply begins (the operator bears the doubt, research D133), and one that found no connection. A 408, a refusal that
Core does not know and a connection that broke after the request had gone out keep the hold: the provider may have
served and charged the call.

A client that leaves does not cut a managed call short (decided on 2026-12-18, research D38): the
call runs to its end in a task of its own, steps 7 and 8 happen as if the client had stayed (with
nobody left to send `[DONE]` or the body to), and the slot is held until the call ends, so calls
that nobody reads still count against the owner's limit (INV-INF-09, INV-INF-14). The same holds
for a Run's call that its reader leaves. Only a shutdown of the process cancels such a call; its
hold then stays for reconciliation, as for any call the process dies in.

A caller who leaves a reply that is sent whole is looked for, because nothing tells the route: a
stream ends when its client goes, the server stops its generator and the call is given up, but a
body that is sent at the end has no such moment. While the route waits for the call (steps 5 to 7),
it asks whether the caller is still there at least once in every keepalive
(`OPENAI_COMPAT_KEEPALIVE_SECONDS`, 15), whether or not events keep coming, and also ends when the
server cancels the request. A caller who has gone ends the wait and the call is abandoned: a call
to a model of the `local` source is cancelled and gives its slot back at once, instead of running
for nobody until its end, and a call to a managed model is never cut short, as above. The request
is logged once, as a refusal with the code `client_closed_request` (499, in fixed words; nobody
reads the answer), and a cancel goes on (INV-INF-14). The same holds for the Responses and the
Messages dialects, whose non-streamed ends are the same wait.

| Outcome | Claims | Admissions | Settlements | Rejections | Provider called |
|---|---|---|---|---|---|
| success | 1 | 1 | 1 (asked once; the reply goes out whatever the answer) | 0 | yes |
| refused at steps 1 to 3 | 0 | 0 | 0 | 0 | no |
| insufficient credit | 1 | refused | 0 | 0 | no |
| provider confirms the request invalid | 1 | 1 | 0 | 1 | yes |
| provider turns the request away (HTTP 429), will not serve it (401, 403, 404, 413) or fails before a reply (5xx), or no connection to it is made | 1 | 1 | 0 | 1 (as on the Run path) | yes, or tried |
| provider fails in any other way | 1 | 1 | 0 | 0 (held for reconciliation, as on the Run path) | yes |
| no final usage at the end of the stream | 1 | 1 | 0 | 0 (held for reconciliation) | yes |
| client disconnects (managed model) | 1 | 1 | as if the client had stayed: the call runs to its end (INV-INF-14) | as if the client had stayed | yes |

### The local source (self-hosted deployments)

For a model of the `local` source, steps 1 to 3, 6 and 9 are the same. Step 4 opens the accounting
scope with the owner and the model, with no provider key; step 5 calls the deployment's own
inference through the worker that the Run path uses for that model (an active deployment from the
registry, or the deployment's configured server), never through the managed transport and never an
address the caller names. The client's tool calls and results reach the model in a form it reads
(PI-17). The vLLM worker writes the prompt as text itself: each call as an `<fc>` block of Core's
text protocol in its assistant turn and each result in a user turn named after its tool, for every
model family (research E37). The Ollama worker sends the exchange through Ollama's chat API in
Ollama's own shape, as Ollama's own OpenAI-compatible endpoint does: each call with its id, its name
and its arguments as the JSON object they encode, and each result with the `tool_name` of the call
it answers. Arguments that do not encode a JSON object are refused with 400 `invalid_value` naming
`messages` before Ollama is called, as that endpoint refuses them (research O23).
A fine-tuned model is resolved only for its owner (INV-TRN-03). There is no
admission, settlement or rejection, so 402 never applies and `[DONE]` or the body is sent when the
reply ends. The call is accounted as the Run path accounts a call to the deployment's own inference
(INV-INF-13). As built, that records no usage attempt: the accounting scope covers Hyperbolic,
Together AI and Bedrock only, on the Run path as on the route (research E35); whether these calls
are metered is M17.

## 5. Response, not streamed

`200` with a `chat.completion` object, sent after the request to settle (section 4):

- `id` (`chatcmpl-` and a random part), `object`, `created` (time of the response), `model` (as
  requested);
- one choice, `index` 0, with `message` (`role` `assistant`, `content` as a string or null,
  `tool_calls` when the model called tools, `reasoning_content` when the provider returned reasoning
  text and the maintainer keeps it, research M9) and `finish_reason` (`stop`, `length`, `tool_calls`
  or `content_filter`). A reply that ended while the model still reasoned is answered in the same way, with
  the reasoning that came, no content and its own finish reason, also where the model writes its reasoning
  into its text (GPT-OSS; GAP-109, tasks T133);
- `usage`: `prompt_tokens`, `completion_tokens`, `total_tokens`,
  `prompt_tokens_details.cached_tokens` (the part of the prompt that the host served from its prompt
  cache), and, when the provider reports them, `prompt_tokens_details.cache_write_tokens` (the part that it
  stored there, tasks T114, GAP-90) and `completion_tokens_details.reasoning_tokens`. These are the
  attempt's final usage, the numbers that were settled. The two parts of the prompt have prices of their
  own on some models ([prompt-caching.md](../../007-inference-accounting/contracts/prompt-caching.md) of
  007).

Headers: `X-Request-Id`, and `X-ProjectDavid-Ignored-Params` when any ignored parameter was sent.

## 6. Response, streamed

`200` with `text/event-stream`:

- `data: <chat.completion.chunk>` frames built from the provider's parsed deltas only (never a raw
  provider frame and never one of Core's internal frames): the first carries the role; then
  `content` deltas, `tool_calls` deltas (`index`, `id`, `function.name`, argument fragments) and
  `reasoning_content` deltas (if kept); the last choice chunk carries `finish_reason`;
- a usage chunk with `choices: []` when `stream_options.include_usage` is `true`;
- `data: [DONE]`, after the request to settle (section 4);
- `: keepalive` comment lines every `OPENAI_COMPAT_KEEPALIVE_SECONDS` (default 15) while no frame
  is due (an in-flight slot expires after `OPENAI_COMPAT_SLOT_SECONDS`, default 3,600, if the process
  that took it dies before it gives it back);
- on a failure after the stream began: one `data: {"error": {...}}` frame with a fixed text (section
  7), then the stream closes without `[DONE]`.

## 7. Errors

Every error is `{"error": {"message": <fixed text>, "type": <type>, "param": <name or null>, "code":
<code>}}`. No provider text, exception text, host, key or other tenant's identifier is ever part of
it.

| Status | `type` | `code` | When |
|---|---|---|---|
| 400 | `invalid_request_error` | `unsupported_parameter`, `invalid_value`, `unknown_parameter` | section 3; `param` names the field, whatever JSON value it holds (a list or an object where a word belongs is `invalid_value`), and is null for a body that is not a JSON object, nests more than 200 lists and objects inside each other or holds a number that JSON cannot carry, such as `NaN` or `1e999` (tasks T101, GAP-70; T137, GAP-114) |
| 400 | `invalid_request_error` | `context_length_exceeded` | the provider confirms that the messages and the requested completion exceed the model's window: its 400 `validation_error` with no parameter and a message that gives the maximum context length (research O22; decided on 2026-12-18, M8). Classified, never forwarded; `param` is `messages`; the hold is released. A refusal of any other shape is 502 `upstream_error` and its hold waits for reconciliation. Or, for a managed vision model, the request is longer than Core itself sends one at once, whatever its window holds: 4,000,000 bytes of messages and tools (their JSON in ASCII), of which each image counts 16,384. The text then names that limit, and nothing was claimed or held (tasks T139, GAP-116) |
| 400 | `invalid_request_error` | `invalid_value` | an image that Core does not send a managed vision model (section 3): `param` names its message, and the text is the one of Core's own that says why, such as `Managed vision requires a PNG or JPEG data URI.` |
| 400 | `invalid_request_error` | `provider_rejected` | the provider confirms the request invalid for another reason |
| 401 | `invalid_request_error` | `invalid_api_key` | section 2 |
| 402 | `insufficient_quota` | `insufficient_quota` | the billing service refuses the hold (research D8, M2) |
| 403 | `invalid_request_error` | `permission_denied` | a read-only key asks for a completion |
| 404 | `invalid_request_error` | `model_not_found` | unknown, private, outside the sources turned on, or not available model; the text does not say which |
| 413 | `invalid_request_error` | `request_too_large` | the body is over the limit |
| 429 | `rate_limit_exceeded` | `rate_limit_exceeded` | no in-flight slot; `Retry-After` is set |
| 502 | `server_error` | `upstream_error` | the provider failed, or its reply came without the final usage that a settlement needs (the non-streamed body is not sent) |
| 503 | `server_error` | `service_unavailable` | the managed path is switched off (for a managed model) |

The official OpenAI client retries 408, 409, 429 and every status from 500 (research O12); 402 is
therefore not retried, and an agent out of credit stops.

## 8. `GET /v1/models`

```json
{"object": "list", "data": [
  {"id": "projectdavid/qwen3-coder-next", "object": "model", "created": 1797465600,
   "owned_by": "projectdavid", "context_window": 262144, "max_completion_tokens": 16384,
   "supports_tools": true, "supports_vision": false, "supports_reasoning_effort": false}
]}
```

- Only the public managed models (and those commissioned for the owner) while the managed path is
  on, plus, with `local`, the deployment's own open models that the key's owner may use; an empty
  list otherwise. For a local model, `context_window` comes from its deployment's record or
  `MODEL_LIMITS`, `max_completion_tokens` from `MODEL_LIMITS` or else 4,096, and the `supports_*`
  fields are left out.
- The `id` of a public managed model is its name for customers, `projectdavid/<name>`, and the replies of the
  three routes, the Runs, the Assistants and the usage records name the model so. Its earlier id,
  `bedrock/<route>`, is still taken wherever a request names a model.
- `created` is a fixed value per model kept in the registry, not the time of the request.
- `context_window` comes from the capability data that the maintainer provides (research M8) and,
  until that data gives it, from the provider's documentation (research O18), a rounded figure
  stated as its lower bound, or from a live check (research O22); it is left out for a model whose
  window none of these gives. The example's 262,144 is the limit that the endpoint reported for
  Qwen3 Coder Next, whose card rounds it to 256K; the limit counts the requested output tokens
  with the input.
- `max_input_bytes`, only on the managed vision models, is what Core sends the model at most in one request
  (section 7): 4,000,000 bytes of messages and tools, whatever its `context_window` holds (tasks T139).
- `supports_reasoning_effort` says whether a managed model takes a reasoning effort, and
  `supported_reasoning_efforts`, on each model that takes one, which values it takes: those of its
  registry entry (Kimi K3 and K3.1), else `low`, `medium` and `high` (section 3; spec.md, FR-113).
- `GET /v1/models/{model}` returns one entry, or 404 `model_not_found` like an unknown model.

## 9. Logs and records

One structured line per request: request id, owner (as the usage ledger identifies it), model,
stream, status, error code, attempt id, token counts and duration. Never a message, a tool
definition, a tool argument, a reply, reasoning text, a provider error text or a key. The inference
usage attempt is the only record; no Thread, Message, Run or Action is created.

## 10. Client settings (examples, not part of the contract)

| Client | Settings |
|---|---|
| OpenAI Python client | `OpenAI(base_url="https://<core-host>/v1", api_key="<key>")`, model `projectdavid/qwen3-coder-next` |
| OpenHands (LiteLLM) | custom model `openai/projectdavid/qwen3-coder-next`, base URL `https://<core-host>/v1`, API key `<key>` |
| `curl` | `-H "Authorization: Bearer <key>"` on `POST https://<core-host>/v1/chat/completions` |
