# Contract: model names, provider keys and usage

Reverse engineered from `dev` at `e0e16e4` (2026-12-26): `routers/inference_router.py`,
`routers/provider_keys_router.py`, `routers/usage_router.py`, `services/provider_key_service.py`,
`services/inference_usage_query_service.py`, `clients/bedrock_models.py`. Rules: FR-022 to FR-025,
FR-027, FR-029 and FR-030. Every route asks for the caller's API key (`X-API-Key`). The compatible
routes (`/v1/chat/completions`, `/v1/responses`, `/anthropic/v1/messages`) are specified in
[016](../../016-coding-agent/spec.md).

## 1. Model names

A public managed model is named `projectdavid/<name>`; its internal route `bedrock/<upstream>` is
accepted in its place ([data-model.md](../data-model.md) lists them). Core keeps and bills the internal
route. What the owner reads (a Run, an Assistant, an attempt, a summary, a reply that is not
streamed) shows the public id and the provider `projectdavid`, and no upstream name. Every other model
keeps the name that the caller gives it, whose first segment is its provider.

## 2. Credentials of a call of `POST /v1/completions`

The Run route (`stateless: false`) and the stateless mode (`stateless: true`) read them the same way.

| Provider of the model | `provider_key_id` | `api_key` |
|---|---|---|
| `hyperbolic` | required | refused (422) |
| `together-ai`, `deepseek-ai` | used when given | used when no id is given (older callers); both are refused (422) |
| managed (`projectdavid`, `bedrock`) | refused (422) | refused (422) |
| any other | refused (422) | passed on |

- A key id that is not the caller's, is revoked or is of another provider: 404
  `Provider key unavailable`, without saying which.
- Missing encryption or fingerprint configuration: 503.
- A managed model while the managed path is off, or in the stateless mode: 503
  `Inference provider unavailable.`
- A model of a provider is never called with a credential of the operator.

## 3. Reasoning effort

`reasoning_effort` may be given with a Run's completion request, with a Run and with an Assistant: one of
`none`, `low`, `medium`, `high`, `xhigh`, `max`. Today Kimi K3.1 and K3 take them all, by default `low`,
and the models of DeepSeek's own API (`deepseek-ai/`) take `none`, `low`, `high` and `max`, by default what
DeepSeek has them think with. An effort that the model does not take is refused with 422, except an
Assistant's own, which a Run of another model goes without. The first of the request's, the Run's and
the Assistant's effort is sent (FR-025). What the compatible routes accept is in
[016](../../016-coding-agent/spec.md).

## 4. Provider keys (`/v1/provider-keys`)

| Method and path | Body | Answer |
|---|---|---|
| `POST /v1/provider-keys` | `provider` (`[a-z][a-z0-9_-]{0,63}`, lowercased), `api_key` (not blank, at most 16,384 bytes), `name` (optional, at most 128) and nothing else | 201 the key; 200 the existing key for a secret that the owner has registered; 503 without the keys of encryption and fingerprinting |
| `GET /v1/provider-keys` | | the owner's keys, revoked ones too, newest first |
| `GET /v1/provider-keys/{id}` | | the key; 404 `Provider key not found` |
| `PATCH /v1/provider-keys/{id}` | `name` and nothing else | the key; 404 |
| `DELETE /v1/provider-keys/{id}` | | 204, also for a key already revoked; 404; 409 `Provider credential cannot be revoked` |

A key is `id`, `owner_id`, `provider`, `name`, `created_at`, `revoked_at`: never the secret, its
fingerprint or the credential's id (INV-INF-07). The secret is never replaced; an owner revokes and
registers anew. When the operator replaces the keys that protect the stored secrets, an owner notices nothing:
each key keeps its id and works, and the same secret registered again is still answered 200 (INV-INF-31).

## 5. Usage (`/v1/usage`)

| Method and path | Answer |
|---|---|
| `GET /v1/usage` | totals of the owner's attempts, and groups with `group_by` = `provider`, `model`, `assistant`, `thread` or `day` (UTC midnight in microseconds) |
| `GET /v1/usage/attempts` | `limit` (1 to 100, default 50) attempts, newest first, `has_more`, and `next_cursor` for `after` |
| `GET /v1/usage/attempts/{attempt_id}` | one attempt; a foreign id is answered like a missing one (404) |

- Filters: `start_us` and `end_us` (half open, UTC microseconds of the reservation), `provider`,
  `model` (the requested model, by either name), `assistant_id` (the one that executed), `thread_id`,
  `run_id` (the Run or its verified root), `provider_key_id`.
- A summary counts provider reports and estimates apart, names how many attempts are in flight and how
  many have no usable measurement, and says for each count how many attempts it covers. The top-level
  counts are the provider's reports. A count that nothing reported is null, not zero.
- An attempt with conflicting provider response ids shows no counts.
- Coverage is of recorded attempts only ([data-model.md](../data-model.md), "Which calls are recorded").
- More than 1,000 groups, a bad filter or cursor: 422. Where `INFERENCE_USAGE_PERSISTENCE` is not `1`
  and `MANAGED_BILLING_TRANSPORT_ENABLED` is not `true`: 503, and a Run shows no `usage`.
- A Run's `usage` (owner's read of a Run) sums its direct and delegated attempts.
- Summaries and attempts carry the same six counts: input, output, total, read from the cache, written to
  it, and reasoning.

## 6. Error codes of a failed Run

An error event of a Run's stream holds fixed words and, where the cause is one of these, `code`:
`insufficient_credit`, `output_limit_exceeded`, `context_window_exceeded`, `provider_config_error`
(FR-027). `insufficient_credit` comes from the billing service's refusal. The others follow from what failed: the
provider's status, the machine code of its error, or the way in which its reply ended, and never from the words
of a message (FR-025 of [005](../../005-run-execution/spec.md)). A reply that is not streamed carries the same words
and the same code, with 402 for `insufficient_credit` and 500 for the others. What a caller reads and does in each
case is in [the reference](../../../apps/core/docs/inference.md#8-when-a-call-fails).
