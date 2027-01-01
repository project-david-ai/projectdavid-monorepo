# Feature Specification: Inference accounting and credentials

**Feature Branch**: `007-inference-accounting`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Inference accounting and credentials bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code. Extended on 2026-12-26 from `dev` at
`e0e16e4`: User Story 7, FR-022 to FR-035, the edge cases, entities and criteria marked so, and two
contracts.

This context owns the usage attempt ledger (one row per inference attempt, with its lineage,
transport status, authority and token counts), the tenants' provider keys and the encrypted
credentials behind them. It takes the owner and the erasure fence from Identity and access
([002](../002-identity-access/spec.md)) and run lineage from Run execution
([005](../005-run-execution/spec.md)) and the Execution ledger
([006](../006-execution-ledger/spec.md)); run usage flows back to runs as a read model. Since
2026-12-17 it also holds the rules of the OpenAI-compatible route of
[016](../016-coding-agent/spec.md) (phase 1), which spends through the same attempt ledger and
the same managed transport as a Run. Since 2026-12-18 a managed call that its reader leaves
runs to its end and settles, on the Run path as on the route, and the end of an attempt admitted
before its account's quarantine is recorded while the erasure is pending, which waits for it
(PI-18, owned by Identity and access). Since 2026-12-19 the route also speaks OpenAI's Responses
API, as the same completion in a second dialect (INV-INF-15), and since 2026-12-20 Anthropic's
Messages API, as a third dialect under a prefix and a switch of its own (INV-INF-16), and since
2026-12-21 the bridge policy that the platform ships is held to Core's completion caps
(INV-INF-17). Since 2026-12-23 it also holds what the platform does with the prompt caches of the
managed models' hosts: why they matter, which models have one and what a request must look like to be
served from it are in [contracts/prompt-caching.md](contracts/prompt-caching.md), and INV-INF-18 keeps
the owners apart who share such a cache and counts what it served and stored. Since 2026-12-26 a
managed call is held to buy nothing that its hold does not cover (INV-INF-26), since 2026-12-30 the
operator can replace the keys that protect stored secrets without losing one (INV-INF-31), and since 2027-01-01
the documents that tell how to run inference are held to what Core does (INV-INF-32). Its rules
are the invariants `INV-INF-01` to `INV-INF-32` and the process invariants `PI-03`,
`PI-04` and `PI-09` in [contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_inference_accounting.py`, `tests/invariants/test_credentials.py`,
`tests/invariants/test_openai_compat.py`, `tests/invariants/test_managed_bridge_policy.py`,
`tests/invariants/test_prompt_cache.py`, `tests/invariants/test_provider_clients.py`,
`tests/invariants/test_managed_hold.py` and `tests/invariants/test_inference_docs.py`.

The code was read again on 2026-12-26 (`dev` at `e0e16e4`), with what has been added since the baseline:
the managed model families and their public names, images, reasoning effort, the owner's own provider
keys, output budgets, the billing bridge and its local provisioning (FR-022 to FR-035,
[contracts/managed-billing.md](contracts/managed-billing.md) and
[contracts/models-keys-and-usage.md](contracts/models-keys-and-usage.md)). That reading found the code
short of the rules at some edges, INV-INF-11 and INV-INF-16 among them; each shortfall is a task of
[tasks.md](tasks.md), Phase 4, and is registered in the catalogue
when it is closed (GAP-170, GAP-171, GAP-173, GAP-174, GAP-176, GAP-178 and GAP-179, and GAP-175 on
2026-12-30, after a measurement).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Usage evidence is consistent and owned (Priority: P1)

Billing reads token usage per attempt and per run. Every attempt belongs to one owner, its
counts never contradict each other, its identity never changes after reservation, and a run's
usage is summarised only from the owner's own attempts.

**Why this priority**: usage is what tenants pay for; contradictory or foreign counts are
billing errors that cannot be explained afterwards.

**Independent Test**: `cd tests/invariants && python -m pytest test_inference_accounting.py -k
"self_contradictory or inconsistent or belongs or lineage or summarised or bound_to"`.

**Acceptance Scenarios**:

1. **Given** counts where total is not input plus output, cached exceeds input, reasoning
   exceeds output, or the authority does not fit the counts, **When** they are recorded through
   the service or written straight to the database, **Then** both refuse (INV-INF-01).
2. **Given** a reserved attempt, **When** the exact reservation is replayed, **Then** the
   original is returned; **When** any field differs, **Then** it conflicts with
   `"Attempt reservation conflicts with ledger"` (INV-INF-02).
3. **Given** lineage naming another tenant's run, a thread that does not match the run, an
   actor without verified epoch lineage, or lineage on a stateless attempt, **When** an attempt
   is reserved, **Then** it is refused and nothing is stored (INV-INF-02).
4. **Given** attempts of two tenants naming the same run, and a conflicted attempt, **When** the
   owner's run usage is summarised, **Then** only the owner's unconflicted attempts count and
   the run row is not written (INV-INF-03).
5. **Given** a call of an Agent Mode Run, which executes under an attempt of its own, **When** its
   usage attempt is reserved and claimed, **Then** it is verified under the live root actor that
   the run's accounting is bound to: the harness's actor, which the engine binds when it opens the
   attempt and before any call, or a supervisor that a role activates for its turn; an unbound
   call, another actor, another run's attempt and a retired actor are refused (INV-INF-02; GAP-54,
   high, every managed call of an Agent Mode Run was refused, closed 2026-12-19).

---

### User Story 2 - Each attempt is dispatched once and never invented (Priority: P1)

The run worker claims an attempt before calling the provider and finalises it once. A stuck
attempt is recovered only with explicit proof that its worker is inactive, and recovery never
replaces a real observation or makes up token counts. Accounts under erasure start no attempt,
but an attempt admitted before the quarantine still ends and records its usage, and the erasure
waits for it.

**Why this priority**: double dispatch double-bills; invented usage bills work that never
happened.

**Independent Test**: `cd tests/invariants && python -m pytest test_inference_accounting.py -k
"dispatched or quarantine or recovery"`.

**Acceptance Scenarios**:

1. **Given** a reserved attempt, **When** it is finalised before being claimed, **Then** it
   conflicts; **When** it is claimed, **Then** the first claim moves it to `streaming` and every
   later claim is refused; **When** it is finalised, **Then** an exact replay changes nothing and
   a different observation conflicts (PI-03).
2. **Given** an account under erasure, **When** an attempt is reserved, **Then** it is refused
   (PI-03).
3. **Given** a stuck attempt, **When** recovery is asked with anything but an explicit `True`
   proof of inactivity, **Then** it is refused; with the proof, **Then** the attempt becomes
   `incomplete` with authority `unavailable` and no token counts (PI-04).
4. **Given** an attempt that already has a terminal observation, **When** recovery runs,
   **Then** the observation is kept (PI-04).
5. **Given** an attempt claimed before its account's quarantine, **When** it is finalised, or
   recovered with proof, while the erasure is pending, **Then** the observation is recorded;
   **When** the erasure is completed before that, **Then** it is refused (409) and the attempt
   stays (PI-18, owned by [002](../002-identity-access/spec.md)).
6. **Given** an attempt whose call died with its process, **When** an operator runs
   `python -m src.api.entities_api.daemons.recover_inference_attempts --owner-id ID`, **Then** the
   owner's unfinished attempts are listed and nothing changes; **When** the operator adds
   `--attempt-id ID --confirmed-inactive`, **Then** that attempt is recovered as in scenario 3,
   and an attempt that has ended is left as it is (PI-04).

---

### User Story 3 - Provider secrets stay locked (Priority: P1)

A tenant registers provider API keys. The secret is write-only, encrypted at rest, released only
to the owner's active key of the requested provider, and destroyed on revocation. Without valid
encryption and fingerprint keys, the platform refuses to store secrets.

**Why this priority**: a leaked provider key spends the tenant's money at the provider.

**Independent Test**: `cd tests/invariants && python -m pytest test_credentials.py`.

**Acceptance Scenarios**:

1. **Given** a missing or short fingerprint key, **When** a provider key is registered,
   **Then** registration fails closed; **Given** two users with the same secret, **Then** their
   fingerprints differ (INV-INF-04).
2. **Given** A's provider key, **When** B reads, renames or revokes it, **Then** it is not found;
   **When** A revokes it (twice), **Then** the fingerprint and ciphertext are destroyed and the
   key never returns, even when the same secret is registered again (INV-INF-05).
3. **Given** a credential, **When** it is stored, **Then** only ciphertext is persisted;
   **When** another owner or another kind resolves it, or the encryption key is wrong or
   missing, **Then** resolution fails closed (INV-INF-06).
4. **Given** a provider key request or read model, **When** it is serialised, logged or listed,
   **Then** the secret, fingerprint and credential id never appear (INV-INF-07).
5. **Given** a revoked key, or a key of another provider, **When** its secret is requested or it
   is named in usage lineage, **Then** nothing is released and the reservation conflicts
   (PI-09).
6. **Given** secrets that are stored, **When** the operator replaces the key that encrypts them or the key
   that fingerprints them and keeps the old one as retired, **Then** every stored secret still works, the
   same provider key registered again is still recognised, and what is written from then on uses the new key
   alone; **When** the operator runs the command that moves the rows, **Then** it changes nothing unless
   told to, names the rows that it could not move, prints no key, secret or fingerprint, and says that the
   old key can go only once no row needs it (INV-INF-31).

---

### User Story 4 - The OpenAI-compatible route spends like a Run (Priority: P1)

An agent that speaks OpenAI's API (OpenHands, the official clients) uses a Project David key to
call `POST /v1/chat/completions`, or, since 2026-12-19, `POST /v1/responses` (Codex speaks nothing
else, [016](../016-coding-agent/research.md) O36), or, since 2026-12-20 and where the operator
turned it on, `POST /anthropic/v1/messages` (Claude Code speaks nothing else, 016 O37). A managed model's completion is one accounted attempt of the
key's owner through the managed transport, admitted and settled by the billing service like a
Run's call; nothing runs on the platform, nothing is stored, and every refusal is decided before
anything is spent ([016](../016-coding-agent/spec.md), phase 1; the route is off unless the
operator turns it on).

**Why this priority**: the route spends the owner's credit with no Run around it, so it must not
be a cheaper way past admission, settlement or the owner's limits.

**Independent Test**: `cd tests/invariants && python -m pytest test_openai_compat.py -k "not
bearer and not refused_key and not read_only and not fine_tuned"`.

**Acceptance Scenarios**:

1. **Given** the default source, **When** the owner lists or asks for models, **Then** only the
   public managed models and the ones commissioned for the owner exist; a private, unknown or
   unlisted model and a provider's model get the same `model_not_found`; a provider credential in
   the request is refused by name (INV-INF-08).
2. **Given** a completion, **When** it succeeds, **Then** it is one claimed, admitted and settled
   attempt of the owner, and its body or `[DONE]` is sent only after the provider's final usage is
   on record and the billing service was asked to settle; **When** the owner has no credit,
   **Then** 402 and the provider is never called; **When** the provider confirms the request invalid
   (a value it refuses, or an input longer than the model's window, answered
   `context_length_exceeded`), turns it away, refuses to serve it (401, 403, 404, 413), finds no
   connection or fails with a server error before a reply, **Then** the hold is released; **When** the final usage is missing or the provider fails
   in any other way, **Then** nothing is sent as done and the hold stays for reconciliation; **When**
   the billing service does not acknowledge the settlement of a whole reply, **Then** the reply is
   sent all the same and its hold stays for the billing service to settle from the attempt's record;
   **When** the caller leaves before the end, **Then** the call still runs to its end and settles,
   and keeps the owner's in-flight slot until then (INV-INF-09).
3. **Given** a request whose messages carry tool calls and results, **When** it is served, **Then**
   no Thread, Message, Run or Action exists afterwards, the model's tool call is returned to the
   caller, and no text of the request or the reply is in any table or log line (INV-INF-10).
4. **Given** an unknown parameter or one the route cannot honour, **Then** it is refused with 400
   naming it; **Given** one it accepts and does not apply, **Then** it is named in
   `X-ProjectDavid-Ignored-Params`; a provider's or a local server's error text never reaches the
   caller (INV-INF-11).
5. **Given** a body, a message count, a tool count or a budget over its limit, or an owner whose
   completions in flight are at the limit, **Then** the request is refused and nothing is claimed
   (INV-INF-12).
6. **Given** the operator's `local` source, **Then** active deployments of the deployment's own
   models and the models that `MODEL_LIMITS` names are served by the deployment's own inference,
   never by the managed billing service; a provider's model is never served (INV-INF-13).
7. **Given** a request to `POST /v1/responses`, **Then** it is the same accounted completion as on
   Chat Completions, its `response.completed` (or its body) comes only after the settlement was
   asked for, the
   caller's items reach the model in their order with each call's id, name and namespace kept, a
   field that names stored state is refused by name, nothing is stored whatever `store` says, and
   every field accepted without being applied is named (INV-INF-15).
8. **Given** a request to `POST /anthropic/v1/messages`, where the operator turned the dialect
   on, **Then** it is the same accounted completion as on Chat Completions, its `message_delta`
   and `message_stop` (or its body) come only after the settlement was asked for, the caller's
   messages reach the
   model in their order with each call's id kept, each call comes back whole with the input the
   model wrote, what only Anthropic's own service does and a tool reference are refused by name,
   a deferred tool is never offered, and every field accepted without being applied is named
   (INV-INF-16).

### User Story 5 - A managed call is never cut short by its reader (Priority: P1)

A user stops a Run, or leaves the page that shows it, while a managed model is answering; a
turn ends without reading its stream on; a client leaves the OpenAI-compatible route halfway
through a reply. The call runs to its end anyway, in a task of its own: its attempt is finalised
with what the provider reported, and its hold settles (or is released where no reply was
served), exactly as if it had been read to the end. The Run is cancelled at once as
before; only the model call in progress finishes (decided on 2026-12-18,
[016](../016-coding-agent/research.md), D38).

**Why this priority**: a call cut short leaves its hold on the owner's credit with no final usage
to settle it, so the credit stays locked until a reconciliation; reading the call to its end
settles it at once at the price of the reply, within its budget.

**Independent Test**: `cd tests/invariants && python -m pytest test_openai_compat.py -k "leaves"`.

**Acceptance Scenarios**:

1. **Given** a managed call of a Run whose reader is cancelled (the Run is stopped), whose stream
   is closed (the page is left) or whose turn ends without reading on, **When** the provider
   finishes, **Then** the attempt is `completed` with the provider's final usage and one
   settlement, even though the Run was cancelled first (INV-INF-14).
2. **Given** such a call, **When** its reader has left, **Then** nothing more of the reply reaches
   the reader, even when the stream is read again (INV-INF-14).
3. **Given** a client that leaves the route before the provider's final usage or after it,
   **When** the provider finishes, **Then** the call settles, and the owner's in-flight slot is
   held until it ends (INV-INF-09, INV-INF-14).
4. **Given** a call to a model of the `local` source, which has no hold to settle, whose caller
   waits for a reply that is sent whole, **When** the caller leaves or the request is cancelled,
   **Then** the route ends the call and gives its slot back, and logs the request once as
   `client_closed_request` (499); a managed call in the same case runs to its end as in the
   scenario above (INV-INF-14).

### User Story 6 - A prompt cache that all owners share gives none of them away, and is counted (Priority: P1)

Some hosts of the managed models keep what they computed for a prompt and charge a small part of the
price when a later prompt begins with it. They keep it for the account, and every owner of a deployment
reaches them through the operator's one account. An owner is served from their own requests and from
nobody else's, and sees in the usage what was served and what was stored
([contracts/prompt-caching.md](contracts/prompt-caching.md)).

**Why this priority**: a reply that says `cached_tokens` for a text that its sender never sent before
says that another customer sent it; and tokens that cost a thirtieth of the price, or a quarter more
than it, must be settled as what they are.

**Independent Test**: `cd tests/invariants && python -m pytest test_prompt_cache.py -k "owner or
mark_stands or served_and_stored or every_managed_model"`.

**Acceptance Scenarios**:

1. **Given** two owners who send the same text to a managed model whose host may serve a prompt again,
   **When** it goes there from a run, from the call that writes a summary or through one of the three
   compatible routes, **Then** their requests begin differently and each owner's own begin alike
   (INV-INF-18; GAP-88 closed 2026-12-23).
2. **Given** such a request, **Then** its owner's mark stands at the head of the system message, which is
   made when there is none, and of the first tool's description, all the rest is what the caller or the
   run sent, and the mark holds nobody's id; **Given** a request without an owner, **Then** nothing is
   claimed or sent (INV-INF-18).
3. **Given** a host that reports input read from its cache and input written to it, **When** the call
   ends, **Then** the attempt and the settlement hold both apart from the rest, and each compatible route
   shows both where its dialect has a place for them (INV-INF-18; GAP-90 closed 2026-12-23).
4. **Given** a managed model whose host is known to keep no prompt cache (the Qwen models), **When** its
   usage reports cached input all the same, **Then** the call is not settled as done and its hold stays
   for reconciliation, so the change is noticed at the first call (INV-INF-18).

### User Story 7 - An owner chooses a model, a key and a budget, and sees what it cost (Priority: P2)

Reverse engineered from `dev` at `e0e16e4`. An owner runs a managed model by its public name, or a
provider's model with a key that they registered (or, for Together AI and DeepSeek, a key in the
request), may choose a reasoning effort where the model takes one, may show images to a vision model,
and reads what their calls used.

**Why this priority**: the model, the key, the effort and the budget decide what a call costs and whose
account pays it; the owner can only check that against what the platform recorded.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_managed_model_whitelabel.py
tests/unit/test_hyperbolic_byok_resolution.py tests/unit/test_reasoning_effort_orchestration.py
tests/unit/test_wallet_output_budgets.py tests/unit/test_usage_router.py
tests/unit/test_managed_billing_transport.py`.

**Acceptance Scenarios**:

1. **Given** a public managed model, **When** an owner names it `projectdavid/<name>` or by its
   `bedrock/` name, **Then** the same model runs and user-facing reads show the public name (FR-022).
2. **Given** a managed model, **When** a stateless completion or a request with a provider credential
   names it, or a switch of the managed path is off, **Then** the request is refused and nothing is
   spent (FR-023).
3. **Given** another owner's, a revoked or another provider's key id, **When** a call names it, **Then**
   it is answered 404 `Provider key unavailable`, and the platform's own credentials are never used for
   a provider's model (FR-024).
4. **Given** a model that takes a reasoning effort, **When** the request, the Run or the Assistant name
   one, **Then** the first of these, else `low`, is sent; **Given** a model that takes none, **Then**
   an effort that is asked for is refused (FR-025).
5. **Given** a call that names no maximum (on the Run path, an Assistant on Auto), **Then** admission
   is asked for the model's completion cap; **Given** an owner without the credit for it, **Then** the
   provider is never asked and the Run fails with `insufficient_credit` (FR-026, FR-027).
6. **Given** recorded attempts, **When** the owner reads their usage, **Then** they see their own
   attempts only, unknown counts as unknown, and another owner's attempt id answers like a missing one
   (FR-029).

### Edge Cases

- Exact replays of an attempt reservation return the original row; any difference conflicts.
- A check constraint in the database repeats the service's usage arithmetic, so a direct write
  cannot bypass it (M-INF-03 removes the database rule and is killed).
- Recovery accepts only the literal `True` as proof: `"yes"`, `1`, `None` and `False` are
  refused (M-PI04-01 accepts a truthy value and is killed).
- Concurrency: resolution locks the provider key row against revocation, a claim and an attempt's
  end lock their row, and each takes the owner's row first. SQLite ignores row locks, so these meet on
  a MySQL server, at each step of both. The first run found that a revocation failed there when a call
  that uses the key was just beginning, and the key stayed in use (GAP-78).
- An owner writes another owner's mark into a prompt: it stands behind their own, so the request begins
  like none of the other's and is served nothing of them.
- An owner's own requests may serve one another, on purpose, whichever of their keys or threads they come
  from. What a caller says about caching (`prompt_cache_key`, `cache_control`) changes nothing (GAP-52).
- The process stops while a managed call whose reader left is still running: the call is
  cancelled with the process, its attempt ends `cancelled` and its hold stays for
  reconciliation, as for any call the process dies in. A process that is killed instead leaves
  the attempt `streaming`, and an erasure of the account waits until an operator has closed it
  with proof (PI-18, PI-04).
- The provider refuses the operator's own credential (HTTP 401 or 403), for example once a Bedrock key
  has expired: every managed call is refused and releases its hold (INV-INF-09).
- A caller sends a different `api_key` with every request: Core keeps a bounded number of clients and
  closes those that it drops (INV-INF-19).
- A stored credential that no configured key reads, for example one whose key was lost: the command that
  moves the rows to a new key leaves it as it was, names its id and ends with a failure, so that the
  operator does not take the change of keys for finished (INV-INF-31).
- A request to a Kimi model that holds no image but more than 4,000,000 bytes of messages and tools is
  refused: the bound of the vision models applies to all that they are sent (FR-031).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (consistent usage): Usage evidence MUST never be self-contradictory, in the service
  and in the database. Invariant: INV-INF-01.
- **FR-002** (attempt identity): An attempt MUST belong to one owner, its identity MUST be
  immutable (an exact replay returns it, any difference conflicts) and its lineage MUST be
  verified against live rows the owner owns; a call of a run that executes under an attempt of its
  own MUST be verified under the live root actor of that attempt that its accounting is bound to,
  which the engine binds before the run's first call. Invariant: INV-INF-02.
- **FR-003** (run usage): Run usage MUST be summarised only from the owner's attempt ledger,
  conflicted attempts MUST be excluded, and the summary MUST NOT write the run.
  Invariant: INV-INF-03.
- **FR-004** (fingerprints): A provider key fingerprint MUST be an HMAC under a configured
  32-byte key, bound to owner and provider; without a valid key, registration MUST fail closed.
  Invariant: INV-INF-04.
- **FR-005** (key scope): Provider keys MUST be owner-scoped and revocation MUST be permanent,
  destroying the secret. Invariant: INV-INF-05.
- **FR-006** (credentials): Credentials MUST be encrypted at rest and resolved only for their
  owner and kind; a wrong or missing key MUST fail closed. Invariant: INV-INF-06.
- **FR-007** (write-only secret): No read model, log representation or listing MUST carry a
  provider secret. Invariant: INV-INF-07.
- **FR-008** (dispatch once): Each attempt MUST be dispatched at most once and observed at most
  once, and accounting admission MUST be fenced by account quarantine; the terminal observation
  of an attempt admitted before the quarantine is not new work and MUST still be recorded while
  the erasure is pending. Invariants: PI-03, PI-18 (owned by 002).
- **FR-009** (honest recovery): Recovery of a stuck attempt MUST need explicit proof that the
  worker is inactive, MUST NOT replace a terminal observation and MUST NOT invent token counts;
  the operator command that applies it MUST change nothing without that proof, also while the
  account's erasure is pending. Invariant: PI-04.
- **FR-010** (secret release): A provider secret MUST be released only for the owner's active
  key of the requested provider, and usage lineage MUST refuse revoked or mismatched keys.
  Invariant: PI-09.
- **FR-011** (route models): With its default source the OpenAI-compatible route MUST serve only
  the managed models that are public or commissioned for the key's owner, MUST accept no provider
  credential in a request, and MUST answer a model that is unknown, private, outside the sources
  turned on or not served for the owner with the same `model_not_found`. Invariant: INV-INF-08.
- **FR-012** (route billing): Each completion of a managed model through the route MUST be exactly
  one accounted attempt of the key's owner through the managed transport; nothing MUST be
  dispatched without admission, and the body or `[DONE]` MUST be sent only after the provider's
  final usage is on record and the billing service was asked to settle; a reply whose settlement it
  does not acknowledge MUST be sent all the same, and its hold kept for the billing service to
  settle from that record. A request that the provider confirms invalid (a value it refuses, or an
  input longer than the model's window), one that it turned away (HTTP 429), one that it refused to
  serve (401, 403, 404, 413), one that found no connection and one that it failed with a server error
  before a reply began MUST release their hold
  at once (the operator bears such a call if the provider charges for it nevertheless), and any
  other failure MUST keep it for reconciliation; a reply that was cut off or withheld in part MUST be handed
  over as far as it came, with its finish reason, wherever it ended, and written whatever text it
  holds; a caller who leaves MUST NOT cut the call short, and
  the call MUST keep the owner's in-flight slot until it ends. Invariant: INV-INF-09.
- **FR-013** (route statelessness): The route MUST create no Thread, Message, Run or Action, MUST
  execute no tool, and MUST NOT store or log any text of the request or the reply.
  Invariant: INV-INF-10.
- **FR-014** (route parameters and errors): The route MUST refuse unknown parameters and
  parameters it cannot honour for the model (such as `stop`), naming them, and a body that no reply
  could repeat (nested deeper than 200 levels, or with a number that JSON cannot carry); MUST take back
  every message that it has answered with; MUST name the
  parameters it accepts without applying; and MUST answer every error with an OpenAI error object
  with a fixed text. Invariant: INV-INF-11.
- **FR-015** (route limits): The body size, the message and tool counts, the completion budget, what Core
  itself sends a managed vision model at most and the owner's completions in flight MUST be checked before
  the attempt is claimed, and a refusal MUST say what was met. Invariant: INV-INF-12.
- **FR-016** (route sources): The route MUST serve the deployment's own open models only when the
  operator turns `local` on, MUST send such a call only to the deployment's own inference and
  never to the managed billing service, and MUST never serve a provider's model.
  Invariant: INV-INF-13.
- **FR-017** (calls run to their end): A managed call MUST run to its end whoever stops reading
  it (a Run stopped or cancelled, a closed stream, a turn that ends, a client that leaves the
  route): its attempt MUST be finalised with what the provider reported and its hold settled, or
  released where no reply was served, also after its Run was cancelled;
  nothing more MUST reach the reader that left, and only a shutdown of the process MUST cancel it.
  A call to a model of the `local` source has no hold to settle, and is the one that MUST NOT run
  for nobody: the route of a reply that is sent whole MUST ask, at least once in every keepalive,
  whether its caller is still there, and a caller that has left, or a request that is cancelled,
  MUST end the call and give its slot back (tasks T016, 016: T091). Invariant: INV-INF-14.
- **FR-018** (the Responses API): `POST /v1/responses` MUST be the route's own completion in a
  second dialect: the same key, sources, checks before anything is spent, slot, admission and
  settlement, with its terminal event or body only after the settlement was asked for; it MUST send
  the caller's
  items to the model in their order, keep each call's id, name and namespace, refuse stored state
  by name, store nothing whatever `store` says, run no tool and name every field it accepts
  without applying. Invariant: INV-INF-15.
- **FR-019** (the Anthropic Messages API): `POST /anthropic/v1/messages` MUST be the route's own
  completion in a third dialect, mounted only by its own switch and never in place of Core's own
  `POST /v1/messages`: the same key, sources, checks before anything is spent, slot, admission
  and settlement, with its stop reason, usage and end (or its body) only after the settlement was
  asked for; it
  MUST send the caller's messages to the model in their order, keep each call's id, return each
  call whole with the input the model wrote, run no tool and load none on demand, store nothing,
  and name every field it accepts without applying. Invariant: INV-INF-16.
- **FR-020** (the shipped bridge policy; 016: T088, built on 2026-12-21): The managed bridge policy
  that the platform ships, which `pdavid provision-billing` gives the billing service, MUST bound
  each managed model's completion at exactly the cap that Core's catalogue states for it and its
  prompt at no less than the model's context window, MUST name every public model of the
  catalogue and no model that Core does not know. A call within a cap (the budget of a coding Run
  whose Assistant leaves the maximum on Auto is the cap itself) is then never refused by the billing
  service for a ceiling, and a call above it, which Core's client and the route refuse before
  anything is spent, never reaches it. Invariant: INV-INF-17; INV-INF-08 and INV-INF-09 restated.
- **FR-021** (one prompt cache for all owners; 016: T114, built on 2026-12-23): Core's catalogue MUST
  say of each managed model whether its host may serve the start of a prompt again. Every request to
  such a model, whichever way it came, MUST begin with a mark that is its owner's alone and tells the
  provider nobody's id; nothing else of the request may change, and a request without an owner MUST NOT
  be claimed or sent. The input that the host read from its cache and the input that it wrote there MUST
  be recorded, settled and shown to the callers of the compatible routes as such; a report of either for
  a model of which the catalogue does not say so, and of written tokens for a model that has no price for
  them, MUST NOT be settled. Contract: contracts/prompt-caching.md. Invariant: INV-INF-18.

FR-022 to FR-035 were reverse engineered from `dev` at `e0e16e4` (2026-12-26). Since 2026-12-27 the
catalogue holds their rules (tasks T034), and FR-035's since 2026-12-30 (T040); where a requirement says
that it is not met, the task it names closes the difference.

- **FR-022** (names of the managed models): The managed models are those of Core's registry
  (`clients/bedrock_models.py`, [data-model.md](data-model.md)). Each has an internal route
  `bedrock/<upstream>`, and each public one also a public id `projectdavid/<name>`. A caller MAY name
  a public model either way; Core MUST store and bill the internal name, MUST show the public id and the
  provider `projectdavid` on the owner's reads of Runs, Assistants, usage and replies, MUST NOT show
  the upstream name of a managed attempt, and MUST take either name as a usage filter. Proof:
  `apps/core/tests/unit/test_managed_model_whitelabel.py`. Invariant: INV-INF-25.
- **FR-023** (the managed path): A managed model MUST be served only while `BEDROCK_ENABLED`,
  `MANAGED_BILLING_TRANSPORT_ENABLED` and `MANAGED_BILLING_ROUTING_ENABLED` are `true` and the Bedrock
  endpoint, the operator's key file and the billing bridge are configured, and only through the managed
  transport with a durable accounting record. Otherwise the Run route answers a fixed 503 and the
  compatible routes list and serve no managed model. A provider key or an `api_key` for a managed model
  MUST be refused (422), a stateless completion MUST NOT serve one, and Core MUST NOT obtain a
  credential of the provider by itself. Proofs: `apps/core/tests/unit/test_managed_model_routing.py`,
  `test_bedrock_runtime_config.py`; INV-INF-08, INV-INF-09, INV-INF-27.
- **FR-024** (the owner's own keys): On the Run route and in the stateless mode Hyperbolic needs a
  registered `provider_key_id`; Together AI and DeepSeek take a `provider_key_id` or, for older
  callers, an `api_key` in the request, never both; any other provider takes no `provider_key_id` (422)
  and is given the request's `api_key`. A key id that is not the caller's active key of that provider
  MUST be answered with one 404 (`Provider key unavailable`), missing key configuration with 503. A
  provider's model MUST never be called with a credential of the operator, and the platform bills none
  of these calls. Calls to Hyperbolic, Together AI and DeepSeek are recorded as usage attempts only while
  `INFERENCE_USAGE_PERSISTENCE=1` (otherwise one log line). Proofs:
  `apps/core/tests/unit/test_hyperbolic_byok_resolution.py`,
  `test_provider_key_routing_contract.py`; PI-09, INV-INF-21.
- **FR-025** (reasoning effort): Of the managed models only Kimi K3.1 and K3 take a caller's effort,
  one of `none`, `low`, `medium`, `high`, `xhigh` and `max`, by default `low`. The models of DeepSeek's own
  API take `none`, `low`, `high` and `max`, and think as DeepSeek has them where nobody named one. On the Run route the
  first of the request's, the Run's and the Assistant's effort MUST be sent (the Run's no longer once
  the Run has handed over to another Assistant), an effort asked for a model that takes none MUST be
  refused (422; creating or updating a Run or an Assistant refuses it too), and an Assistant's stored
  effort that the Run's model cannot take MUST be left out of the Run. Core's workers send Ergo and
  GPT-OSS `medium` and the Qwen models nothing. A compatible route MUST send a model only an effort that
  it takes (`low`, `medium` or `high` for Ergo and GPT-OSS, the six for Kimi), MUST refuse any other
  before anything is spent (Anthropic's dialect instead names and drops an effort for a model that takes
  none, INV-INF-16), and the model list MUST name the efforts. Proofs:
  `apps/core/tests/unit/test_bedrock_reasoning_effort.py`, `test_reasoning_effort_orchestration.py`,
  `test_reasoning_effort_services.py`; `tests/invariants/test_openai_compat.py` for the compatible
  routes (GAP-171 closed 2026-12-26). Invariants: INV-INF-11, INV-INF-22. Kimi is sent the
  caller's `xhigh` and `max` in Anthropic's dialect too since 2026-12-27 (GAP-176).
- **FR-026** (output budgets): A managed call that names no maximum MUST ask admission for the model's
  completion cap (Ergo 131,072, Kimi 262,144, GPT-OSS 16,000, Qwen3 Coder Next 16,384, Qwen3 Next
  8,192, Qwen3 VL 2,048), on the Run path (since 2026-12-26) as on the compatible routes: the billing
  service holds for the longest reply that the call may get. On the Run path the maximum is the
  Assistant's, bounded by the Run's `max_completion_tokens`: it names none when both are unset, and an
  Assistant created without the field is on Auto (`max_tokens: null`). A maximum above the cap MUST be
  refused before the attempt is claimed. Proofs:
  `apps/core/tests/unit/test_wallet_output_budgets.py`; INV-INF-12, INV-INF-17, INV-INF-23.
- **FR-027** (credit and error codes): When the billing service refuses a call for lack of credit, the
  provider MUST NOT be asked: a compatible route answers 402 (`insufficient_quota`, Anthropic's
  `billing_error`), and a Run's stream carries fixed words with `code: insufficient_credit`, which the
  Run records as its error. Where a failed model call of a Run has a cause of a closed list
  (`insufficient_credit`, `output_limit_exceeded`, `context_window_exceeded`, `provider_config_error`),
  its error event MUST carry that code, never the text of the exception. A reply that is not streamed
  MUST say what the stream would have said. Proofs: `apps/core/tests/unit/test_wallet_output_budgets.py`,
  `test_managed_billing_transport.py`; INV-INF-23. The last sentence is met since
  2026-12-26 (GAP-164): a buffered reply of a failed Run carries the words and the code, with 402 for a
  lack of credit.
- **FR-028** (the billing bridge): Core MUST hold, settle and release a managed call's credit only
  through the operator's billing service, as [contracts/managed-billing.md](contracts/managed-billing.md)
  states: one admission before the provider is asked, then at most one settlement or release, no retry
  after an unclear answer, no redirect and no proxy, the secret read from its file and never logged.
  Core holds no price. Proofs: `apps/core/tests/unit/test_managed_billing_transport.py`; INV-INF-09,
  INV-INF-28.
- **FR-029** (reading usage): `GET /v1/usage`, `GET /v1/usage/attempts`,
  `GET /v1/usage/attempts/{id}` and a Run's `usage` MUST show the caller's own attempts only (a foreign
  id is answered like a missing one), MUST keep unknown counts null, MUST count an attempt with
  conflicting response ids as unavailable, and MUST page at most 100 attempts and group at most 1,000
  keys. Every count that an attempt carries MUST be in the summaries too, and a deployment that records
  managed calls MUST let their owners read them: the reads answer where `INFERENCE_USAGE_PERSISTENCE=1`
  or the managed transport is on. Contract:
  [contracts/models-keys-and-usage.md](contracts/models-keys-and-usage.md). Proofs:
  `apps/core/tests/unit/test_usage_router.py`, `test_tenant_usage_queries.py`,
  `test_run_usage_summary.py`; INV-INF-03, INV-INF-20, and for the written cache tokens of the
  summaries INV-INF-18 (since 2026-12-27; a client sees them once Core runs a `projectdavid-common`
  release that names the field).
- **FR-030** (provider key API): An owner MUST be able to register (`POST /v1/provider-keys`: 201, or
  200 for a secret already registered), list, read, rename and revoke (204; 409 when the credential
  cannot be revoked) their provider keys. A foreign id is answered 404, the secret (at most 16,384
  bytes) is never returned, and without the encryption and fingerprint keys registration answers 503.
  Proofs: `apps/core/tests/unit/test_provider_keys_router.py`; INV-INF-04 to INV-INF-07.
- **FR-031** (images): A managed vision model (Kimi K3.1, Kimi K3, Qwen3 VL 235B) MUST be sent images
  only as PNG or JPEG data URIs in user messages: at most 4, each at most 5 MiB, 10 MiB in all, 16
  million pixels, 8,192 pixels a side and one frame; Core MUST NOT fetch an image from a URL. It is sent
  at most 4,000,000 bytes of messages and tools, each image counting as 16,384, text-only requests
  included, whole or not at all. On the Run path an image is read from the thread owner's own files,
  and a missing, foreign or invalid one fails the Run. Checking images MUST NOT hold up other requests
  (checked off the event loop since 2026-12-27, GAP-179). Proofs: `apps/core/tests/unit/test_managed_vision_candidate.py`,
  `test_managed_vision_hardening.py`, `test_managed_vision_storage.py`; INV-INF-12, INV-INF-24.
- **FR-032** (local billing bridge): `pdavid provision-billing` MAY set up the billing bridge of a local
  deployment: independent 256-bit secrets in files that only their owner can read, never rotated or
  replaced by a later run; the shipped policy (FR-020), or the one that is already there; and a Compose
  overlay that mounts the secrets read-only into the API (the storage secret into the ingestion worker
  too) and turns the billing transports on, over HTTPS to the billing service's local address. The
  overlay MUST give Core the certificate authority of that address (`INTERNAL_TLS_CA_FILE`, from the
  folder into which the service's local setup writes it). It MAY mount a provider key that the operator
  names, read-only into the API alone, and with `--platform-tools` MAY create the tool bridge's secret
  and a placeholder policy, never replacing them. It MUST NOT turn managed routing on. Proof:
  `packages/platform/tests/test_billing_provisioning.py`. Invariants: INV-INF-29, INV-INF-30.
- **FR-033** (bounded clients): Core MUST keep a bounded number of provider clients whatever keys
  callers send, MUST take an `api_key` of at most 16,384 bytes, and MUST NOT go on holding the key of a
  revoked provider key or an erased account in a client. Met since 2026-12-26 (GAP-170): a client is
  dropped after five minutes without use, so no revoked or erased key is held for longer. Invariant:
  INV-INF-19.
- **FR-034** (no secret in a reply): No reply MUST repeat a provider secret that its request carried,
  also not one that refuses the request as invalid (constitution V, INV-INF-07). Met since 2026-12-26
  (GAP-174): every 422 of Core names the place and the reason and holds none of the request's values.
- **FR-035** (the cache serves a Run): What Core asks of a host's prompt cache MUST let a call of a Run
  be served from what the call before it sent, its history included (principle X, INV-RUN-08,
  [contracts/prompt-caching.md](contracts/prompt-caching.md)). A request therefore names no cache point: with
  one behind the instructions, as a Run's request to a Kimi model had it until 2026-12-30, the host keeps
  those alone and charges the history as new input at every call (measured, 016 research O52; T040). A
  deployment MAY ask for that mode on Kimi (`BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE=true`).
- **FR-036** (nothing is bought that is not held for; asked by the maintainer on 2026-12-26): The
  billing service holds an owner's credit before a managed call is sent, so what is held MUST cover
  what is sent. The input that Core states with the admission MUST be no smaller than the request can
  count: a token is at least a byte, so the bytes of its messages and tools, a fixed allowance for
  each image and for what the provider adds around them, up to the model's context window. An
  estimate by a tokenizer other than the model's own MUST NOT lower it: such a tokenizer counts some
  text far shorter than the model does (one that groups digits, for a model that counts each digit).
  The completion budget that is sent MUST be the one the billing service authorized, never more than
  was asked, and nothing MUST be sent that raises the price or the number of replies. Invariant:
  INV-INF-26.
- **FR-037** (the operator's keys can be replaced, 2026-12-30, from `dev` at 4607329a): An operator MUST be
  able to replace the encryption key and the fingerprint key without losing what is stored and without a
  migration. `PROJECT_DAVID_CREDENTIAL_KEYS_PREVIOUS` and `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEYS_PREVIOUS`
  (separated by commas) MUST be read as retired keys, which read and recognise and never write. The command
  `python -m src.api.entities_api.cli.rotate_credential_keys` MUST change nothing by default
  (`--dry-run`), move the rows with `--apply`, and with `--verify-only` answer 0 only when no row needs a
  retired key. A setting that holds no valid key MUST stop every use before a row is touched. No output and
  no log MAY hold a key, a secret or a fingerprint. The order of the steps, with the way back, is in
  `apps/core/SECURITY.md`. Invariant: INV-INF-31.
- **FR-038** (the documents say what Core does, 2027-01-01): One page, [inference.md](../../apps/core/docs/inference.md),
  MUST tell a caller and an operator how inference runs: which model is whose, which key a call takes, what each
  model can do, what the stream says, how a managed call is held for and charged, how a call fails and what to do
  then, and the settings. Each contract MUST have one place, which the page names and does not repeat. Every example
  of the page, of the guide to DeepSeek and of the READMEs of the SDK, the platform package and Core MUST run as it
  stands. The page's tables MUST be the code's, and no shipped document MAY name a model, a tool or an event that
  does not exist. Invariant: INV-INF-32.

### Key Entities *(include if feature involves data)*

- **InferenceUsageAttempt** (aggregate root): attempt id, owner, provider and models, run
  lineage, transport status, authority, token counts, finality.
- **ProviderKey** (aggregate root): owner, provider, name, keyed fingerprint, credential,
  revocation time.
- **Credential** (aggregate root): owner, kind, encryption version, encrypted payload.
- **Managed model** (value object in code, from `dev` at `e0e16e4`): internal and public name, family,
  completion cap, context window, region, images, efforts, prompt reuse, required usage counts.
- **Admission receipt** (value object, held by the call): attempt id, model, price version, reserved
  amount.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 35 invariants of this context (32 aggregate, 3 process) are proved by at least one test
  (150 test functions, some of them on a MySQL server); checked by `test_registry.py`.
- **SC-002**: All 268 required accounting mutants are killed; checked by
  `python mutation/run_kill_list.py --context accounting`, and with `--mysql`
  for M-INF-13 and M-INF02-04.
- **SC-003**: The context keeps zero open gaps; any new gap fails the registry until it is
  catalogued with a test. GAP-52 (2026-12-19, the route), GAP-54 (2026-12-19, an Agent Mode
  Run's calls refused by the usage ledger), GAP-70 (2026-12-21, a body with an unexpected JSON
  value), this context's part of GAP-78 (2026-12-22, a revocation that met a call), GAP-88 and GAP-90
  (2026-12-23, a prompt cache that did not tell owners apart, and written tokens that no caller saw),
  and GAP-109, GAP-112 and GAP-114 to GAP-116 (the same day, what the calls to a model and the compatible
  routes promise and did not hold at their edges) were found and closed the same day. The reading of
  2026-12-26 found further shortfalls, which tasks.md, Phase 4, records and proposes as GAP-170 to
  GAP-179; they enter this count when they are catalogued. GAP-170, GAP-171,
  GAP-173 and GAP-174 were catalogued and closed the same day, GAP-176, GAP-178 and GAP-179 the day after,
  GAP-241 on 2026-12-28 and GAP-245 on 2026-12-29. GAP-172 is GAP-164 of [005](../005-run-execution/spec.md),
  GAP-177 was built as a field that was missing (T036), and GAP-175 was catalogued and closed on 2026-12-30, when a
  measurement had decided it (T040); its rule, INV-RUN-08, is 005's.
- **SC-004**: Every requirement added on 2026-12-26 (FR-022 to FR-035) is met and proved by a test;
  those about tenant isolation, money and secrets are catalogued invariants with a required mutant
  (tasks.md, Phase 4).

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, changes land here (the legacy `projectdavid-core` repository is archived). What FR-022 to
  FR-035 and the passages marked "from `dev` at `e0e16e4`" say was read from that commit.
- The billing service that the bridge speaks to is the operator's and outside this repository; this
  spec states only what Core sends it and what Core takes from it.
- Inference providers are infrastructure; the suite never calls one, and keys are generated at
  test time, never committed. What a host's prompt cache does is taken from its documentation and, for
  Ergo 1.0, from 38 calls that were made for it and from five real coding Runs (016 research O43 and O44);
  the suite proves what Core sends and counts, never that a host serves it again.
- Core holds no price. What a token read from a cache or written to it costs is the billing service's to
  say, and Core tells it which tokens were which.
- The encryption key (`PROJECT_DAVID_CREDENTIAL_KEY`, a Fernet key) and the fingerprint key
  (`PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY`) are deployment configuration. When to replace them is the
  operator's decision; that nothing is lost by it is FR-037. Replacing them does not undo what somebody could
  have read with the old ones: the providers' keys themselves have to be renewed then.
- A model call of an Agent Mode Run is accounted by its own attempt records, as before. It is not
  an Action, and the agent harness ([014](../014-agent-harness/spec.md)) records the turn, not the
  call: its events and the attempts only share the Run id.
- Where a model call is sent is the platform's choice and never a field of the Run or of the
  request: the vLLM and Ollama workers take the endpoint from the registry of routes or from the
  operator's configuration, and a model that needs a registered route and has none is refused
  before any request is made ([015](../015-execution-authority/spec.md), INV-AUT-05, GAP-33).
  Admission, settlement and the attempt records are untouched.
- The OpenAI-compatible route ([016](../016-coding-agent/spec.md), phase 1) is off unless the
  operator sets `OPENAI_COMPAT_ENABLED=true`, and its managed models also need the three switches
  of the managed path. A managed completion is a stateless attempt (no Run lineage) of the key's
  owner in this ledger. A call to the deployment's own models (the `local` source) is accounted
  as the Run path accounts such a call: the accounting scope covers Hyperbolic, Together AI and
  Bedrock only, so it records no attempt, on the route as on the Run path; whether those calls
  are metered is left to the maintainer (016 research, M17).
