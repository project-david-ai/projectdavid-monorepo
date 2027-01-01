# Contract: OpenAI's Responses API on the route (tasks T048)

Built on 2026-12-19 (the as-built note is in [tasks.md](../tasks.md), T048). `POST /v1/responses`
is the route's second dialect: a request is checked into the request that Chat Completions makes,
runs as the same completion, and its events are written back as a Response. Everything that
[chat-completions.md](chat-completions.md) states about the switches, the key, the sources, the
limits, the order of work and billing, the error object and the logs holds here unchanged; this
contract states what differs. Rules: INV-IAM-10, INV-INF-08 to INV-INF-15 and INV-TRN-03. Facts it
rests on: research.md O36 (what Codex sends and reads) and D82 (the design).

## 1. Route

| Method and path | Purpose |
|---|---|
| `POST /v1/responses` | one response, streamed or not |

- It is mounted with the other paths of the route, when `OPENAI_COMPAT_ENABLED` is `true`, and
  takes the same key (chat-completions.md, section 2): read-only keys are refused with 403
  `permission_denied`.
- The route stores no response, so there is no `GET /v1/responses/{id}`, no cancel, no delete and no
  list of input items; those paths answer like any unknown path.
- The models are those of `GET /v1/models`, from the sources that the operator turned on.

## 2. Request

The body is JSON of at most `OPENAI_COMPAT_MAX_BODY_BYTES`. Every field is checked before the
attempt is claimed, so a refused request spends nothing.

### Honoured

| Field | Rule |
|---|---|
| `model` | required; an id from `GET /v1/models`; otherwise 404 `model_not_found` |
| `input` | required; a string (one user message) or a list of 1 to `OPENAI_COMPAT_MAX_MESSAGES` items |
| `instructions` | a string; sent to the model as the first system message |
| message items | `type` `message`, or no `type` and a `role`. Roles `user`, `system`, `developer` (sent as `system`) and `assistant`. Content is a string or a list of parts: `input_text` for every role but `assistant`; `input_image` with `image_url` for `user` only, for a model the registry marks as vision (as on Chat Completions; `detail` `auto`, `low` or `high`); `output_text` and `refusal` for `assistant`, joined into one text. `id` and `status` are accepted |
| `function_call` items | `call_id` (1 to 256 characters), `name`, `arguments` (a string), and `namespace` for a function of a namespace; `id` and `status` are accepted. Calls in a row form one turn of the model, in their order; a call that follows a function's output, or opens the input, starts a turn |
| `function_call_output` items | `call_id` must answer a call of the closest preceding turn of the model, as a `tool` message must on Chat Completions; otherwise 400 naming `input[<i>].call_id` (a provider would refuse it after admission). `output` is a string, or a list of `input_text` parts, joined |
| `tools` | `function` tools (`name`, `description`, `parameters`, `strict`) and `namespace` tools (`name`, `description` and a non-empty list of `function` tools), at most `OPENAI_COMPAT_MAX_TOOLS` functions in all. A function of a namespace is offered to the model as `<namespace>__<name>`, with the namespace's description before its own; that name must match `^[A-Za-z0-9_-]{1,64}$` and differ from every other function's |
| `tool_choice` | `auto`, `none`, `required` (with tools), or `{"type": "function", "name": ...}` naming a declared function outside a namespace |
| `stream` | `true` or `false` (default `false`) |
| `max_output_tokens` | 1 to the model's completion cap; absent means the cap |
| `reasoning.effort` | `none`, `low`, `medium`, `high`, `xhigh` or `max`, checked as `reasoning_effort` on Chat Completions (chat-completions.md, section 3; spec.md, FR-113): any other value is 400 `invalid_value` |
| `text.format` | `{"type": "text"}` only |
| `truncation` | `disabled` only (the default) |
| `background`, `store` | `false` (the defaults); `store` `true` is accepted and not applied (below) |

### Accepted and not applied

`temperature`, `top_p`, `parallel_tool_calls`, `user`, `metadata`, `service_tier`,
`prompt_cache_key`, `prompt_cache_retention`, `prompt_cache_options`, `safety_identifier`,
`client_metadata` and `max_tool_calls`, as on Chat Completions; and, of this dialect:

| Sent | Named as | What happens |
|---|---|---|
| `store` `true` | `store` | nothing is stored, whatever `store` says |
| `include` naming anything | `include` | nothing extra is returned (no encrypted reasoning, no logprobs) |
| `reasoning.summary`, `reasoning.generate_summary` | the same | no summary is written; the reasoning text, when the provider returns it, comes back as a `reasoning` item (research M9) |
| `text.verbosity` | `text.verbosity` | the model's default |
| `stream_options.include_obfuscation` `true` | the same | no obfuscation field is added |
| `strict` `true` on a function | `strict` | strict validation is not applied |
| a hosted web search tool (`web_search`, `web_search_2025_08_26`, `web_search_preview`, `web_search_preview_2025_03_11`) | `tools.<type>` | the model is not offered it (Codex declares it with every request, research O36) |
| `reasoning` items in `input` | `input.reasoning` | not sent to the model, as the managed models are not sent their earlier reasoning |
| `phase` on an assistant message, `annotations` and `logprobs` on its parts | `input.phase`, `input.annotations`, `input.logprobs` | not sent to the model |

Each is named in the response header `X-ProjectDavid-Ignored-Params`, in sorted order.

### Refused with 400 naming the parameter

- `unsupported_parameter`: `previous_response_id`, `conversation` and `prompt` (stored state; the
  route keeps none), `background` `true`, `top_logprobs`, `context_management`, `moderation`,
  `image`, `background_options`, `truncation` `auto`, `text.format` other than text, a provider
  credential of any name; an item of another type (`item_reference`, a hosted tool's call or output,
  a custom tool's call or output: `input[<i>].type`); a content part of another type (an
  `input_file`, an `input_audio`) or in a role that cannot carry it; an image's `file_id`; a part of
  a function's output that is not text (`input[<i>].output[<j>].type`); a tool of another type
  (hosted tools other than web search, `custom`, `mcp` and others: `tools[<i>].type`); a
  `tool_choice` of a hosted, custom or allowed-tools kind; `reasoning.effort` for a model without
  reasoning effort; an image for a model without vision (`input[<i>].content`).
- `unknown_parameter`: any other field, at the top or inside an item, a part, a tool, `reasoning`,
  `text` or `stream_options`.
- `invalid_value`: a value of the wrong type or outside its range, with the path of the field
  (`input`, `input[3].call_id`, `tools[2].name`, `max_output_tokens`, `reasoning.effort`).

## 3. Order of work and billing

As chat-completions.md, section 4, with the dialect's own ends: the Response body (not streamed) or
the `response.completed` or `response.incomplete` event (streamed) takes the place of the chat
completion's body or `[DONE]`, and is sent only after the provider's final usage and, for a managed
model, the request to settle (INV-INF-09). The table of outcomes holds unchanged, a client that leaves does
not cut a managed call short (INV-INF-14), a caller who leaves a Response that is sent whole ends a
call to a model of the `local` source and gives its slot back, as in chat-completions.md, section 4
(INV-INF-14), and a model of the `local` source is served without admission or settlement
(INV-INF-13).

## 4. Response, not streamed

`200` with a Response object, sent after the request to settle:

- `id` (`resp_` and a random part), `object` `response`, `created_at`, `model` (the model's id);
- `status` `completed`, or `incomplete` with `incomplete_details.reason` `max_output_tokens` (the
  model's turn ended at the completion budget) or `content_filter`;
- `output`, in the order the model produced it: a `reasoning` item (its text as one
  `reasoning_text` part) when the provider returned reasoning text, a `message` item (role
  `assistant`, one `output_text` part), and, last, one `function_call` item for each call, with its
  `call_id`, `name` and `arguments`, and `namespace` for a function of a namespace (its own name,
  not the flat one);
- `usage`: `input_tokens`, `input_tokens_details.cached_tokens` and, when the provider reports it,
  `input_tokens_details.cache_write_tokens` (tasks T114, GAP-90), `output_tokens`,
  `output_tokens_details.reasoning_tokens` and `total_tokens`, the attempt's final usage, the
  numbers that were settled;
- the request's own values: `instructions`, `max_output_tokens`, `metadata`, `parallel_tool_calls`,
  `reasoning.effort`, `tool_choice` and `tools`; and the route's fixed ones: `store` `false`,
  `background` `false`, `previous_response_id` null, `truncation` `disabled`, `text.format` text,
  `reasoning.summary`, `temperature`, `top_p` and `user` null. A request whose values a reply could not
  repeat is refused before the call (chat-completions.md, section 7; tasks T137, GAP-114).

Headers: `X-Request-Id`, and `X-ProjectDavid-Ignored-Params` when anything in section 2's second
list was sent.

## 5. Response, streamed

`200` with `text/event-stream`. Each event is an `event: <type>` line and a `data: <json>` line, and
its `sequence_number` counts from 0:

1. `response.created` and `response.in_progress`, each with the Response in status `in_progress`.
2. Text and reasoning, as they arrive: `response.output_item.added` and
   `response.content_part.added`, then `response.output_text.delta` or
   `response.reasoning_text.delta` events, then `response.output_text.done` or
   `response.reasoning_text.done`, `response.content_part.done` and `response.output_item.done`.
   A change from reasoning to text, or back, closes one item and opens the next.
3. When the model's turn ends, each function call whole, in the order of the provider's indexes:
   `response.output_item.added` (status `in_progress`, empty arguments), one
   `response.function_call_arguments.delta` with all its arguments,
   `response.function_call_arguments.done` and `response.output_item.done`. Calls are not streamed
   piece by piece, since a provider's deltas of several calls may interleave.
4. Only after the final usage and, for a managed model, the request to settle: `response.completed` or
   `response.incomplete`, with the whole Response, usage included.

`: keepalive` comment lines come every `OPENAI_COMPAT_KEEPALIVE_SECONDS` while no event is due. On a
failure after the stream began, one `response.failed` event closes it: its Response has `status`
`failed`, no usage, and `error` `{"code", "message"}` with the fixed code and text of
chat-completions.md, section 7; no `response.completed` or `response.incomplete` follows. Codex
retries a failure whose code it does not know (research O36), as the official client retries 5xx.

## 6. Errors

Before the stream begins, every error is the error object of chat-completions.md, section 7, with
the same statuses, types and codes; `param` names the field in this dialect's terms (section 2), and
an input longer than the model's window, or than Core itself sends a managed vision model, is 400
`context_length_exceeded` with `param` `input`. No
provider text, exception text, host, key or other tenant's identifier is ever part of an error,
streamed or not.

## 7. Logs and records

As chat-completions.md, section 9: one structured line per request, with the route's name
`responses`; never an input item, the instructions, a tool, an argument, an output, reasoning text,
a provider error text or a key. The inference usage attempt is the only record; no Thread,
Message, Run or Action is created, and no response is kept (INV-INF-10, INV-INF-15).

## 8. Client settings (examples, not part of the contract)

| Client | Settings |
|---|---|
| Codex CLI | in `config.toml`: `model = "projectdavid/qwen3-coder-next"`, `model_provider = "projectdavid"`, `model_context_window = 262144`, and a `[model_providers.projectdavid]` table with `name = "Project David"`, `base_url = "https://<core-host>/v1"`, `env_key = "PROJECTDAVID_API_KEY"` and `wire_api = "responses"`; the key in that variable |
| OpenAI Python client | `OpenAI(base_url="https://<core-host>/v1", api_key="<key>")`, then `client.responses.create(...)` or `client.responses.stream(...)` |
| `curl` | `-H "Authorization: Bearer <key>"` on `POST https://<core-host>/v1/responses` |

The platform's shipped nginx passes `/v1/responses` as it passes `/v1/chat/completions` (its
location `/`, without buffering); a proxy of the operator's own must not buffer the stream either.
