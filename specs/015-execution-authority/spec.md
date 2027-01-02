# Feature Specification: Execution authority (who decides what an execution may do)

**Feature Branch**: `015-execution-authority`

**Created**: 2026-12-16

**Status**: Implemented. Every decision about what an agent execution may do is made by the
platform, from data that its owner wrote, in leaf modules that depend on nothing that executes: a
model's request, a field that a client can write, a destination that a tenant can name and a
credential in a source file are not authorities. All fourteen gaps of this context are closed
(GAP-31 to GAP-44). The first six came out of the investigation; the other eight are the findings
that the investigation listed for the maintainer and that were then fixed in the same pull request,
at the maintainer's request. The controls that the investigation found already in place are listed
in [research.md](research.md) and are unchanged. Four of the fixes are product decisions with no
single right answer: the safest option that keeps existing behaviour was built, and the
alternative is named in research.md section 8. The maintainer decided M10, which is done, and
accepted M1, M2 and M3 as built in the review of 2026-12-17. Rechecked on 2026-12-26 against `dev`
at e0e16e4: the dispatcher routes three names that the registry and the proof of FR-002 do not
know, on a condition of the Run (FR-025; [tasks.md](tasks.md), Phase 4). Closed the same day (T048,
GAP-198). On 2026-12-29 the maintainer had the standalone sandbox token route (M2) removed, and a
computer shell's file events are taken from the sandbox's frames alone (FR-029; T051, T052). The same day
the two memory tools ([020](../020-agent-memory/spec.md)) joined the names that are routed on a condition of
the Run (FR-025). On 2026-12-30 a null in the place of a Run's metadata stopped clearing the engine's keys
(FR-004, GAP-254; T054).

**Input**: The feature request "Agent Execution Security & Authorisation" (a draft deliverable
that is cross-cutting to the agent harness): establish and verify independent authorisation
controls across the sensitive execution boundaries of Project David agents. The initial
deliverables are an inventory of the existing authentication and authorisation controls, a map of
the execution and trust boundaries, an investigation of tenant isolation, of agent identity and
delegated permissions, of the authorisation of native tool execution and of MCP integrations, a
check that model-generated tool requests cannot grant themselves privileges, and a source-backed
gap analysis. Its principles: the model is not an authorisation authority, sensitive operations
need independent enforcement, existing primitives are reused, no parallel authentication or
authorisation system is built, and a new mechanism needs a demonstrated requirement. It does not
assume that anything is absent. The maintainer asked for every Spec Kit artifact, the constitution
included, to be updated and for the implementation to be completed in one pull request, and then,
on seeing the findings that the investigation had left for later, asked why they were not fixed in
the same pull request: they were. The investigation and its classification are in
[research.md](research.md).

The platform lets a model ask for tools, a client write into a Run, and an Assistant point at other
resources. None of those is an authority, and until now the code treated several of them as one: a
dispatcher that gated seven of the twelve tool names it routes, an engine that took the identity
it acts under from a field that the caller writes, two model workers that took the address they send
a prompt to from the same field, a key that could not be made to do less than its owner, messages
that named an Assistant nobody checked, a cache that two tenants shared and a database credential
in the source. This context specifies the rules that close those edges without adding a service,
a table, a status or a dependency: a registry of routed tools, a list of reserved Run metadata and
columns, the rule for what a kind of key may do and the rule for which Assistant a caller may use,
all leaves of the code (`services/tool_authority.py`, `services/run_metadata_policy.py`,
`services/api_key_policy.py`, `services/assistant_access.py`), read by the dispatcher, the Run and
message services, the key dependency and the workers. Its rules are the invariants `INV-AUT-01` to
`INV-AUT-25` in [contracts/invariants.md](contracts/invariants.md), proved by
`tests/invariants/test_execution_authority.py` and
`tests/invariants/test_execution_authority_boundaries.py` and the route walk of
`tests/invariants/test_iam.py` (offline, in every CI run). Where the code does not keep a rule the
rule still stands, and the shortfall is a registered gap; none is open.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The model proposes, the Assistant's declaration decides (Priority: P1)

A model names a tool. Whether the call runs depends on what the Assistant's owner declared, in
every execution mode, and never on what the model said, how it said it or what arguments it sent.

**Why this priority**: the tool gate is the boundary between a model that a tenant (or a prompt
injected into one) steers and the sandbox, the network, the tenant's files and further Runs. A
gate that covers seven of twelve routed names is not a gate.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
"platform_tool or declared_tool_type or function_declaration or own_declaration or
one_set_of_names or consumer_or_mcp or declaration_cannot_be_read or ephemeral_assistants"`.

**Acceptance Scenarios**:

1. **Given** an Assistant that declares nothing, or only a function of its own, **When** the model
   calls each routed tool name in one batch (twelve when this was written, fourteen since the coding
   tool of [016](../016-coding-agent/spec.md)), **Then** no handler runs and the model is told, call
   by call, that the tool is not available to this assistant (INV-AUT-01).
2. **Given** an Assistant that declares a platform tool type, **When** the model calls every routed
   name, **Then** exactly the functions that type provides run, and the delegation tools, which no
   type provides, do not (INV-AUT-01).
3. **Given** an Assistant that declares functions with the names of the scratchpad and delegation
   tools (the way the platform's own ephemeral Assistants do) and with the names of the sandboxed
   and outbound tools, **When** the model calls them, **Then** only the scratchpad and delegation
   tools run: a function with the name of `code_interpreter`, `computer`, `file_search` or a web
   tool authorises nothing (INV-AUT-01).
4. **Given** an Assistant whose declaration cannot be read, or a declaration that is malformed,
   **When** the model calls any routed tool, **Then** nothing runs and the refusal says nothing
   about why (INV-AUT-01).
5. **Given** the dispatcher, the gate, the MCP alias check and the platform's tool lists, **When**
   their names are compared, **Then** they are one set: a handler cannot be routed without being
   gated, or gated without a handler (INV-AUT-02).
6. **Given** a consumer or MCP function that the Assistant declared, **When** the model calls it,
   **Then** an Action is created and the client is handed the call; **Given** a name that is not
   declared (or is declared only by a platform tool type, by another type that carries a function,
   or by a malformed entry), **Then** the model is told in fixed words that name only the tool, and
   no Action, no MCP lookup, no client hand-over and no status change follows; **Given** a
   declaration that cannot be read, **Then** every consumer call is refused (INV-AUT-09).
7. **Given** a research worker, **When** it calls `update_scratchpad`, also where its Assistant
   lists the scratchpad, **Then** it is refused and the thread's scratchpad is unchanged (from dev at
   e0e16e4, FR-026).
8. **Given** a name that is routed only on a condition of the Run (`invoke_skill`, `task_tracker`,
   `explore`, `save_memory`, `delete_memory`), **When** the condition does not hold, **Then** the name is the Assistant's own function
   and passes the consumer gate like any other (from dev at e0e16e4, FR-025).

---

### User Story 2 - What a client writes is not what the engine believes (Priority: P1)

A client may write metadata into a Run. The engine keeps its own bookkeeping in the same field and
acts on it. The two are kept apart, and the user an execution acts for is always the Run's owner.

**Why this priority**: it was the one place where an identity was taken from a field that the
caller writes, and it let a client make the engine create Assistants, threads, messages and Runs
in another account's name.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
"bookkeeping or reserved_key or owner_of_a_run"`.

**Acceptance Scenarios**:

1. **Given** a client that creates a Run, replaces a Run's metadata or patches a Run's fields with
   a body that names an engine-owned key, **When** the request arrives, **Then** it is refused
   (422, naming the key) before anything changes, and the client's own keys are stored as before
   (INV-AUT-03). A patch that sends a null, or anything else that is no object, in the place of the
   metadata is refused too, because it would take the engine's keys away without naming one.
2. **Given** the engine delegating work, **When** it creates the child Run through its own entry
   point, **Then** the reserved keys are written and read back, and the child is a Run of the
   parent's owner (INV-AUT-03).
3. **Given** every worker of the engine, **When** it decides who it acts for, **Then** it takes the
   owner of the Run and no code reads that identity out of a Run's metadata (INV-AUT-04).

---

### User Story 3 - The platform chooses where a prompt goes and which secret signs (Priority: P1)

The address that a model call is sent to and the secret that signs a ticket are the operator's
choice. No request, no Run field and no published default decides either.

**Why this priority**: a destination that a tenant can name is a server-side request that the
tenant steers (constitution VI); a signer with a published default signs for anyone.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
"where_the_server_sends or model_endpoint or ticket_signer or secret_has_a_default"`.

**Acceptance Scenarios**:

1. **Given** a Run whose metadata and request carry a name that looks like an endpoint, **When** the
   vLLM or Ollama worker sends the prompt, **Then** it goes to the registered route or to the
   configured server, and a model that needs a registered route and has none is refused before any
   request is made (INV-AUT-05).
2. **Given** the source of the platform, **When** it is scanned, **Then** no production code reads
   an endpoint from a Run's or a request's metadata (INV-AUT-05).
3. **Given** a deployment without `SANDBOX_AUTH_SECRET`, **When** the computer-ticket route is
   asked for a ticket, **Then** it answers 500 in a fixed message and no ticket exists; a ticket
   signed with a published default is not one the platform made (INV-AUT-07).
4. **Given** the source of the platform, **When** it is scanned, **Then** no production code reads
   a secret, token, password or key from the environment with a literal default (INV-AUT-07).

---

### User Story 4 - Every route authenticates or is on a closed list, and a foreign id answers like a missing one (Priority: P1)

A caller that has not proved who they are reaches nothing but the nine routes that are open on
purpose, and a tenant that names another tenant's resource learns nothing about it on any route.

**Why this priority**: these are the two properties that every other control stands on, and the
documentation claimed a stronger one than the code had ("no unauthenticated surface").

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
every_route_authenticates; python -m pytest test_iam.py -k every_route_that_names_a_resource`.

**Acceptance Scenarios**:

1. **Given** the routes of the real application, **When** they are enumerated, **Then** each
   carries an API-key dependency or is one of the nine open routes (the greeting, the health
   probe, the API description, two documentation pages, the OAuth redirect page, the signed file
   download, the completions route, which authenticates inside its handler, and since 2026-12-27 the
   socket on which a browser watches a computer shell, whose ticket is the credential, INV-SBX-18), and
   each of those is listed with its reason (INV-AUT-08).
2. **Given** a route that is added without authentication, **When** the suite runs, **Then** it
   fails until its author lists the route with the reason (INV-AUT-08).
3. **Given** every route that takes a path parameter, **When** a second tenant calls it with the
   first tenant's id and with an id that does not exist, **Then** the two answers are the same in
   status and in words, and a parameter that the walk cannot fill is listed with the proof that
   covers it (INV-IAM-08).

---

### User Story 5 - An Assistant answers with what its owner owns, and a tool failure says nothing (Priority: P2)

Updating an Assistant never reads another tenant's vector store back, nothing else can attach a
store to an Assistant without the same check, and a failing store in a file search tells the model
nothing about the platform's network.

**Why this priority**: both leak a little (a store's record, a host name), and both are the same
mistake as a bigger one that was already closed: a lookup by id alone, and the text of an exception.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
"vector_store"; python -m pytest test_execution_authority_boundaries.py -k attaches_a_vector_store`.

**Acceptance Scenarios**:

1. **Given** an Assistant update that names a vector store that another tenant owns, **When** it is
   applied, **Then** the store is not attached and nothing of it (identity, name, collection,
   configuration) is in the answer, which is the answer for an id that does not exist (INV-AUT-06).
2. **Given** the source of Core, **When** it is read, **Then** the Assistant service is the only
   code that writes the link between an Assistant and a vector store, and no method that does so
   by id alone exists (INV-AUT-06; GAP-43).
3. **Given** a file search whose vector store raised, **When** its output is read, **Then** it says
   fixed words and none of the exception's text (INV-ARC-03; GAP-36).

---

### User Story 6 - The decision is the same in every execution mode (Priority: P2)

Ordinary chat, an Agent Mode Run, a research worker and a mode that is added later are authorised
by the same code, and the agent harness consumes the decision without owning a copy.

**Why this priority**: the request makes the controls cross-cutting to the harness and forbids
coupling enforcement to one execution implementation.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
modules_that_decide; python -m pytest test_agent_harness.py -k which_tools`.

**Acceptance Scenarios**:

1. **Given** the modules that hold the registry of routed tools, the list of reserved Run metadata
   and columns, the rule for what a kind of key may do and the rule for which Assistant a caller
   may use, **When** their imports are read, **Then** they name the tool definitions and nothing
   else of the platform: no engine, harness, provider, router, client or service (INV-AUT-10).
2. **Given** the dispatcher, the Run service, the message service and the key dependency, **When**
   their source is read, **Then** they read the decision from those modules (INV-AUT-10).
3. **Given** a model that names a platform tool its Assistant did not declare, **When** the engine
   routes the call in Agent Mode and in ordinary chat, **Then** both refuse it with the same text
   (INV-HRN-07, unchanged).

---

### User Story 7 - A key can be made to read and nothing else (Priority: P1)

The owner of an account can make a key that only reads: a dashboard, a report job or a tool that
browses holds a credential that cannot create, change, run or revoke anything. The same fence holds
wherever a key is resolved, and the two places that signed or authenticated on their own are held to
it.

**Why this priority**: before this change a key acted with all the rights of its owner, so
sharing a key with anything meant sharing the account. The kind of a key has to be part of the key
that the server issued, because a field that a client can write is not an authority (constitution
XI).

**Independent Test**: `cd tests/invariants && python -m pytest
test_execution_authority_boundaries.py -k "read_only or sandbox_token or training_application or
training_copy"`.

**Acceptance Scenarios**:

1. **Given** an ordinary key, **When** its owner creates a key with `read_only=true`, **Then** the
   new key has the prefix `ro_`, reads what its owner reads (GET, HEAD, OPTIONS), and every other
   method answers `403 This API key is read-only.` before anything changes (INV-AUT-11).
2. **Given** every route of the real application that changes anything and depends on the key
   dependency (72 at this commit), **When** a read-only key calls each, **Then** each answers the
   same 403 (INV-AUT-11).
3. **Given** the completions route, which authenticates inside its handler (stateless and stateful),
   and any caller of the key dependency that gives it no request, **When** a read-only key arrives,
   **Then** it is refused: a caller that has no method to offer fails closed, and an ordinary key is
   not affected (INV-AUT-11).
4. **Given** a key that was issued before this change, **When** it is used, **Then** it is an
   ordinary key and nothing about it changes; a read-only key is a new key (INV-AUT-11).
5. **Given** the training application, which ships alone, **When** the owner of a key has an
   erasure receipt, or a read-only key calls a method that changes anything, **Then** it answers as
   the main API does, from its own copy of the two rules that a proof compares with the main API's
   and that imports nothing from it and nothing from the ORM but the key model (INV-AUT-21).
6. **Given** the routes of the API, **When** a key asks, **Then** none hands it a token that runs
   code, and the admission check admits a token that names a user and no Run for nothing
   (INV-AUT-12).

---

### User Story 8 - What a client names must be the client's to use, and what the engine counts stays the engine's (Priority: P2)

A tenant cannot declare a function with the name of a platform orchestration tool, cannot move the
counter that its own turn budget is counted against, and cannot sign a message with an Assistant it
may not use.

**Why this priority**: each is a field that a client writes and that something else then trusts: a
name that the platform's handler answers, a number the engine counts against a limit and an id that
the engine reads back.

**Independent Test**: `cd tests/invariants && python -m pytest
test_execution_authority_boundaries.py -k "orchestration_tool or reserved_name or turn_counter or
names_only_an_assistant or message_routes or engine_still_records"`.

**Acceptance Scenarios**:

1. **Given** a tenant that creates or changes an Assistant with a function named like a scratchpad
   or delegation tool, **When** the request arrives, **Then** it answers 422 naming the name and
   nothing is stored; ordinary names and the platform's tool types are untouched, and the
   platform's own ephemeral Assistants (built inside Core) still authorise their tools (INV-AUT-13).
2. **Given** a client that patches a Run's fields with `current_turn`, **When** the request arrives,
   **Then** it is refused whole (422, naming the field) and nothing changes; the engine writes the
   counter through its own entry point as before and the fields a client may write are stored
   (INV-AUT-14).
3. **Given** a message created, answered with a tool output or saved as an assistant message over
   HTTP, **When** it names an Assistant that its writer owns or that was shared with them (or a
   protected one with the protected key), **Then** it is stored; **When** it names none, a deleted
   one or another tenant's, **Then** it answers 404 exactly as an id that does not exist and nothing
   is stored; the engine, which writes with no caller, records the Assistant it runs for as before
   (INV-AUT-15).

---

### User Story 9 - What one tenant loaded is not what another reads, and a share carries the use and never the credential (Priority: P2)

The web tools' cache is kept per tenant, and a user an Assistant is shared with can use its tools
without ever being able to read the credential behind them.

**Why this priority**: both are places where two tenants meet: a cache keyed by the URL alone, and
an integration that one tenant registered and another's Run uses.

**Independent Test**: `cd tests/invariants && python -m pytest
test_execution_authority_boundaries.py -k "tenant_loaded or engines_web_tools or http_web_tools or
web_reader_is_reached or share_lets_the_sharee"`.

**Acceptance Scenarios**:

1. **Given** a page that one tenant's Run read, **When** another tenant scrolls it, searches it or
   asks for its icon, **Then** it finds nothing (a cache miss) and its own read fetches the page
   again; the engine takes the tenant from the owner of the Run (the Run row, never a tool
   argument), the HTTP web tools from the owner of the key, and no code that serves a caller or a
   Run reaches the reader without a view of one tenant (INV-AUT-16).
2. **Given** an Assistant shared with a user, **When** that user reads anything they are allowed to
   read, **Then** nothing returns a token, a header or a reference to a stored credential, and the
   configuration, the attachments and the registrations are the owner's to read; **When** a Run of
   the sharee uses the Assistant's MCP tools, **Then** the executor acts as the owner of the
   registration with that registration's own credential (INV-AUT-17: the use is shared, the
   credential never is).

---

### User Story 10 - Nothing in the source is a credential, nothing acts on a field nobody stores, and an operator can see what old data holds (Priority: P2)

No source file carries a password in a connection URL, the webhook fields that the schemas accept
stay inert, a read-only program tells an operator which old Runs a client wrote the engine's
bookkeeping into, and a call to a feature that was removed is answered in fixed words.

**Why this priority**: each is a loose end that the investigation found and that a later change
could turn into a hole: a published credential, a field a sender could start to read, an unanswerable
question about legacy data, and a dispatcher that routes to nothing.

**Independent Test**: `cd tests/invariants && python -m pytest
test_execution_authority_boundaries.py -k "matcher or password_in_a_url or no_database_credential or
webhook_fields or audit or removed_engineer"`.

**Acceptance Scenarios**:

1. **Given** every file of the applications and the packages, **When** they are scanned, **Then** none
   holds a password inside a connection URL (a placeholder, a value read from the environment and a
   name that says it is an example are not passwords), the platform's constants hold no database URL,
   and the scan names the file and the line, never the password (INV-AUT-18).
2. **Given** the schemas that accept `webhook_url` and `webhook_secret`, **When** the source is read,
   **Then** no column stores them and nothing else names them, so no sender exists; one that is added
   must pass the outbound network policy and change this proof (INV-AUT-19).
3. **Given** Runs of three tenants, some with the engine's own bookkeeping and some written by a
   client, **When** the audit program runs, **Then** it names exactly the Runs a client wrote into
   (an owner that is not the Run's, a lineage that belongs to someone else, a removed endpoint
   override), prints Run ids, owner ids and key names, shows the id that a client claimed only
   quoted and cut short and never prints an endpoint or any other value a client wrote, and has no
   option, statement or call that writes (INV-AUT-20).
4. **Given** a model that calls `delegate_engineer_task`, **When** the dispatcher routes it, **Then**
   the call is recorded as a failed Action in fixed words that name only the tool, the model is told
   not to call it again and the Run goes on; nothing is delegated and no Run is created
   (INV-AUT-22).

### Edge Cases

- **A legacy Run whose metadata already carries a reserved key.** The engine no longer reads an
  owner out of it; `scratch_pad_thread` and `delegated_model` are still read, and the first is
  bounded by the scratchpad's owner check (research.md, M5). The audit program lists such Runs
  (INV-AUT-20).
- **An explorer's binding** ([016](../016-coding-agent/spec.md), T081). Since 2026-12-20 the
  reserved keys also hold `coding_explorer`: it names the coding Run that an explorer reads for and
  the call that started it, and Core's admission gives the explorer's calls a read-only session on
  that Run's workspace, so a client that could write it could read another Run's workspace. A
  client's create, replacement or patch that names it is refused like the other reserved keys, and
  the engine writes it through its own entry point (INV-AUT-03 restated).
- **The network credentials' routes** ([016](../016-coding-agent/spec.md), T047). Since 2026-12-20
  `PUT` and `DELETE /v1/coding/network-credentials/{host}` change something and depend on the key
  dependency, so a read-only key is refused with the same 403 before anything changes (INV-AUT-11,
  whose walk over every such route covers them without a change) while `GET` works; a credential
  has no identifier to guess, since its row is found by its owner and the host, and the tenant
  walk of INV-IAM-08 leaves the path parameter `host` to INV-COD-29, which proves that another
  owner is answered like a missing one.
- **An operator that set an endpoint through a Run.** The override is gone; the variables
  `VLLM_BASE_URL` and `OLLAMA_BASE_URL` and the registry of routes are what remain (research.md, D6).
- **A tenant function named like an orchestration tool.** Creating or changing an Assistant with one
  now answers 422 (INV-AUT-13). An Assistant that already carries such a function keeps working as
  before (the gate authorises the name and the dispatcher routes it to the platform handler) and is
  refused only when an update names its tools again, until the name is changed.
- **`delegate_engineer_task`.** It is in the registry because the dispatcher routes it; its feature
  was backed out in February 2026, so a call that the gate authorises is now answered in fixed words
  instead of raising `AttributeError` (INV-AUT-22; research.md, M6).
- **A route that authenticates inside its handler.** The completions route is on the open list
  because its dependency list is empty; the proof reads that its handler calls `get_api_key`, and
  the inference route test of INV-IAM-08 shows that it does so before it looks anything up. A
  handler that authenticates for itself gives the dependency no request, so a read-only key is
  refused there: add the request if a read-only key should pass (INV-AUT-11).
- **A command that prints what reads like a file.** It is text like any other: only the sandbox's
  own frames name a file (INV-AUT-25).
- **Two list routes.** For a foreign id and a missing id they both answer an empty list; that is
  the same answer and is counted as decided.
- **A read-only key that is asked to make a key, or to write anything.** It is a POST, so it is
  refused; a read-only key cannot widen itself.
- **A client that names an Assistant it cannot use in a message.** It used to be stored and is now a
  404. The engine, the SDK's own flows and the private portal name the Run's own Assistant, which the
  caller owns or has a protected key for.
- **Web pages cached before this change.** The old shared keys are never read again and expire within
  the hour; a tenant's first read after the change fetches the page again.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (the model proposes): A tool call that names a tool the dispatcher routes to a platform
  handler MUST run only if the Assistant's own declaration authorises that name; a platform tool
  type authorises the functions it provides, a function definition authorises only the scratchpad
  and delegation tools, an unreadable or malformed declaration authorises nothing, and a refused
  call runs no handler and is answered to the model in fixed words, in every execution mode.
  Invariant: INV-AUT-01 (GAP-31 closed).
- **FR-002** (one registry): The names the dispatcher routes, the names the decision covers, the
  names an MCP alias may not take and the platform's tool lists MUST be one set. Invariant:
  INV-AUT-02 (GAP-31 closed).
- **FR-003** (consumer and MCP calls): A function that a consumer or an MCP integration provides
  MUST run only if the Assistant declared it as a function; a refused call MUST create no Action,
  look up no MCP executor, hand nothing to a client and leave the Run's status alone; an
  unreadable declaration MUST authorise nothing. Invariant: INV-AUT-09.
- **FR-004** (engine bookkeeping): The keys that the engine keeps its own bookkeeping in MUST be
  refused when a client names them in a Run it creates, in a metadata replacement and in a field
  patch, and the engine MUST write them only through its own entry points. No client MUST clear them
  either: a patch merges an object into a Run's metadata and refuses anything else in its place.
  Invariant: INV-AUT-03 (GAP-32 and GAP-254 closed).
- **FR-005** (identity): The user an execution acts for MUST be the owner of the Run, and no code
  MUST read that identity out of a Run's metadata. Invariant: INV-AUT-04 (GAP-32 closed).
- **FR-006** (destination): A model call MUST be sent only to a registered route or to the
  configured server; neither the request nor the Run's metadata MUST name it, and a model that
  needs a registered route and has none MUST be refused before any request is made. Invariant:
  INV-AUT-05 (GAP-33 closed).
- **FR-007** (an Assistant's own resources): An Assistant update MUST attach and read back only the
  vector stores that the caller owns; a foreign id MUST answer as a missing one; no other code MUST
  write the link between an Assistant and a vector store. Invariant: INV-AUT-06 (GAP-34 and GAP-43
  closed).
- **FR-008** (no default secret): A signer MUST refuse to sign when its secret is not configured,
  with a fixed message, and no production code MUST read a secret from the environment with a
  literal default. Invariant: INV-AUT-07 (GAP-35 closed).
- **FR-009** (closed list of open routes): Every route MUST authenticate its caller or be on the
  closed list of open routes with a reason. Invariant: INV-AUT-08.
- **FR-010** (a leaf): The modules that hold the decision MUST import nothing that executes, and
  the dispatcher, the Run service, the message service and the key dependency MUST read it from
  there. Invariant: INV-AUT-10.
- **FR-011** (fixed words): What a tool returns to the model about a failing store MUST be fixed
  words. Invariant: INV-ARC-03 (GAP-36 closed).
- **FR-012** (the kind of a key): A key made with `read_only=true` MUST carry its own prefix, MAY use
  only GET, HEAD and OPTIONS, and MUST be refused with 403 in fixed words for every other method,
  in every place that resolves a key (the key dependency, the handlers that authenticate for
  themselves, which have no method and so refuse it, and the training application); the kind MUST
  be read from the stored prefix and from nothing a caller sends. Invariants: INV-AUT-11 and
  INV-AUT-21 (GAP-44 closed).
- **FR-013** (sandbox tokens): No route MUST hand a client a token that runs code. The admission
  check MUST verify the signature, MUST admit no token that names a user and no Run, and MUST admit
  a Run's program without a room or a viewer's role. Invariant: INV-AUT-12.
- **FR-014** (reserved names): Creating or changing an Assistant through the API MUST refuse (422,
  naming the name) a function that takes the name of a scratchpad or delegation tool, before
  anything is stored. Invariant: INV-AUT-13 (GAP-41 closed).
- **FR-015** (the turn counter): A client's field patch of a Run MUST be refused whole (422, naming
  the field) when it names the counter that the turn budget is counted against; the engine's own
  write MUST be unchanged. Invariant: INV-AUT-14 (GAP-39 closed).
- **FR-016** (a message's Assistant): A message created, answered with a tool output or saved as an
  assistant message over HTTP MUST name an Assistant that its writer owns or that was shared with
  them (or a protected one with the protected key), by the one rule that Run admission uses; any
  other answer MUST be the 404 for an id that does not exist and MUST store nothing. Invariant:
  INV-AUT-15 (GAP-38 closed).
- **FR-017** (the web cache): Every key of the web cache MUST carry the tenant that read the page;
  the engine MUST take the tenant from the owner of the Run, the HTTP web tools from the owner of
  the key, and nothing that serves a caller or a Run MUST reach the reader without a view of one
  tenant. Invariant: INV-AUT-16 (GAP-40 closed).
- **FR-018** (a share): A share MUST carry the use of an Assistant and MUST NOT carry the
  credential behind its tools: nothing that a sharee can read returns a token, a header or a
  reference to a stored credential, and the executor MUST act as the owner of the registration it
  uses. Invariant: INV-AUT-17.
- **FR-019** (no credential in source): No file of an application or a package MUST hold a password
  inside a connection URL, and the platform's constants MUST hold no database URL. Invariant:
  INV-AUT-18 (GAP-37 closed).
- **FR-020** (inert webhook fields): No column MUST store the webhook fields that the Assistant
  schemas accept and no production code MUST read them. Invariant: INV-AUT-19.
- **FR-021** (the audit): The program that lists the Runs a client wrote the engine's bookkeeping
  into MUST only read and MUST print ids and key names; the id that a client claimed is shown quoted
  and cut short, and no endpoint or other value that a client wrote is printed. Invariant:
  INV-AUT-20.
- **FR-022** (the training application): The training application MUST refuse a key whose owner has
  an erasure receipt like an invalid key, and a read-only key for every method that changes
  anything, from its own copy of the rules, which MUST agree with the main API's, import nothing
  from it and take nothing from the ORM but the key model (the image's release of the ORM is older
  than the main API's). Invariant: INV-AUT-21 (GAP-44 closed).
- **FR-023** (a removed tool): A call to a tool that the platform no longer has MUST be answered in
  fixed words that name only the tool, MUST delegate nothing and MUST let the Run go on. Invariant:
  INV-AUT-22 (GAP-42 closed).
- **FR-024** (compatibility): The routes, the SDK, the status vocabulary and the schema MUST be
  unchanged, except for what a caller can now see: a 422 for a reserved Run metadata key, for
  `current_turn` in a client's field patch and for a reserved function name in an Assistant; a 404
  for a message that names an Assistant its writer may not use; the optional `read_only` query
  parameter of key creation and the 403 of a read-only key; fixed words for a call of the removed
  engineer delegation; and one cache miss per page after the cache keys changed. The engine's own
  path (ordinary chat, Agent Mode, research workers) MUST pay no extra SQL statement for the
  checks; a client's message write pays one Assistant read, a Run creation one fewer, and a web tool
  pays one read of the Run's owner the first time a Run uses it. Proved by the existing suites and by
  the measurement in [quickstart.md](quickstart.md), not by a rule of this context alone.
- **FR-025** (conditional names, from dev at e0e16e4): A name that the dispatcher routes to a platform
  handler only on a condition of the Run (`invoke_skill` and `task_tracker`, where the coding tool
  serves them and the Assistant has no function of that name; `explore`, where the Run's own snapshot
  declares explorers; `save_memory` and `delete_memory`, where the Run may write its memory and the
  Assistant has no function of that name, spec [020](../020-agent-memory/spec.md)) MUST be authorised by that condition and by nothing else, MUST otherwise stay the
  Assistant's own, MUST stand in the registry of the decision with its condition and MUST be read by
  the proof of FR-002 like every other branch (`CONDITIONAL_TOOL_NAMES`; T048).
- **FR-026** (research workers, from dev at e0e16e4): A research worker MUST NOT write the thread's
  scratchpad, whatever its Assistant lists: the gate takes the name out of what the worker may call and
  the dispatcher answers in the fixed words of a refusal. Proved by Core's unit test
  `test_research_worker_dispatch.py::test_worker_cannot_overwrite_shared_scratchpad`.
- **FR-027** (the web access switch, 2026-12-29): An Assistant whose web access is switched on MUST
  be authorised for the web tools that the switch offers the model, so that they run when the model
  calls them; a research supervisor, an engineer and a junior engineer are never offered them and
  are not authorised by the switch (INV-AUT-23).
- **FR-028** (arguments, 2026-12-29): A call's arguments MUST fit the parameters that its tool
  declares (the platform's definition, or the Assistant's own function) before a platform handler
  runs it or a client is asked to: an object, the required parameters given and not null unless the
  declaration allows null, each value of a declared type. An ill-fitting call MUST be recorded as a
  failed Action and answered to the model with the faults, never its values, and the Run goes on
  (INV-AUT-24). The check is of the top level and of `type` only; it changes no value. The coding
  tool checks its own calls.
- **FR-029** (a computer shell's files, 2026-12-29): A computer shell's files MUST be announced by
  the sandbox's own frames and by nothing that the terminal's text says, each with the link made for
  the file's owner; Core MUST NOT make one with its administrator's credentials (INV-AUT-25).

### Key Entities *(include if feature involves data)*

- **ToolAuthority** (aggregate): the Assistant's declaration, the registry of the names the
  dispatcher routes and the decision that turns the first into the names it authorises, the
  orchestration names that a tenant may not use for its own functions (INV-AUT-13), what a share
  carries (INV-AUT-17) and the answer for a tool that the platform no longer has (INV-AUT-22). It has
  no table: the declaration is the Assistant's `tools` array.
- **RunBookkeeping** (aggregate): the keys of a Run's metadata and the columns that the engine owns,
  the rule that the acting identity is the Run's owner and the read-only audit of old Runs
  (INV-AUT-03, INV-AUT-04, INV-AUT-14, INV-AUT-20).
- **ExecutionBoundary** (aggregate): the points where something that executes meets something that
  a tenant or a model supplies: the destination of a model call, the vector stores an Assistant
  answers with, the secret that signs a ticket and the token it signs, the routes that authenticate
  and the kind of key that does, the Assistant that a message names, the web cache's tenant, the
  webhook fields that nothing reads, the credentials that no source file may carry and the leaf
  modules that decide, and what a command's output may announce (INV-AUT-25).

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All twenty-five invariants of the context (`INV-AUT-01` to `INV-AUT-25`) are proved by
  at least one test (61 test functions, most of them in `test_execution_authority.py` and
  `test_execution_authority_boundaries.py`, none an expected failure); checked by `test_registry.py`.
- **SC-002**: All 133 required mutants of the context are killed, as an unprivileged user as in CI;
  checked by `python mutation/run_kill_list.py --context authority`.
- **SC-003**: GAP-31 (medium), GAP-32 (high), GAP-33 (critical), GAP-34 to GAP-36 (low), GAP-37
  (high), GAP-38 to GAP-43 (low), GAP-44 (medium), and what was found later (GAP-64, low, GAP-198 and GAP-254, medium)
  are closed with regression tests and required mutants; no gap of the context is open and none is encoded as a strict expected failure.
- **SC-004**: The engine's own path is the same: every other test of the invariant suite and the
  Core unit tests pass unchanged apart from the tests that named the changed signatures, and a plain
  chat turn runs the same number of SQL statements before and after (measured,
  [quickstart.md](quickstart.md)).
- **SC-005**: The change adds no table, column, status, route, process, queue or dependency (`git
  diff --stat` shows `apps/core`, the tests, the specs and the constitution, and under `packages/`
  only the shared constant that held a database URL and a paragraph of two `SECURITY.md` files, no
  lockfile); what a caller can see is listed in FR-024.
- **SC-006**: Each of the eight deliverables of the request is answered, with source references
  and a reproducible command, in [research.md](research.md); each existing control is classified
  as verified or verified with its proof added, each gap as fixed and each product decision as
  decided, with the alternative named.
- **SC-007**: No person, credential or exploit recipe appears in any document of this context
  (checklist CHK017).
- **SC-008**: No file of an application or a package holds a password in a connection URL
  (INV-AUT-18), checked on every CI run by a scan that prints the file and the line and never the
  password.

## Assumptions

- The Assistant's declaration is the authority for what a model may call, as the dispatcher says
  ([research.md](research.md), rows 8 and 12); no per-Run or per-key override exists or was added.
- The reserved keys have no client user: the SDK, its examples and the repository never write them
  ([research.md](research.md), section 7). The same holds for `current_turn`: the portal, the SDK and
  the repository never patch it.
- The kind of a key is part of the key that the server issued (its prefix, covered by the key's
  hash), so no column is needed and no release of the ORM is needed. A key that was issued before
  this change is an ordinary key.
- Severity follows the constitution's scale; the reach of GAP-33 depends on what stands in front of
  Core and on what Core's network can reach.
- The suite's database is SQLite; the checks of this context read no row except the Assistant of a
  message and the owner of a Run once, and take no lock, so the proofs do not depend on the engine
  (unlike [014](../014-agent-harness/spec.md), M6).
- The private portal was read for its calls into Core only: none of the changes that a caller can
  see breaks a call that it makes (research.md, section 7).
- Other bounded contexts reach this one through the Assistant's declaration, the Run service and the
  dispatcher: [002-identity-access](../002-identity-access/spec.md) (the key, the privilege levels
  and the foreign-id rule), [003-conversation](../003-conversation/spec.md) (the scratchpad, the
  reserved message metadata, the Assistant a message names), [004-agent-configuration](../004-agent-configuration/spec.md)
  (the declaration, the reserved function names and the vector stores of an Assistant),
  [005-run-execution](../005-run-execution/spec.md) (the Run's metadata, owner and turn counter),
  [006-execution-ledger](../006-execution-ledger/spec.md) (delegation links and lineage),
  [007-inference-accounting](../007-inference-accounting/spec.md) (the destination of a model call),
  [008-knowledge](../008-knowledge/spec.md) (stores and search), [009-tool-integration](../009-tool-integration/spec.md)
  (the dispatcher, MCP, the outbound policy, the web reader's cache), [010-training](../010-training/spec.md)
  (the training application's key fences), [012-client-sdk](../012-client-sdk/spec.md) (the SDK sends
  no reserved key), [013-execution-sandbox](../013-execution-sandbox/spec.md) (the ticket signer, the
  sandbox token and admission) and [014-agent-harness](../014-agent-harness/spec.md) (consumes the
  decision and owns the turn counter's use).
