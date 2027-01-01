# Contract: the managed billing bridge

Reverse engineered from `dev` at `e0e16e4` (2026-12-26):
`clients/managed_billing_bridge.py`, `clients/unified_async_client.py`,
`clients/bedrock_runtime_config.py`. Rules: FR-023, FR-026 to FR-028, INV-INF-09, INV-INF-14 and
INV-INF-18 ([invariants.md](invariants.md)).

A managed model is called with the operator's account at the provider, so the operator's billing
service holds, charges and releases the owner's credit. That service is outside this repository.
Core knows no price and no balance: it sends ids and the most that a call can read and write, and takes
back an amount that was held or charged.

## 1. Settings

| Setting | Meaning |
|---|---|
| `MANAGED_BILLING_TRANSPORT_ENABLED` | `true`: Core may speak to the billing service. Without it no managed call is sent |
| `MANAGED_BILLING_ROUTING_ENABLED` | `true`: owners' requests may be routed to managed models (FR-023) |
| `MANAGED_BILLING_BRIDGE_URL` | base URL of the billing service: `https`, or `http` with the next switch; no user, password, path, query or fragment |
| `MANAGED_BILLING_ALLOW_DEV_HTTP` | `true`: plain HTTP, for local development |
| `MANAGED_BILLING_BRIDGE_SECRET_FILE` | absolute path of a file that holds the shared secret: 64 lowercase hex characters |
| `BEDROCK_ENABLED`, `BEDROCK_BASE_URL`, `BEDROCK_API_KEY_FILE` | the operator's provider: a `bedrock-runtime` endpoint of AWS (`https://bedrock-runtime.<region>.amazonaws.com/openai/v1`) and a file of at most 16 KiB with its key. Qwen3 Coder Next and Qwen3 VL are called in a region of their own with the same key |

A setting that is missing or malformed refuses the call with a fixed text; Core has no fallback
secret, creates no credential and reads no cloud metadata.

## 2. Requests

`POST <base URL>/internal/managed-inference/v1/<action>` with a JSON body and
`Authorization: Bearer <secret>`. Core waits 15 seconds at each step (5 to connect), follows no
redirect, takes no proxy from the environment and does not retry: an unclear answer may hide a hold
that was taken.

| Action | Body | Answer that Core accepts (HTTP 200, exactly these keys) |
|---|---|---|
| `admit` | `core_user_id`, `attempt_id` (32 hex), `provider` (`bedrock`), `requested_model` (`bedrock/<upstream>`), `upstream_model`, `provider_key_id` (null), `max_completion_tokens` (1 to the model's cap), `input_token_bound` (the most that the request can count as input, 1 to the model's window; FR-036), `allow_budget_clamp` (`true`: a shorter reply may be allowed) | `attempt_id`, `model` (the requested model), `price_version` (`ergo-v1-` or `ergo-v2-`, `kimi-v1-` or `aggregate-v1-`, by family, and 64 hex), `reserved_nanos` and, when it allows only so much, `authorized_max_completion_tokens` (1 to what was asked) |
| `settle` | `core_user_id`, `attempt_id` | `attempt_id`, `charged_nanos` (not above what was reserved) |
| `reject` | `core_user_id`, `attempt_id` | `attempt_id`, `state` (`released`) |

Amounts are decimal strings within a signed 64-bit integer. `admit` answered 402 means that the owner
has not the credit (FR-027); 409 that this admission is refused. Any other answer, and an answer of
another shape, fails the step.

## 3. Order of a call (INV-INF-09)

1. The request is checked (model, parameters, images, window bound, owner's mark).
2. The attempt is claimed in Core's ledger. Without the claim nothing is sent.
3. `admit`. Without a receipt nothing is sent to the provider. When the receipt allows a shorter reply than
   was asked, the provider is asked for no more than that. When the answer to `admit` does not come, Core asks neither again nor for a release; the billing service reconciles a hold that it may
   have taken from the attempt's record.
4. The provider is asked. The call runs to its end whoever stops reading it (INV-INF-14).
5. The attempt's end is committed in the ledger, with the usage that the provider reported.
6. `settle`, only when the provider ended its stream and reported every count the model must report
   (data model). If the settlement is not acknowledged, the reply goes to its reader and the hold stays
   for the billing service to settle from the record.

## 4. When the hold is released at once

`reject` is asked, after step 5, only when the provider cannot have served a reply:

- HTTP 400 that says, in the provider's own error form, that a value is invalid or that the input and
  the output asked for exceed the context window;
- HTTP 429;
- HTTP 401, 403, 404 or 413: the provider would not serve the call (a key or a right that it does not
  take, a model or an address that it does not know, a body too large for it);
- HTTP 500 or above before a reply began (the operator bears the call if the provider charges for it);
- no connection, so that nothing was sent.

Every other failure keeps the hold for reconciliation: another status, a broken stream, an error frame,
a missing or incomplete usage report, a report of cached or written tokens for a model that has no
price for them. A release that the billing service does not acknowledge is logged by attempt id.

## 5. Local development

`pdavid provision-billing` creates the secret files (one for this bridge, one for vector storage, never
replaced), writes the shipped policy of the models' ceilings when there is none (INV-INF-17), points the
billing service's local development settings at them without replacing a value that is there, and writes
a Compose overlay that mounts the secrets read-only and turns the billing transports on over HTTPS to
the service's local address (`https://platform.local`). The service's local setup writes the authority
that certifies that address into `credentials/portal-tls/`, which the overlay mounts and names in
`INTERNAL_TLS_CA_FILE`. With `--bedrock-key-file` the overlay mounts that file read-only into the API
as `BEDROCK_API_KEY_FILE`; with `--platform-tools` the command creates the tool bridge's secret and a
placeholder policy where there is none.
It does not set `MANAGED_BILLING_ROUTING_ENABLED`. `pdavid` does not bring a stack up on an overlay whose
secrets are missing, malformed or the same.
