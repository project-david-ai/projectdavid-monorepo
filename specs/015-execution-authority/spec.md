# Feature Specification: Execution authority (who decides what an execution may do)

**Feature Branch**: `015-execution-authority`

**Created**: 2026-12-16

**Status**: Implemented. Every decision about what an agent execution may do is made by the
platform, from data that its owner wrote, in one place that depends on nothing that executes: a
model's request, a field that a client can write and a destination that a tenant can name are not
authorities. All six gaps of this context are closed (GAP-31 to GAP-36); the controls that the
investigation found already in place are listed in [research.md](research.md) and are unchanged.
The decisions that belong to the maintainer are listed there too (M1 to M10).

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
included, to be updated and for the implementation to be completed in one pull request. The
investigation and its classification are in [research.md](research.md).

The platform lets a model ask for tools, a client write into a Run, and an Assistant point at other
resources. None of those is an authority, and until now the code treated three of them as one: a
dispatcher that gated seven of the twelve tool names it routes, an engine that took the identity
it acts under from a field that the caller writes, and two model workers that took the address
they send a prompt to from the same field. This context specifies the rules that close those
edges without adding a service, a table, a status or a dependency: a registry of routed tools and
a list of reserved Run metadata, both leaves of the code (`services/tool_authority.py` and
`services/run_metadata_policy.py`), read by the dispatcher, the Run service and the workers. Its
rules are the invariants `INV-AUT-01` to `INV-AUT-10` in [contracts/invariants.md](contracts/invariants.md),
proved by `tests/invariants/test_execution_authority.py` and the route walk of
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
   calls each of the twelve routed tool names in one batch, **Then** no handler runs and the model
   is told, call by call, that the tool is not available to this assistant (INV-AUT-01).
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
   (INV-AUT-03).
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

A caller that has not proved who they are reaches nothing but the eight routes that are open on
purpose, and a tenant that names another tenant's resource learns nothing about it on any route.

**Why this priority**: these are the two properties that every other control stands on, and the
documentation claimed a stronger one than the code had ("no unauthenticated surface").

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
every_route_authenticates; python -m pytest test_iam.py -k every_route_that_names_a_resource`.

**Acceptance Scenarios**:

1. **Given** the routes of the real application, **When** they are enumerated, **Then** each
   carries an API-key dependency or is one of the eight open routes (the greeting, the health
   probe, the API description, two documentation pages, the OAuth redirect page, the signed file
   download and the completions route, which authenticates inside its handler), and each of those
   is listed with its reason (INV-AUT-08).
2. **Given** a route that is added without authentication, **When** the suite runs, **Then** it
   fails until its author lists the route with the reason (INV-AUT-08).
3. **Given** every route that takes a path parameter, **When** a second tenant calls it with the
   first tenant's id and with an id that does not exist, **Then** the two answers are the same in
   status and in words, and a parameter that the walk cannot fill is listed with the proof that
   covers it (INV-IAM-08).

---

### User Story 5 - An Assistant answers with what its owner owns, and a tool failure says nothing (Priority: P2)

Updating an Assistant never reads another tenant's vector store back, and a failing store in a
file search tells the model nothing about the platform's network.

**Why this priority**: both leak a little (a store's record, a host name), and both are the same
mistake as a bigger one that was already closed: a lookup by id alone, and the text of an exception.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
"vector_store"`.

**Acceptance Scenarios**:

1. **Given** an Assistant update that names a vector store that another tenant owns, **When** it is
   applied, **Then** the store is not attached and nothing of it (identity, name, collection,
   configuration) is in the answer, which is the answer for an id that does not exist (INV-AUT-06).
2. **Given** a file search whose vector store raised, **When** its output is read, **Then** it says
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

1. **Given** the modules that hold the registry of routed tools and the list of reserved Run
   metadata, **When** their imports are read, **Then** they name the tool definitions and nothing
   else of the platform: no engine, harness, provider, router, client or service (INV-AUT-10).
2. **Given** the dispatcher and the Run service, **When** their source is read, **Then** they read
   the decision from those modules (INV-AUT-10).
3. **Given** a model that names a platform tool its Assistant did not declare, **When** the engine
   routes the call in Agent Mode and in ordinary chat, **Then** both refuse it with the same text
   (INV-HRN-07, unchanged).

### Edge Cases

- **A legacy Run whose metadata already carries a reserved key.** The engine no longer reads an
  owner out of it; `scratch_pad_thread` and `delegated_model` are still read, and the first is
  bounded by the scratchpad's owner check (research.md, M5).
- **An operator that set an endpoint through a Run.** The override is gone; the variables
  `VLLM_BASE_URL` and `OLLAMA_BASE_URL` and the registry of routes are what remain (research.md, D6).
- **A tenant function named like an orchestration tool.** The gate authorises the name when the
  Assistant declares it as a function, and the dispatcher routes it to the platform handler, as it
  always did (research.md, M4).
- **`delegate_engineer_task`.** It is in the registry because the dispatcher routes it; its handler
  was backed out in February 2026, so a call that the gate authorises raises `AttributeError`
  (research.md, M6).
- **A route that authenticates inside its handler.** The completions route is on the open list
  because its dependency list is empty; the proof reads that its handler calls `get_api_key`, and
  the inference route test of INV-IAM-08 shows that it does so before it looks anything up.
- **Two list routes.** For a foreign id and a missing id they both answer an empty list; that is
  the same answer and is counted as decided.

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
  patch, and the engine MUST write them only through its own entry points. Invariant: INV-AUT-03
  (GAP-32 closed).
- **FR-005** (identity): The user an execution acts for MUST be the owner of the Run, and no code
  MUST read that identity out of a Run's metadata. Invariant: INV-AUT-04 (GAP-32 closed).
- **FR-006** (destination): A model call MUST be sent only to a registered route or to the
  configured server; neither the request nor the Run's metadata MUST name it, and a model that
  needs a registered route and has none MUST be refused before any request is made. Invariant:
  INV-AUT-05 (GAP-33 closed).
- **FR-007** (an Assistant's own resources): An Assistant update MUST attach and read back only the
  vector stores that the caller owns; a foreign id MUST answer as a missing one. Invariant:
  INV-AUT-06 (GAP-34 closed).
- **FR-008** (no default secret): A signer MUST refuse to sign when its secret is not configured,
  with a fixed message, and no production code MUST read a secret from the environment with a
  literal default. Invariant: INV-AUT-07 (GAP-35 closed).
- **FR-009** (closed list of open routes): Every route MUST authenticate its caller or be on the
  closed list of open routes with a reason. Invariant: INV-AUT-08.
- **FR-010** (a leaf): The modules that hold the decision MUST import nothing that executes, and
  the dispatcher and the Run service MUST read it from there. Invariant: INV-AUT-10.
- **FR-011** (fixed words): What a tool returns to the model about a failing store MUST be fixed
  words. Invariant: INV-ARC-03 (GAP-36 closed).
- **FR-012** (compatibility): The routes, the SDK, the status vocabulary and the schema MUST be
  unchanged, except that a write of a reserved Run metadata key is a 422. Ordinary chat MUST pay no
  extra SQL statement for the checks. Proved by the existing suites and by the measurement in
  [quickstart.md](quickstart.md), not by a rule of this context alone.

### Key Entities *(include if feature involves data)*

- **ToolAuthority** (aggregate): the Assistant's declaration, the registry of the names the
  dispatcher routes and the decision that turns the first into the names it authorises. It has no
  table: the declaration is the Assistant's `tools` array.
- **RunBookkeeping** (aggregate): the keys of a Run's metadata that the engine owns and the rule
  that the acting identity is the Run's owner.
- **ExecutionBoundary** (aggregate): the points where something that executes meets something that
  a tenant or a model supplies: the destination of a model call, the vector stores an Assistant
  answers with, the secret that signs a ticket, the routes that authenticate and the leaf modules
  that decide.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All ten invariants of the context (`INV-AUT-01` to `INV-AUT-10`) are proved by at
  least one test (17 test functions in `test_execution_authority.py`, plus the route walk of
  `INV-IAM-08` in `test_iam.py`, none an expected failure); checked by `test_registry.py`.
- **SC-002**: All 39 required mutants of the context and the one of INV-ARC-03 are killed, as an
  unprivileged user as in CI; checked by `python mutation/run_kill_list.py --context authority`.
- **SC-003**: GAP-31 (medium), GAP-32 (high), GAP-33 (critical), GAP-34 to GAP-36 (low) are closed
  with regression tests and required mutants; no gap of the context is open and none is encoded as
  a strict expected failure.
- **SC-004**: Ordinary chat is the same: every other test of the invariant suite and the Core unit
  tests pass unchanged, and a plain chat turn runs the same number of SQL statements before and
  after (measured, [quickstart.md](quickstart.md)).
- **SC-005**: The change adds no table, column, status, route, process, queue or dependency (`git
  diff --stat` shows `apps/core`, the tests, the specs and the constitution, and under `packages/`
  only one paragraph of `packages/platform/SECURITY.md`, no code and no lockfile); the only
  behaviour a client can see is a 422 for a reserved Run metadata key.
- **SC-006**: Each of the eight deliverables of the request is answered, with source references
  and a reproducible command, in [research.md](research.md); each existing control is classified
  as verified or verified with its proof added, and each gap as fixed.
- **SC-007**: No person, credential or exploit recipe appears in any document of this context
  (checklist CHK016).

## Assumptions

- The Assistant's declaration is the authority for what a model may call, as the dispatcher says
  ([research.md](research.md), rows 8 and 12); no per-Run or per-key override exists or was added.
- The reserved keys have no client user: the SDK, its examples and the repository never write them
  ([research.md](research.md), section 7).
- Severity follows the constitution's scale; the reach of GAP-33 depends on the models an operator
  serves through the vLLM and Ollama workers.
- The suite's database is SQLite; the checks of this context read no row and take no lock, so the
  proofs do not depend on the engine (unlike [014](../014-agent-harness/spec.md), M6).
- Other bounded contexts reach this one through the Assistant's declaration, the Run service and the
  dispatcher: [002-identity-access](../002-identity-access/spec.md) (the key, the privilege levels
  and the foreign-id rule), [003-conversation](../003-conversation/spec.md) (the scratchpad, the
  reserved message metadata), [004-agent-configuration](../004-agent-configuration/spec.md) (the
  declaration and the vector stores of an Assistant), [005-run-execution](../005-run-execution/spec.md)
  (the Run's metadata and owner), [006-execution-ledger](../006-execution-ledger/spec.md)
  (delegation links and lineage), [007-inference-accounting](../007-inference-accounting/spec.md)
  (the destination of a model call), [008-knowledge](../008-knowledge/spec.md) (stores and search),
  [009-tool-integration](../009-tool-integration/spec.md) (the dispatcher, MCP, the outbound policy),
  [012-client-sdk](../012-client-sdk/spec.md) (the SDK sends no reserved key),
  [013-execution-sandbox](../013-execution-sandbox/spec.md) (the ticket signer, the sandbox
  admission) and [014-agent-harness](../014-agent-harness/spec.md) (consumes the decision).
