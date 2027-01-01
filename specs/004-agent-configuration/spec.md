# Feature Specification: Agent configuration

**Feature Branch**: `004-agent-configuration`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Agent configuration bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Agent configuration owns assistants: their model, instructions and tools, the users they are
shared with, the protected playground assistant each user can bootstrap, and the tools that MCP
registrations manage on an assistant. It takes the owner from Identity and access
([002](../002-identity-access/spec.md)) and the MCP-managed tools from Tool integration
([009](../009-tool-integration/spec.md)), and Run execution
([005](../005-run-execution/spec.md)) runs its assistants. Its rules are the invariants
`INV-AGT-01` to `INV-AGT-05` in [contracts/invariants.md](contracts/invariants.md), proved by
tests in `tests/invariants/test_assistants.py`. INV-AGT-05 and its gap, GAP-26, were found on
2026-12-14 and closed together; every catalogued test passes.

**Updated 2026-12-26**: the passages marked "from dev at e0e16e4" were reverse engineered from
`dev` at e0e16e4 (public model ids, reasoning effort, summaries, soft and permanent deletion, how
a Run takes the instructions). The same pass found behaviour that breaks a rule, with a task for
each in [tasks.md](tasks.md), Phase 3: GAP-151 (INV-AGT-01) and GAP-152 (INV-AGT-06) are closed;
and accepted fields that were dropped (GAP-156, INV-AGT-07) are closed too.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only the owner manages an assistant (Priority: P1)

A tenant creates an assistant and shares it with other users. Sharing grants use, not
management: only the owner reads, changes, shares or deletes the assistant, and once the owner
deletes it, it is gone from every user API.

**Why this priority**: assistants carry the instructions and tools of every run that uses
them; a stranger who could change them would steer the owner's runs.

**Independent Test**: `cd tests/invariants && python -m pytest test_assistants.py -k
"only_the_owner or soft_deleted"`.

**Acceptance Scenarios**:

1. **Given** A's assistant shared with B, **When** B or stranger S reads, updates, shares or
   deletes it, **Then** each call is refused and nothing changes; **When** A does, **Then** it
   succeeds (INV-AGT-01).
2. **Given** a soft-deleted assistant, **When** even its owner reads, updates, deletes or shares
   it, **Then** each call answers 404 (INV-AGT-01).
3. (from dev at e0e16e4) **Given** A's assistant, **When** A deletes it with `permanent=true`,
   **Then** its row and shares are removed, also after a soft deletion;
   without it the row is kept with `deleted_at` set.
4. (from dev at e0e16e4) **Given** A's assistants, **When** A calls `GET /v1/assistants`,
   **Then** it returns every active assistant that A owns, in full and unpaged, without the
   Playground one; **When** A calls `GET /v1/assistants/summaries`, **Then** it returns a page
   (`limit` 1 to 100, 50 by default, newest first, with a cursor and filters for the id, a name
   prefix read literally, the model and the mode) without the ephemeral research and
   coding-explorer assistants, and with A's Playground assistant only for A's protected key. Each
   summary says whether the assistant has the coding tool (`coding`), and holds neither its
   instructions nor its tools (INV-AGT-01).
5. **Given** an assistant without an owner, **Then** nobody may read, change, share or delete it
   through the management API and it is in nobody's list; the users it is shared with may still
   use it in runs (INV-AGT-01). An erasure deletes the assistants of the erased account, shared or
   not (INV-IAM-16 of [002](../002-identity-access/spec.md)).

---

### User Story 2 - The playground assistants belong to their owner's protected key (Priority: P2)

Each user can bootstrap two protected playground assistants, one for the Playground's chat and
one for its coding tasks, whose ids are derived from the user's id. Only the owner's protected key
reaches them, ordinary user APIs cannot manage them, and nobody can claim an id in the playground
namespace.

**Why this priority**: the playground is a platform surface; a hijacked playground id would let
one tenant intercept another tenant's playground runs.

**Independent Test**: `cd tests/invariants && python -m pytest test_assistants.py -k
"protected_assistant or playground"`.

**Acceptance Scenarios**:

1. **Given** A's playground assistant, **When** A's ordinary key reads, updates or deletes it,
   or another user's protected key reads it, **Then** each call answers 404 and the assistant
   survives; **When** A's protected key reads or configures it, **Then** it succeeds
   (INV-AGT-02).
2. **Given** a protected assistant whose id is not its owner's derived id, **When** the owner's
   protected key reads it, **Then** it answers 404 (INV-AGT-02).
3. **Given** a client-chosen assistant id that already exists (even another tenant's) or starts
   with the playground prefix, **When** an assistant is created with it, **Then** creation is
   refused with 400 and the existing assistant keeps its owner (INV-AGT-03).
4. **Given** a user whose playground assistant does not exist yet, **When** it is bootstrapped,
   **Then** it is stored on Auto max tokens (SQL NULL), not on the column's default of 2048, and
   its owner can set a cap through the protected key and go back to Auto (INV-AGT-05).
5. **Given** a user, **When** the assistant for coding tasks is bootstrapped beside the chat's,
   **Then** it is another assistant with an id of its own, without instructions and tools until
   the protected key gives it them, and the chat's keeps the id and the settings that it has
   (INV-AGT-02).
6. **Given** both, **When** the assistants are listed with the protected key, **Then** the one for
   coding tasks is in the list only if the request asks for it (`include_playground_coding`), and
   an ordinary key lists neither (INV-AGT-02).

---

### User Story 3 - MCP-managed tools change only through MCP (Priority: P2)

Tools that an MCP registration attached to an assistant stay in step with that registration. A
generic assistant update may round-trip them unchanged but can neither alter nor remove them.

**Why this priority**: a silently altered MCP tool spec would send model calls to a capability
the registration never granted.

**Independent Test**: `cd tests/invariants && python -m pytest test_assistants.py -k mcp`.

**Acceptance Scenarios**:

1. **Given** an assistant with MCP-managed tools, **When** a generic update omits or rewrites
   one of them, **Then** the managed tools are preserved exactly (INV-AGT-04).

---

### User Story 4 - What an owner sets is kept as said, or refused (Priority: P2)

(from dev at e0e16e4) The settings of an assistant are its owner's: the model, by the id the
platform publishes; the reasoning effort, where the model has one; the generation settings; and
the instructions its Runs take.

**Why this priority**: a setting that is silently changed, dropped or half stored changes what
every Run of the assistant does.

**Independent Test**: `cd apps/core && python -m pytest tests/unit/test_reasoning_effort_services.py
tests/unit/test_reasoning_effort_orchestration.py tests/unit/test_managed_model_whitelabel.py
tests/unit/test_assistant_cache_reasoning_effort.py
tests/unit/test_run_instructions_on_the_older_routes.py` (they cover scenarios 1 to 3; nothing
covers 4 and 5, and no invariant test covers this story).

**Acceptance Scenarios**:

1. **Given** a managed model named by its public id (`projectdavid/...`) or its old
   `bedrock/...` id, **When** an assistant is created, updated or bootstrapped with it, **Then**
   the internal route id is stored, every API answer gives the public id, and the summaries
   filter finds it under either; every other model id is stored and returned as sent.
2. **Given** a model with configurable reasoning effort (Kimi K3 and K3.1: `none`, `low`,
   `medium`, `high`, `xhigh`, `max`), **When** an owner sets `reasoning_effort`, **Then** it is
   stored; for any other model it is refused with 422, as is a change of the model that would
   leave a stored effort without support, unless the same update clears it with null.
3. **Given** a Run of the assistant, **Then** its effort is the request's, else the Run's (fixed
   at creation from the Run or the assistant), else the assistant's, else the model's default
   (`low`); its instructions are the Run's when they are not blank, else the assistant's, and the
   supervisor that a Deep Research Run puts in its place uses its own.
4. **Given** an explicit null for a setting in an update, **Then** what may be empty is emptied
   (`description`, `instructions`, `meta_data`, `tool_resources`, `max_tokens`,
   `reasoning_effort`) and anything else is refused with 422 and nothing is stored. Today nulls
   for `name`, `model`, `top_p`, `temperature`, `response_format`, `max_turns`, the flags,
   `tools`, `users` and `vector_stores` answer 422 (INV-AGT-06); an empty list empties `tools`,
   `users` or `vector_stores`; `description`, `instructions`, `meta_data`, `tool_resources`,
   `max_tokens` (Auto) and `reasoning_effort` (the model's default) may be null. A row that holds
   a null from before is read with the default.
5. **Given** a create or update that names `webhook_url` or `webhook_secret`, a `users` list
   with an id that no user has or a `vector_stores` list with an id that is not the caller's,
   **Then** it answers 422 and nothing changes (INV-AGT-07). No list of vector stores is kept,
   so every non-empty one is refused, the caller's own stores included; name them in
   `tool_resources.file_search.vector_store_ids`.

### Edge Cases

- Sharing grants use in runs, never management; even a read through the management API answers
  403 for a shared user, who can already see the assistant, and 404 for a stranger (INV-IAM-08;
  GAP-10 in [002](../002-identity-access/spec.md), closed on 2026-12-12).
- An assistant's `tool_resources` can name another tenant's vector store id; retrieval is still
  authorised against the run owner in Knowledge ([008](../008-knowledge/spec.md)), so nothing
  leaks, but the reference is accepted silently (an observation, not a gap).
- Deletion is soft (`deleted_at`); a soft-deleted assistant must not come back through sharing
  or listing.
- The playground bootstrap is idempotent: an existing playground assistant is returned, not
  duplicated, and its stored settings are left alone.
- A cap on a model turn counts the hidden reasoning of a thinking model as well. A cap that the
  owner chose is theirs to keep, but one that nobody chose can end a turn before its first word,
  which Run execution then treats as an empty turn (PI-13 in [005](../005-run-execution/spec.md)).
- (from dev at e0e16e4) The configuration that workers read is cached in Redis as
  `assistant:<id>:config` for `REDIS_ASSISTANT_TTL_SECONDS` (300) and dropped after an update
  commits and before a deletion.
- Two creations with one client-chosen id at the same moment answer the second like any taken id
  (400), and two shares with one user leave one share (INV-AGT-03, proved on MySQL).
- (from dev at e0e16e4) A client-chosen id that another tenant's assistant has is answered "already
  exists", which tells that the id is taken; ids that Core assigns are random.
- Every write of an assistant takes the erasure fence, also for a user it is shared with
  (INV-IAM-04 of [002](../002-identity-access/spec.md)).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (management): Only the owner MUST read, change, share or delete an assistant, and a
  soft-deleted assistant MUST be gone for every user API. Invariant: INV-AGT-01.
- **FR-002** (playground): A protected assistant MUST carry its owner's derived id, MUST be
  reachable only through its owner's protected key and MUST NOT be manageable through ordinary
  user APIs. An owner MUST have at most one for the Playground's chat and one for its coding
  tasks, and the second MUST be listed only for a client that asks for it. Invariant: INV-AGT-02.
- **FR-003** (ids): Assistant ids MUST be unique and the playground id namespace
  (`asst_playground_`) MUST be reserved, also for requests that arrive together. Invariant:
  INV-AGT-03.
- **FR-004** (managed tools): MCP-managed tools MUST change only through their MCP registration;
  a generic update MUST neither alter nor drop them. Invariant: INV-AGT-04.
- **FR-005** (auto max tokens): Auto max tokens MUST be stored as SQL NULL and never replaced by
  the column's default of 2048: the playground assistant MUST start on Auto, an assistant created
  on Auto explicitly MUST stay on it, and a cap that the owner sets MUST be kept or cleared as
  the owner says. Invariant: INV-AGT-05.
- **FR-006** (public model ids, from dev at e0e16e4): A managed model MUST be stored by its
  internal route and given to tenants only by its public id, whichever of the two forms they send.
- **FR-007** (reasoning effort, from dev at e0e16e4): A reasoning effort MUST be one that the
  effective model supports, or be refused with 422; a null MUST clear it.
- **FR-008** (readable after a change, from dev at e0e16e4): An accepted change MUST leave the
  assistant readable by the API and by the engine; a value that the assistant cannot hold MUST be
  refused with 422 and change nothing. Invariant: INV-AGT-06.
- **FR-009** (kept or refused, from dev at e0e16e4): Every field that an assistant route accepts
  MUST be stored or refused (INV-AGT-07, GAP-156 closed).
- **FR-010** (nobody inherits an assistant, from dev at e0e16e4): An assistant whose owner was
  erased MUST NOT be read, changed, shared or deleted through the management API by anyone.
  Invariant: INV-AGT-01.
- **FR-011** (summaries): The list of summaries MUST say of each assistant whether it has the
  coding tool, and MUST NOT read an assistant's instructions or tools for it. Invariant:
  INV-AGT-01.

### Key Entities *(include if feature involves data)*

- **Assistant** (aggregate root): owner, shares, model and generation settings, instructions,
  tools, MCP-managed tools, protected flag, soft deletion.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 7 invariants of this context (all aggregate) are proved by at least one test
  (26 test functions); checked by `test_registry.py`.
- **SC-002**: All 35 required agent mutants are killed; checked by
  `python mutation/run_kill_list.py --context agent`, and with `--mysql`
  for M-AGT01-05, M-AGT01-06, M-AGT03-01 and M-AGT03-02.
- **SC-003**: The context keeps zero open gaps; any new gap fails the registry until it is
  catalogued with a test.
- **SC-004**: After any accepted create or update, the assistant and its owner's list are
  readable.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, changes land here (the legacy `projectdavid-core` repository is archived).
- A playground assistant created before GAP-26 was closed (2026-12-14) keeps the cap of 2048 that
  was stored for it until its owner clears it (Setup, Parameters). The fix changes new rows only:
  no data migration moves the stored ones to Auto, because a stored 2048 may be the owner's own
  choice (decided 2026-12-27).
- For an assistant on Auto, the DeepSeek and Qwen workers send no `max_tokens` and the provider's
  own limit applies; the Bedrock managed Qwen worker keeps its own default (the smaller of 2048
  and the model's completion cap), so Auto means no cap of the assistant's, not no cap anywhere.
- Whether a shared user may use an assistant in a run is decided by Run execution at admission
  ([005](../005-run-execution/spec.md)); this context guarantees that sharing never grants
  management.
- A foreign id answers like a missing one (INV-IAM-08 in
  [002](../002-identity-access/spec.md), enforced since GAP-10 closed on 2026-12-12): a stranger
  gets 404 for every read, change, share and use of an assistant, and a user the assistant is
  shared with, who can see it, gets 403 when they try to change it. Neither is a gap of this
  context.
- `Assistant.agent_mode` is the explicit activation of the agent harness
  ([014](../014-agent-harness/spec.md)): a Run copies it when it is created and keeps it, so
  switching the Assistant on later starts nothing for a Run that exists (INV-HRN-01); the engine
  reads the setting once per call, so switching it off in the middle of a Run opens no session for
  the next call (014 research, M3). `Assistant.max_turns` is the budget of the Assistant's coding
  Runs when it is more than one ([016](../016-coding-agent/spec.md), INV-COD-38) and of its research
  workers. For every other Run it stays advisory; making it a limit there changes ordinary chat and is
  the maintainer's decision (014 tasks, T017).
- The Assistant's declaration is the one input of the decision about which tools a model may call
  ([015](../015-execution-authority/spec.md), INV-AUT-01 and INV-AUT-09): the declared tool types
  and the declared functions, read when the model asks. A Run's own `tools` list is stored and
  returned and authorises nothing. No Assistant keeps a list of vector stores (retrieval reads
  `tool_resources`): an update that names one is refused whoever owns the store, so a foreign id
  answers like a missing one and no store is read (INV-AUT-06, INV-AGT-07, GAP-34, GAP-43). Creating
  or changing an Assistant with a function named like a scratchpad or delegation tool answers 422
  and stores nothing; the platform's own ephemeral Assistants are built inside Core and still
  declare them (INV-AUT-13, GAP-41).
