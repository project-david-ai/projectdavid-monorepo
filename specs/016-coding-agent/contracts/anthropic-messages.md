# Contract: Anthropic's Messages API on the route (tasks T076)

Built on 2026-12-20 (the as-built note is in [tasks.md](../tasks.md), T076).
`POST /anthropic/v1/messages` is the route's third dialect: a request is checked into the request
that Chat Completions makes, runs as the same completion, and its events are written back as a
Message. Everything that [chat-completions.md](chat-completions.md) states about the key, the
sources, the limits, the order of work and billing and the logs holds here unchanged; this contract
states what differs. Rules: INV-IAM-10, INV-INF-08 to INV-INF-14, INV-INF-16 and INV-TRN-03. Facts
it rests on: research.md O37 (what Claude Code sends and reads) and D83 (the design).

## 1. Route

| Method and path | Purpose |
|---|---|
| `POST /anthropic/v1/messages` | one message, streamed or not |

- It has a switch of its own, `ANTHROPIC_COMPAT_ENABLED` (default `false`); when it is not `true`
  the path is not mounted and answers like any unknown path. It uses the route's other settings
  (`OPENAI_COMPAT_SOURCES`, `OPENAI_COMPAT_MAX_*`, `OPENAI_COMPAT_KEEPALIVE_SECONDS`) and is
  independent of `OPENAI_COMPAT_ENABLED`.
- Its prefix is its own because `POST /v1/messages` is Core's own messages route, which is
  untouched. A client's base URL is `https://<core-host>/anthropic`, to which it adds
  `/v1/messages`; a query string (Claude Code sends `?beta=true`) changes nothing.
- The key is read as chat-completions.md, section 2, states: from `x-api-key` (Anthropic's header)
  or from `Authorization: Bearer`; both, when present, must be the same key. Read-only keys are
  refused with 403. `anthropic-version` and `anthropic-beta` are read by nobody.
- There is no `POST /anthropic/v1/messages/count_tokens`, no batch and no model list under this
  prefix: those paths answer like any unknown path. The models are those of `GET /v1/models`, from
  the sources that the operator turned on.

## 2. Request

The body is JSON of at most `OPENAI_COMPAT_MAX_BODY_BYTES`. Every field is checked before the
attempt is claimed, so a refused request spends nothing.

### Honoured

| Field | Rule |
|---|---|
| `model` | required; an id from `GET /v1/models`; otherwise 404 |
| `max_tokens` | required, as on Anthropic's own service; 1 to the model's completion cap |
| `messages` | required; 1 to `OPENAI_COMPAT_MAX_MESSAGES` messages, sent to the model in their order |
| `system` | a string or a list of text blocks, joined; sent to the model as the first system message |
| a `user` message | a string, or a list of blocks: `tool_result` blocks first, then `text` and `image` blocks (an image as `base64` data of `image/jpeg`, `image/png`, `image/gif` or `image/webp`, or as a `url`, for a model the registry marks as vision; what Core sends such a model is less, PNG and JPEG data alone, as on Chat Completions, and the rest is refused with the reason) |
| a `tool_result` block | its `tool_use_id` must answer a `tool_use` of the closest preceding assistant message, as a `tool` message must on Chat Completions; otherwise 400 naming `messages.<i>.content.<j>.tool_use_id` (a provider would refuse it after admission). Its `content` is a string, or a list of `text` blocks, joined; it reaches the model as a `tool` message |
| an `assistant` message | a string, or a list of `text` and `tool_use` blocks (`id` of 1 to 256 characters, `name`, `input` an object), sent as one assistant turn whose calls keep the caller's ids |
| a `system` message in `messages` | a string or text blocks, sent as a system message in its place (Claude Code sends them, research O37) |
| `tools` | custom tools (`name` matching `^[A-Za-z0-9_-]{1,64}$`, `description`, `input_schema`), at most `OPENAI_COMPAT_MAX_TOOLS` offered; a tool with `defer_loading` `true` is never offered and does not count (below) |
| `tool_choice` | `auto`, `none`, `any` (with tools; sent as `required`), or `tool` with the `name` of an offered tool |
| `stream` | `true` or `false` (default `false`) |
| `stop_sequences` | at most four non-empty strings, for a model whose family honours them, as `stop` on Chat Completions |
| `thinking` | `adaptive` or `enabled` asks for reasoning to be shown (below); `display` `summarized` (or none) shows it and `omitted` hides it |
| `output_config.effort` | `low`, `medium` or `high`, checked for the model as on Chat Completions; `xhigh` and `max` are sent as they are to a model that lists them and as `high` to one that takes the plain three (spec.md, FR-113). For a model without reasoning effort it is accepted and not applied (below) |
| `context_management` | only the edit `clear_thinking_20251015`, which holds already: the route never sends earlier thinking to a model |

### Accepted and not applied

| Sent | Named as | What happens |
|---|---|---|
| `temperature`, `top_p`, `top_k`, `metadata`, `service_tier`, `cache_control`, `speed` | the same | the model's defaults; no prompt cache is marked |
| `output_config.effort` for a model without reasoning effort | `output_config.effort` | the model's default (Claude Code sends an effort with every request) |
| an `output_config` in a system message of `messages` | `messages.output_config.effort` | not sent; a message that carries nothing else is left out |
| `thinking` `disabled` | `thinking.type` | a model that reasons does so whatever it is told; its reasoning is not shown |
| `thinking.budget_tokens` | the same | no budget is set apart for reasoning |
| `thinking` or `redacted_thinking` blocks in an assistant message | `messages.thinking`, `messages.redacted_thinking` | not sent to the model, as the managed models are not sent their earlier reasoning |
| `is_error` `true` on a tool result | `is_error` | a `tool` message has no such mark; the result's text is sent |
| `strict`, `eager_input_streaming` on a tool | the same | strict validation is not applied; a call's input comes whole (section 5) |
| `disable_parallel_tool_use` `true` | `tool_choice.disable_parallel_tool_use` | the model may still make several calls |
| `cache_control` on a block, `citations` empty, `caller` and `toolset_name` empty on a `tool_use` | not named | nothing |

Each named one is in the response header `X-ProjectDavid-Ignored-Params`, in sorted order.

### Refused with 400 naming the parameter

The message is `<parameter>: <text>` (section 6).

- Not supported: `container`, `mcp_servers`, `thread` and `fallbacks` (what only Anthropic's own
  service does), a provider credential of any name, `output_config.format` and
  `output_config.task_budget`; a tool of another type than custom (server tools such as web search,
  code execution, the computer or tool search: `tools.<i>.type`); a block of another type (a
  document, a search result, a server tool's call or result: `messages.<i>.content.<j>.type`); a
  part of a tool result that is not text, including a `tool_reference`, which would load a tool on
  demand (`messages.<i>.content.<j>.content.<k>.type`); an image from a stored file; `citations` on
  a text block; a `caller` or a `toolset_name` on a `tool_use` (a call that a program or an MCP
  toolset made on Anthropic's service); a context edit other than clearing thinking; stop
  sequences for a model that does not honour them (`stop_sequences`); an image for a model without
  vision (`messages.<i>.content`).
- Extra inputs are not permitted: any other field, at the top or inside a message, a block, a
  tool, `tool_choice`, `thinking`, `output_config` or `context_management`.
- Invalid value: a value of the wrong type or outside its range, with the path of the field
  (`max_tokens`, `messages.2.content.0.tool_use_id`, `tools.1.name`, `thinking.display`); a
  `tool_result` after text in its message; a role other than `user`, `assistant` and `system`.

Claude Code recovers from the refusal of a `tool_reference` by itself: it sends the request again
without tool search, every tool offered (research O37).

## 3. Order of work and billing

As chat-completions.md, section 4, with the dialect's own ends: the Message body (not streamed) or
the `message_delta` and `message_stop` events (streamed) take the place of the chat completion's
body or `[DONE]`, and are sent only after the provider's final usage and, for a managed model, the
request to settle (INV-INF-09). The table of outcomes holds unchanged, a client that leaves does not cut a
managed call short (INV-INF-14), a caller who leaves a Message that is sent whole ends a call to a
model of the `local` source and gives its slot back, as in chat-completions.md, section 4 (INV-INF-14),
and a model of the `local` source is served without admission or settlement (INV-INF-13).

## 4. Response, not streamed

`200` with a Message, sent after the request to settle:

- `id` (`msg_` and a random part), `type` `message`, `role` `assistant`, `model` (the model's id);
- `content`, in the order the model produced it: `thinking` blocks (the reasoning text, `signature`
  empty) only when reasoning is shown, `text` blocks, and, last, one `tool_use` block for each call,
  with its `id`, `name` and `input`, the JSON object the model wrote;
- `stop_reason`: `max_tokens` when the model's turn ended at `max_tokens`, `refusal` when the
  provider's content filter ended it, `tool_use` when the reply has calls, otherwise `end_turn`;
  `stop_sequence` is null;
- `usage`: `cache_read_input_tokens` (the part of the prompt that the host served from its prompt cache),
  `cache_creation_input_tokens` (the part that it stored there, 0 for a host that reports none; tasks T114,
  GAP-90), `input_tokens` (the rest of the prompt) and `output_tokens`, the attempt's final usage, the
  numbers that were settled; zero for a model of the `local` source, whose servers report none.

Headers: `request-id` and `X-Request-Id` (the same value), and `X-ProjectDavid-Ignored-Params` when
anything in section 2's second list was named.

## 5. Response, streamed

`200` with `text/event-stream`. Each event is an `event: <type>` line and a `data: <json>` line:

1. `message_start`, with the Message: empty `content`, null `stop_reason`, usage zero.
2. Text and shown reasoning, as they arrive: `content_block_start`, then `text_delta` or
   `thinking_delta` events in `content_block_delta`, then `content_block_stop`. A change from
   reasoning to text, or back, closes one block and opens the next.
3. When the model's turn ends, each call whole, in the order of the provider's indexes:
   `content_block_start` with the `tool_use` block (`input` `{}`), one `input_json_delta` with all
   of its input, and `content_block_stop`. A call whose input is not a JSON object, nests deeper than
   a request may or holds a number that JSON cannot carry fails the reply (section 6); a call left
   unfinished by `max_tokens` is left out, and the stop reason says so.
4. Only after the final usage and, for a managed model, the request to settle: `message_delta`, with the
   `stop_reason` and the whole usage, and `message_stop`.

`ping` events come every `OPENAI_COMPAT_KEEPALIVE_SECONDS` while no event is due. On a failure
after the stream began, one `error` event closes it, `{"type": "error", "error": {"type",
"message"}}` with a fixed type and text (section 6); no `message_delta` or `message_stop` follows.

## 6. Errors

Every refusal is Anthropic's error object, with the request's id:

```json
{"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens: Invalid value for this parameter."}, "request_id": "..."}
```

| Status | `error.type` |
|---|---|
| 400 | `invalid_request_error` |
| 401 | `authentication_error` |
| 402 | `billing_error` |
| 403 | `permission_error` |
| 404 | `not_found_error` |
| 413 | `request_too_large` |
| 429 | `rate_limit_error` (with `Retry-After`) |
| 502, 503, 504 | `api_error` |

The statuses are those of chat-completions.md, section 7, and the message is its fixed text, with
the field it names first (`<parameter>: <text>`); an unknown field's text is
`Extra inputs are not permitted`. A body gets such an answer whatever JSON it holds: a list or an
object where a word belongs is refused by its field's name, and a body that is not a JSON object,
nests more than 200 lists and objects inside each other or holds a number that JSON cannot carry
names no field (tasks T101, GAP-70; T137, GAP-114). An input longer than the model's window is 400
`invalid_request_error` with the message `prompt is too long: the messages and max_tokens exceed
the model's context window`, on which Claude Code compacts its conversation and goes on (research
O37); one that is longer than Core itself sends a managed vision model gets the same message with that
limit behind it (chat-completions.md, section 7; tasks T139). No provider text, exception text, host, key or other tenant's identifier is ever part of an
error, streamed or not.

## 7. Logs and records

As chat-completions.md, section 9: one structured line per request, with the route's name
`anthropic.messages`; never a message, the system text, a tool, an input, a result, reasoning text,
a provider error text or a key. The inference usage attempt is the only record; no Thread, Message,
Run or Action is created (INV-INF-10, INV-INF-16).

## 8. Client settings (examples, not part of the contract)

| Client | Settings |
|---|---|
| Claude Code | `ANTHROPIC_BASE_URL=https://<core-host>/anthropic`, `ANTHROPIC_API_KEY=<key>`, `--model projectdavid/qwen3-coder-next` (or `ANTHROPIC_MODEL`), `CLAUDE_CODE_MAX_OUTPUT_TOKENS` at most the model's completion cap (16384 for Qwen3 Coder Next; Claude Code asks for 32000 otherwise, which is refused), `CLAUDE_CODE_MAX_CONTEXT_TOKENS` the model's window from `GET /v1/models`, and `CLAUDE_CODE_ATTRIBUTION_HEADER=0` so that the system text is the same on every turn |
| Anthropic Python client | `Anthropic(base_url="https://<core-host>/anthropic", api_key="<key>")`, then `client.messages.create(...)` or `client.messages.stream(...)` |
| `curl` | `-H "x-api-key: <key>"` on `POST https://<core-host>/anthropic/v1/messages` |

Anthropic does not support Claude Code with models other than Claude through a gateway (research
O37): what works is what the route was tested with, and a later version of Claude Code may send a
field that the route refuses by name. The platform's shipped nginx passes `/anthropic/` as it
passes `/v1/` (its location `/`, without buffering); a proxy of the operator's own must not buffer
the stream either.
