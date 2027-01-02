# Feature Specification: Run execution

**Feature Branch**: `005-run-execution`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature). Extended on
2026-12-26 from `dev` at e0e16e4.

**Input**: The Run execution bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Run execution owns runs: the admission of an assistant's work on a thread, its status lifecycle,
its tool-call actions and its retention. It takes the owner and the erasure fence from Identity
and access ([002](../002-identity-access/spec.md)), threads from Conversation
([003](../003-conversation/spec.md)) and assistants from Agent configuration
([004](../004-agent-configuration/spec.md)); it publishes the run status language that the
execution ledger ([006](../006-execution-ledger/spec.md)), accounting
([007](../007-inference-accounting/spec.md)) and the SDK ([012](../012-client-sdk/spec.md))
follow. Its rules are the invariants `INV-RUN-01` to `INV-RUN-26`, and the process invariants
`PI-01`, `PI-12`, `PI-13`, `PI-17` and `PI-19` in [contracts/invariants.md](contracts/invariants.md),
proved by tests in `tests/invariants/test_runs.py`, for INV-RUN-08
`tests/invariants/test_prompt_cache.py`, for INV-RUN-09 and PI-13
`tests/invariants/test_run_completion.py`, for INV-RUN-10, INV-RUN-11 and PI-13 on every worker
`tests/invariants/test_coding_reply_ends.py`, for INV-RUN-12
`tests/invariants/test_coding_agent.py`, for INV-RUN-24 `tests/invariants/test_evidence_retention.py`,
for INV-RUN-25 `tests/invariants/test_native_tool_calls.py` and `test_coding_reply_ends.py`,
for INV-RUN-26 `tests/invariants/test_deepseek_provider.py`,
for INV-RUN-17 also `tests/invariants/test_inference_docs.py`,
for PI-17 `tests/invariants/test_tool_history.py` and for PI-19
`tests/invariants/test_coding_condensation.py`, where the open gap `GAP-53` is a strict expected
failure.

**Updated 2026-12-26**: the passages marked "from dev at e0e16e4" were reverse engineered from `dev`
at e0e16e4 (the model of a queued run, a run's own settings, a client's tool call, deep research,
failure codes and the buffered reply, the event stream and the lists: stories 11 and 12, FR-018 to
FR-026). The same pass found behaviour that breaks these requirements or a rule. The proposed
GAP-160 to GAP-169 are catalogued and closed since; the tasks are in [tasks.md](tasks.md), Phase 25.

**Updated 2026-12-30**: what the log may hold of a run (story 10, FR-016) covers the names of a run's files
and the lines of libraries as well (INV-RUN-11 restated, GAP-251 closed), against `dev` at 4607329a. A call of
the client's own function has one answer (story 11, FR-029: INV-RUN-23 is new, GAP-257 closed), and a run on
Kimi is served what its earlier calls were sent (story 8, FR-013: INV-RUN-08 restated, GAP-175 closed).

**Updated 2026-12-31**: a deleted conversation is gone from the records of its runs too (story 13, FR-030:
INV-RUN-24 is new, GAP-260 closed), and a run goes a year after it was made (FR-014 of
[006](../006-execution-ledger/spec.md)).

**Updated 2027-01-01**: a call that a model writes into its text in the form of its own family is a call
(story 9, scenarios 9 to 13, FR-031: INV-RUN-25 is new, GAP-268 closed). And a run is served by DeepSeek's
own API on its caller's key (story 14, FR-032: INV-RUN-26 is new, GAP-269 closed). A reply of a managed
model that reaches its limit ends its run as every other (FR-025: INV-RUN-17 restated, GAP-274 closed), and
a reply that a cancel cut ends as a cancelled one on every worker (FR-027: INV-RUN-21 restated, GAP-275 closed).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One run at a time, on my own thread and assistant (Priority: P1)

A tenant starts a run of an assistant on a thread. The run is admitted only on the tenant's own
thread, with an assistant the tenant owns or was shared, never for an account under erasure, and
never while another run on the thread is still active; a finished run that is set back to an
active status is held to the same rule. The server assigns the run's id, owner, status and clock
and resolves the model once.

**Why this priority**: admission is the gate to compute, tools and provider credentials; a
wrong admission spends another tenant's resources or races a second run on one conversation.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "non_terminal or
does_not_block or resume or admission or server_assigned or effective_model"`.

**Acceptance Scenarios**:

1. **Given** a thread with a non-terminal run, **When** a second run is requested, **Then** it
   answers 409 and the thread keeps one run; **Given** only finished runs, **Then** the next run
   is admitted as `queued` and blocks the thread in turn; **Given** a finished run (completed,
   failed or expired) and another run of its thread that is active, **When** the finished run is
   set back to an active status, **Then** it answers 409 and stays finished, whereas it resumes
   when the thread's other runs are finished or belong to another thread (INV-RUN-01).
2. **Given** B's thread, or an assistant A neither owns nor was shared, **When** A requests a run
   with it, **Then** admission answers 404, as it does for a thread or an assistant that does not
   exist, and stores nothing (A is told 403 only when A is a participant of the thread, who can
   see it but may not run in it); an assistant shared with A is admitted; a soft-deleted
   assistant, or a protected one without its owner's protected key (the create route reads the
   kind of key from the authenticated key), answers 404 (INV-RUN-02, INV-IAM-08).
3. **Given** a run request carrying its own id, owner, status, timestamps or deadline
   (`expires_at`), **When** it is admitted, **Then** the server's values are stored instead
   (INV-RUN-02).
4. **Given** an assistant model `"  model-a  "`, **When** a run inherits it, **Then** the run's
   model is `model-a`; **Given** an explicit override, **Then** the override is used; **Given**
   a blank override or a blank assistant model, **Then** admission answers 422 and stores
   nothing (INV-RUN-03).
5. **Given** an account under erasure, **When** it requests a run, **Then** admission refuses it
   before any other check (PI-01).
6. (from dev at e0e16e4) **Given** a `queued` run, **When** its first inference request names another
   model, **Then** the run takes that model, but a research worker's run is never moved into, out of
   or within the managed routes (409); **Given** a run that has left `queued`, **When** a request
   names another model, **Then** 409 (FR-018).
7. (from dev at e0e16e4) **Given** a run that one inference request is executing, or a run that has
   ended, **When** another inference request asks for it, **Then** it is refused before a model is
   called (FR-019). Outside Agent Mode this holds since 2026-12-26 (T067, T074; GAP-161 closed).
8. (from dev at e0e16e4) **Given** an explicit reasoning effort that the run's model does not
   support, **When** the run is requested, **Then** admission answers 422; **Given** an Assistant's
   default that it does not support, **Then** the run records none (FR-020).
9. (2026-12-29) **Given** an Assistant with a `temperature` of 0.4, **When** its run is on a managed
   model that takes it, **Then** the run records 0.4 and its model calls carry it; **When** the model
   sets its own, **Then** the run records none and no call carries one (FR-020).

---

### User Story 2 - A run's state tells the truth (Priority: P1)

Operators, the ledger and the SDK read a run's status and timestamps. A run carries exactly the
timestamp of its current terminal status and none while active, a finished run cannot be
cancelled, and a cancelled run stays cancelled.

**Why this priority**: reconciliation, billing and clients all decide from this state.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "timestamps or
status_change or contradict or cannot_be_cancelled or irreversible"`, and for scenario 5
`python -m pytest test_error_text.py -k "provider_stream or engine or cannot_be_stored or
turn_limit or planned_for_the_caller"`. For the engine that a cancel overtakes in scenario 1:
`python -m pytest test_agent_harness.py test_run_record_locks.py -k "its_own_write or
failure_that_waited"`.

**Acceptance Scenarios**:

1. **Given** an in-progress run, **When** it fails, completes, resumes, expires or is cancelled,
   **Then** it carries only the matching terminal timestamp (none while active, none for
   `expired`), whatever terminal status it came from, and its deadline (`expires_at`) is not
   touched; **When** the status it already has is written again, **Then** its timestamp is left
   as it was; **When** it completes, is cancelled or expires, or leaves a terminal status,
   **Then** it carries no failure text (`last_error`, `incomplete_details`), while a run that
   fails keeps the text the engine wrote just before, and a change between two active statuses
   leaves the text alone; **When** its engine reports a failure after the run was cancelled,
   **Then** the report is refused and the run carries none (INV-RUN-04; GAP-76 closed
   2026-12-22).
2. **Given** an in-progress run, **When** a field patch carries `completed_at` or `failed_at`,
   **Then** the patch is refused whole (422) and the run does not claim a terminal status
   (INV-RUN-04; GAP-13 closed 2026-12-12).
3. **Given** a completed, failed, cancelled or expired run, **When** its owner cancels it,
   **Then** the call answers 400 and the status is unchanged (INV-RUN-05).
4. **Given** a cancelled run, **When** anything moves it to another status, **Then** the call
   answers 409; writing the `cancelled` status again is idempotent, whereas the cancel route
   answers 400 for it, as the previous scenario says (INV-RUN-05).
5. **Given** a run whose provider stream or engine fails with an exception that carries a
   database address and a credential, **When** the engine fails the run, **Then** its
   `last_error` and the error frame of its stream hold fixed words (or the words of a failure
   that the product raised for the caller) and nothing of the exception, the exception is in the
   server log with the run id, and the run is `failed` even if the reason cannot be stored.
   A run that is out of turns fails in the same way, with its own fixed words (`Maximum
   conversation turns exceeded`, and the limit and the size of the last tool batch in
   `incomplete_details`), and the stream still ends with its error frame when the `failed`
   transition itself is refused (INV-ARC-03; GAP-18 closed 2026-12-12, proved in
   `test_error_text.py` for each of the three places where the engine fails a run: a failed
   provider stream, the guard around the conversation and the turn limit). A run's turns are counted
   over all the calls that continue it, in ordinary chat as in Agent Mode, and the run as it is read
   shows the count (INV-RUN-20, since 2026-12-27).
6. (from dev at e0e16e4) **Given** a run that fails while its client asked for a buffered reply
   (`stream: false`), **Then** the answer carries the fixed words and the reason code that the
   stream's error frame would carry (FR-025). Met since 2026-12-26 (GAP-164).
7. (from dev at e0e16e4) **Given** a refused credit admission, **Then** the error frame carries
   `insufficient_credit`; **Given** a reply that its limit of output tokens cut off before a word of an
   answer or in the middle of a call, or a request over the context window, **Then**
   `output_limit_exceeded` or `context_window_exceeded`; **Given** a reply that its limit cut off in its
   words, **Then** the run is completed with them, whoever serves the model (FR-025; GAP-274, closed 2027-01-01).

---

### User Story 3 - Only the owner touches a run, and only its lifecycle (Priority: P2)

The run owner reads, patches and cancels the run, and the lists of runs hold only the caller's
own. A patch changes only lifecycle fields; usage comes only from the usage attempt ledger; only
an administrator sets a status through the API.

**Why this priority**: a writable owner, model or usage column would let a tenant rewrite
billing evidence or hijack a run.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k "only_the_owner
or lifecycle_fields or administrator or run_list or run_route"`.

**Acceptance Scenarios**:

1. **Given** A's run, **When** stranger S reads, patches (even with a body that holds no
   writable field), updates, cancels or watches (the event stream) it, **Then** each call is
   refused with the answer for a run that does not exist (404, the same words), on the service
   and on every route, and nothing changes (INV-RUN-06, INV-IAM-08).
2. **Given** A's run, **When** A patches `usage`, **Then** the call answers 422; **When** A
   patches owner, status, model, assistant or thread along with `current_turn` and
   `meta_data`, **Then** only the lifecycle fields change (INV-RUN-06).
3. **Given** a non-administrator, **When** they set a run's status through the API, **Then** the
   call answers 403; an administrator may (INV-RUN-07).
4. **Given** A's runs on two threads, an assistant shared with S and a run of S's own on it,
   **When** A or S lists runs (all, by thread, by status or by assistant), **Then** each list
   holds only the caller's own runs, and a pagination cursor taken from another user's run is as
   unknown as a made-up one (INV-RUN-06).
5. (from dev at e0e16e4) **Given** A's run that waits for a client's tool, **When** A reads
   `GET /v1/runs/{run_id}/events`, **Then** each pending call is sent as an `action_required` event
   and the stream ends; **Given** a run that has ended, **Then** the stream says so and ends
   (FR-026). Met since 2026-12-26 (INV-RUN-16).
6. (from dev at e0e16e4) **Given** A's runs, **When** A lists them (`GET /v1/runs`,
   `/v1/threads/{thread_id}/runs`, `/v1/assistants/{assistant_id}/runs`), **Then** at most 100 come
   (20 by default) with `has_more`, oldest first (the assistant's list: newest first). Only the
   assistant's list takes a cursor (`after`) at e0e16e4: T078.

---

### User Story 4 - Housekeeping never destroys evidence (Priority: P2)

A daemon purges expired runs, and `queued` or `pending_action` runs created more than a day
ago. It never deletes a run that the execution ledger, an evidence retention hold or a
delegation still depends on, whichever pass picks it.

**Why this priority**: deleting a run that roots an epoch or parents a delegation breaks the
audit trail that billing disputes and incident reviews rely on.

**Independent Test**: `cd tests/invariants && python -m pytest test_runs.py -k purge`.

**Acceptance Scenarios**:

1. **Given** an expired run that owns or roots an epoch, originates an execution event, is under
   a retention hold or parents a delegation, **When** the purge runs, **Then** the run survives
   (PI-12).

---

### User Story 5 - A turn with nothing to say does not finish the run (Priority: P2)

A model can stop after thinking, or stream nothing at all. The user then has nothing to read and
no tool is waiting to run. Such a turn is not a reply: it saves nothing to the thread or its
history and it completes no run. The engine asks the model once more, and when the second turn
is empty too the run fails in fixed words. A turn that gave a reply or a tool call is saved and
ends as it always did.

**Why this priority**: a run that says `completed` without an answer is a misleading success.
The client shows an empty reply, the stub in the thread's history is repeated in every later
prompt, and the ledger and the billing count a finished run.

**Independent Test**: `cd tests/invariants && python -m pytest test_run_completion.py`.

**Acceptance Scenarios**:

1. **Given** a turn of reasoning only, a stream with nothing in it, a reply of white space or a
   plan with no answer and no tool call, **When** a worker of the engine ends
   its stream, **Then** nothing is saved to the thread or its history, the run's status is not
   written and no `complete` frame is sent (PI-13; Ergo's worker since GAP-91 and the last seven since
   GAP-93, both closed 2026-12-23).
2. **Given** a turn with a reply, or with a tool call and no text, **Then** it is saved and ends
   the run, or hands the call to its tool, exactly as it did before (PI-13).
3. **Given** an empty turn, **When** the engine sees it, **Then** it asks the model once more;
   **Given** the second turn answers, **Then** the run completes with that answer; **Given** the
   second turn is empty too, or the empty one was the last that the run had, **Then** the run is `failed`, its
   `last_error` and the error frame of its stream hold the fixed words (`EMPTY_REPLY`), and it is never `completed`
   (PI-13; GAP-19 closed 2026-12-13).
4. **Given** an empty turn after a tool round, **Then** it earns a second try of its own;
   **Given** two empty turns in a row after a tool round, **Then** the run fails (PI-13).
5. **Given** a research role, **Then** the research branch of the engine judges its output and
   the worker does not flag it (PI-13).
6. **Given** a model server that cannot be reached, that answers with an error, that sends one in its
   stream or that breaks the connection off, or a provider's key that is missing, **When** any worker of
   the engine calls it for a run, **Then** the run is `failed` in fixed words with a reason code, its
   client gets one error frame, and nothing of what the server said is saved as a reply or sent
   (INV-RUN-10; GAP-93 closed 2026-12-23).

### User Story 6 - A model sees every tool call and result of its run (Priority: P2)

Most workers hand the provider a list of messages and the provider's own template prints the tool
calls and results. The vLLM worker, and the local source of the OpenAI-compatible route
([016](../016-coding-agent/spec.md)), write the prompt as text themselves, through one template per
model family. Every tool exchange of the run must reach the model in that text: each call in its
assistant turn, as the `<fc>` block that Core's system prompt asks a model to write, and each result
in a user turn that names its tool. A model that writes two calls back to back makes two calls.

**Why this priority**: a model that cannot see what it called, or what came back, calls again or
answers without the result; the run spends turns and gives a wrong answer with no error to show.

**Independent Test**: `cd tests/invariants && python -m pytest test_tool_history.py`.

**Acceptance Scenarios**:

1. **Given** a run whose history holds a tool call and its result, **When** the vLLM worker writes
   the prompt for any of the model families it serves, **Then** the call is in its assistant turn as
   an `<fc>` block, never an empty turn, and the result is in a user turn that names its tool, never
   dropped by a template that knows no `tool` role (PI-17; GAP-46 closed 2026-12-18).
2. **Given** a client's tool exchange on the route's local source, **Then** the model sees the call,
   never `null`, and its result (PI-17).
3. **Given** a model that writes two calls with nothing between them, **When** the engine reads the
   stream, **Then** each call gets a block of its own and both run (PI-17; GAP-47 closed
   2026-12-18).
4. **Given** a history with a tool call and its result, **When** it is sent to a model that Ollama
   serves (the Run path's Ollama worker or the route's local source), **Then** Ollama's chat API
   receives the call with its arguments as the JSON object they encode and the result named after
   its tool, and a call whose arguments encode no object is never sent (PI-17; GAP-51 closed
   2026-12-19).

### User Story 7 - A long run keeps its task and whole tool exchanges in view (Priority: P2)

A run whose history no longer fits its model's window still sends the model what it was asked to
do (the thread's first user message), the request of the run and whole tool exchanges, the newest
one among them, within the window. A run that declares the coding tool gets this from the
condensation of [016](../016-coding-agent/spec.md) (masking, a summary, then whole exchanges left
out); every other run is still cut by the legacy truncation, which does not keep it (GAP-53, open).

**Why this priority**: a run that loses its task works on the wrong problem, and a context that
cuts through a tool exchange is refused by the provider; both happen in exactly the long runs that
cost the most.

**Independent Test**: `cd tests/invariants && python -m pytest test_coding_condensation.py`: the
coding runs' proofs pass, and the ordinary run's proof is a strict expected failure until GAP-53 is
closed.

**Acceptance Scenarios**:

1. **Given** a coding run whose history passes its budget, **When** the engine builds a context,
   **Then** the context starts with the system message and the task, holds the run's request and
   only whole exchanges, the newest one among them, and fits the model's window (PI-19 through
   INV-COD-12 of [016](../016-coding-agent/spec.md)).
2. **Given** an ordinary run whose history passes its truncation threshold, **When** the engine
   builds a context, **Then** the same holds (PI-19). Today it does not: the legacy truncation
   leaves out the oldest messages first, the task among them, counts message text only and may cut
   through an exchange (GAP-53, open, a strict expected failure, until the maintainers decide
   whether ordinary runs adopt the condensation, 016 research M11).

### User Story 8 - A run goes on from what its model has already read (Priority: P2)

A model keeps nothing between two calls: every call of a run sends the whole conversation again, and
every message of a chat is a run of its own. Some hosts keep what they computed for the beginning of a
prompt and charge a small part of its price the next time, but only for a prompt that begins as an
earlier one did. So what a run sends grows at its end: nothing that the call before was sent is changed,
moved or taken back until the history has to be cut, and on such a host the cuts lie far apart. Why it
matters, which managed models it helps and what still begins anew is in
[prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md) of 007.

**Why this priority**: a run of a hundred calls sends its first tool result ninety-nine times. One word
that changes at the beginning, a clock for example, costs the full price of every call; no answer is
wrong because of it, so nobody notices without a test.

**Independent Test**: `cd tests/invariants && python -m pytest test_prompt_cache.py -k "run or clock or
cut or long_history"`, and for a coding run `python -m pytest test_coding_model_calls.py -k
"begins_with_all or later_run"`.

**Acceptance Scenarios**:

1. **Given** a chat on a managed model whose host may serve a prompt again, **When** its owner sends
   three messages within one hour, **Then** each request begins with the whole of the one before it
   (INV-RUN-08; GAP-87 closed 2026-12-23).
2. **Given** a run whose tools are answered by its client, **When** it is taken up again after a short
   wait, **Then** it goes on from its last call and is told the same time; **When** the wait was an hour
   or more, **Then** it is told the present, at every call from then on (INV-RUN-08).
3. **Given** a model whose host is known to serve nothing again, or a model of another provider or of the
   deployment itself, **Then** its runs are told the time to the second, the same at all their calls, and
   their history is cut to fit, as before (INV-RUN-08).
4. **Given** a history that no longer fits, on a host that may serve a prompt again, **When** the run goes
   on, **Then** the context begins at the same message until a quarter of the budget has been added
   again; the run's request and its newest tool exchange stay whenever a cut to fit would have kept them,
   and no tool result comes first without its call (INV-RUN-08).
5. **Given** a coding run past the middle of its steps, **Then** each of its calls is sent all that the
   one before it was sent, the line of steps left included
   (INV-COD-38 of [016](../016-coding-agent/spec.md)).

### User Story 9 - A model is asked for its calls in the form that is read (Priority: P2)

Models take tools in two ways. Some hosts take the tools as data and give a call back as data; every
managed model's does, and its worker never looks for a call in the text of a reply. For the others Core
says in the system message how to write a call as text, in `<fc>` tags, with a plan and a decision record
in tags of their own, and its worker reads them out of the text. A model that is told the second and
served by a worker of the first kind does what it was told and has thereby given its last answer: the
run is completed, and nothing was done.

**Why this priority**: a run that says `completed` after a step that was never taken is a misleading
success, as in story 5, and a task handed to an agent ends there. The model did as it was told, so
nothing in its answers or its price points at the fault.

**Independent Test**: `cd tests/invariants && python -m pytest test_run_completion.py -k "told or
as_text or text_protocol"`, and for the forms of the model families `python -m pytest
test_native_tool_calls.py`.

**Acceptance Scenarios**:

1. **Given** any managed model, **When** a run of it is a chat, an agent's, a research supervisor's or
   worker's or an engineer's, with or without decision records, **Then** no request of the run holds an
   instruction of the text protocol or one of its tags, and the tools are there as data (INV-RUN-09;
   GAP-91 closed 2026-12-23).
2. **Given** a coding task on any managed model that calls its tools in the way that it is told, **Then**
   its first call is carried out (INV-RUN-09).
3. **Given** the same coding task on each managed family, **Then** all of them are told the same, but for
   the owner's mark and the clock that a prompt cache needs (INV-RUN-09, INV-RUN-08, INV-INF-18 in
   [007](../007-inference-accounting/spec.md)).
4. **Given** a research role on a managed model that made no progress, **Then** it is asked for its next
   call as data (INV-RUN-09).
5. **Given** a worker that reads calls from its model's text, **Then** the model is told how to write one,
   as before (INV-RUN-09).
6. **Given** a worker that offers its tools to the provider as data, **When** the provider sends a call as
   data, **Then** the call is carried out, and a call that the model wrote into its text is too where none
   came as data (INV-RUN-09; GAP-117 closed 2026-12-23).
7. **Given** a worker that reads calls from its model's text, **When** the model's reply is a JSON object,
   or prose that begins with a brace, with reasoning before it or without, **Then** the reply reaches the
   client and the thread as written and the run is completed (INV-RUN-22; GAP-244 closed 2026-12-29).
8. **Given** the same worker, **When** the reply is a call written bare, an object with a name and
   arguments, **Then** it is carried out; one that cannot be read does not pass for the reply
   (INV-RUN-22).
9. **Given** a model of any family that Core serves and a server that leaves its calls in the text,
   **When** the model writes one or more calls in the form that it was trained to write, in pieces of any
   size, **Then** each is carried out once, with its values in the types that its function declares, and
   no sign of its markup reaches the client or the thread (INV-RUN-25; GAP-268 closed 2027-01-01).
10. **Given** a model that begins a call while it still thinks, **When** its makers' own reader takes such a
    call, **Then** it is carried out and the thoughts go on behind it; of any other family it is a thought
    (INV-RUN-25).
11. **Given** a reply that shows another family's form, names a mark, or holds its own family's form in
    code (fenced, indented or in `<pre>`, or between backticks), **Then** the reply reaches its reader as
    written and nothing is carried out; **Given** a call behind such a block or in a list, **Then** it is
    carried out (INV-RUN-25).
12. **Given** a call in such a form that breaks off or that nobody can read, **Then** nothing of it is carried
    out or shown, a coding run's model is asked again (FR-084 of [016](../016-coding-agent/spec.md)), and a
    client of the compatible route gets an error instead of half an answer (INV-RUN-25).
13. **Given** a server that sends a call as data and leaves its text in the reply, with or without the mark
    that ends it, **Then** the call is carried out once (INV-RUN-25).

### User Story 10 - What is said in a run is not in the log (Priority: P2)

Whoever runs a deployment reads Core's log to find out what failed. What people ask their assistants there,
what the models answer and what their tools do is not the operator's to read. So a line of the log names the
run, the model, the tool and how much there was of it, and not one word of the conversation.

**Why this priority**: a log is kept, copied and searched by people and programs that were never let into a
conversation, and long after its owner has deleted it.

**Independent Test**: `cd tests/invariants && python -m pytest test_coding_reply_ends.py -k log_holds`.

**Acceptance Scenarios**:

1. **Given** a run on any worker of the engine, **When** its model thinks, answers, writes a decision record
   or a call, also one that Core cannot read, **Then** no line of the log holds the task, a thought, a word of
   a reply, a call or a result, and the lines name the run (INV-RUN-11; GAP-122 closed 2026-12-23).
2. **Given** a chat, **Then** the same holds (INV-RUN-11).
3. **Given** the computer tool or the code interpreter, **Then** the log holds neither the commands and the code
   nor what they print, nor the ticket of the room, and still says that something failed and what the sandbox
   calls it (INV-RUN-11).
4. **Given** a model's server that refuses a request and quotes it, **Then** the log holds the status and the
   beginning of its answer, without the key, and no more (INV-RUN-11; T064).
5. **Given** a file of a run that could not be stored, **Then** the log says that an upload failed, in which
   session and what kind of failure it was, and neither what the file is called nor the failure's own words;
   the reader of the run is told which file is missing (INV-RUN-11; INV-SBX-15 of
   [013](../013-execution-sandbox/spec.md); GAP-251 closed 2026-12-30).
6. **Given** an operator who asks for more than the API's usual log (`LOG_LEVEL=DEBUG`), **Then** the level stays
   at INFO, since below it the libraries that carry requests write what they send and receive (INV-RUN-11;
   INV-ARC-12 of [001](../001-platform-baseline/spec.md)).

### User Story 11 - A call of the client's own tool is handed back (Priority: P2)

*From dev at e0e16e4.* A model may call a function that only the client can run: one that the
Assistant declares and that is not a platform tool. The engine records the call as an Action, hands it
to the client and ends the stream; the client runs it, stores the result and asks the same run to go
on.

**Why this priority**: it is how a run reaches the client's own systems. A call handed out twice runs
its side effect twice, and a call that stays without a result spoils the thread.

**Independent Test**: `cd tests/invariants && python -m pytest test_execution_authority.py -k
consumer_or_mcp` (INV-AUT-09 of [015](../015-execution-authority/spec.md): which calls are handed out
at all), `python -m pytest test_run_execution.py -k "answer or begun_again"` there (INV-RUN-23), and
`cd apps/core && python -m pytest tests/unit/test_tool_call_authority_gate.py`.

**Acceptance Scenarios**:

1. **Given** a run whose model calls a declared function of the client's, **When** the engine reads the
   call, **Then** one Action is recorded, one `tool_call_manifest` frame (run, Action, call, tool,
   arguments) is sent, the run is `action_required` and the stream ends (FR-021).
2. **Given** that run, **When** the client submits the result (`POST /v1/messages/tools`) and asks
   `POST /v1/completions` for the same run again, **Then** the run goes on with the result in view.
3. **Given** a run that waits for a result, **When** its owner cancels it or the purge removes it,
   **Then** the thread's next run is sent the call with fixed words for its result, never a call alone
   (FR-022). Not met at e0e16e4 without the coding tool: T068.
4. (since 2026-12-30) **Given** a call that has its answer, **When** a second program answers it with
   other words, claims it or reports another end of it, **Then** it gets 409 with fixed words and nothing
   changes; **When** the first program sends its answer once more, **Then** it gets the stored message
   back and the thread holds the answer once (FR-029).
5. (since 2026-12-30) **Given** a call that a program claimed and gave up without an answer, **When** a
   program claims it again, **Then** it may, and its answer counts (FR-029).

### User Story 12 - A research task is handed to workers and their findings are checked (Priority: P2)

*From dev at e0e16e4.* An Assistant with deep research runs as a supervisor: it plans, hands tasks to
research workers and writes an answer that cites what the workers read. Core creates the supervisor's
and the workers' Assistants, threads and runs itself, as the run's owner. What a research tree may
spend is FR-020 of [009](../009-tool-integration/spec.md).

**Why this priority**: a research tree is the most work that one request can start, and its answer
presents what it found as read.

**Independent Test**: `cd apps/core && python -m pytest tests/unit -k research`. No catalogued
invariant of this context covers the story.

**Acceptance Scenarios**:

1. **Given** a run of an Assistant with deep research, **When** it starts, **Then** a temporary
   supervisor Assistant of the run's owner, recorded in the ledger, executes it with the scratchpad and
   `delegate_research_task` alone (FR-023).
2. **Given** the supervisor calls `delegate_research_task`, **Then** a temporary worker Assistant,
   thread and run of the same owner are created, the delegation is in the ledger before the worker's
   first model call, the worker's output is relayed on the supervisor's stream and its report, or fixed
   words of its failure, is the result of the call (FR-023).
3. **Given** a tool phase that is closed (a budget of 009 FR-020, or 8 research turns of a supervisor
   or 12 of a worker), **Then** the role makes one synthesis call without tools (FR-024).
4. **Given** a synthesis, **Then** the run completes only when its report cites pages that were read; a
   first report that does not gets one correction call, a second fails the run, and so does a run that
   read no source (FR-024). Met on every worker since 2026-12-27 (INV-RUN-15, T073, T076).
5. **Given** the first run of a tree is cancelled, **Then** its workers stop at their next turn or
   tool call (FR-023).
6. **Given** the tool deadline passes while a delegation runs, **Then** the worker's run is cancelled,
   the delegate call still gets a result and the supervisor goes on to its report (FR-022, FR-024), also
   when the client reads slowly (INV-RUN-15). Met since 2026-12-27.

### User Story 13 - A deleted conversation is gone from the records of its runs (Priority: P1)

An owner deletes a conversation and expects that what was said in it is gone. A run holds more of it
than its messages do: the instructions and metadata it was given, the definitions of its tools, and what
each call was asked and answered. These go with the conversation. What stays is that a run took place,
which billing and the ledger point at.

**Why this priority**: whoever deletes a conversation wants it gone, and tool results often hold the most
private part of it.

**Independent Test**: `cd tests/invariants && python -m pytest test_evidence_retention.py -k
"conversation or killed_worker or still_at_work or last_sign or emptied"`.

**Acceptance Scenarios**:

1. **Given** a thread with runs that have ended, among them a research worker's or an explorer's, **When**
   the owner deletes the thread, **Then** these runs have no instructions, metadata, tool definitions or
   error left and their Actions neither arguments nor results, and each keeps its ids, model, status,
   times, counts and the names of its tools (FR-030, INV-RUN-24).
2. **Given** a run that is still at work, **When** its thread is deleted, **Then** the hourly pass empties
   it once it has ended, or a day after its last sign of life where it never told its end (FR-030).
3. **Given** a worker whose engine was killed, **When** the conversation it worked for is deleted,
   **Then** the worker's thread goes too; **When** the conversation is still there, **Then** the worker's
   run keeps what it holds (FR-030).
4. **Given** an open evidence hold on a run, **When** its thread is deleted, **Then** the run keeps all of
   it until the hold is released (FR-030; FR-015 of [006](../006-execution-ledger/spec.md)).
5. **Given** a client that writes the mark of an emptied run into a run's metadata, **Then** 422, and a
   run that names another owner's run in its metadata decides nothing about that run (FR-030).
6. **Given** a tool that was still at work as the conversation went, or a message that was being saved,
   **When** it is written, **Then** the next pass takes it out again; **When** a client writes to such a
   run, **Then** 409 (FR-030).

### User Story 14 - A run on DeepSeek's own API (Priority: P2)

An owner who has an account with DeepSeek runs their assistants on it, with their own key: for a chat, with
their own functions and Core's tools, and for a coding run. Nothing but the model's name differs from a run on
any other provider. The model thinks before it answers, as DeepSeek has it, or as the owner says.

**Why this priority**: DeepSeek's models were reachable only through other hosts, which decide themselves
which of them they keep.

**Independent Test**: `cd tests/invariants && python -m pytest test_deepseek_provider.py`. A stand-in takes the
place of DeepSeek's API and refuses what DeepSeek documents that it refuses. No live model is asked.

**Acceptance Scenarios**:

1. **Given** a registered key of DeepSeek, **When** its owner runs `deepseek-ai/deepseek-flash` or
   `deepseek-ai/deepseek-v4-pro`, **Then** reasoning, words and calls are streamed as the events that every
   provider's are, the calls are carried out by the same engine, and the run ends like any other (FR-032).
2. **Given** a thread whose earlier replies were written with functions, by this run or another, **When** the
   next request shows functions, **Then** each of these replies goes back with its reasoning, also after the
   history was read anew; one that has none kept (another model's, one without thinking) goes back with the
   least that the API takes (FR-032).
3. **Given** the same thread and another provider's model, or a request without functions, **Then** no
   reasoning is sent (FR-032).
4. **Given** an effort in the request, the run or the assistant, **Then** the model thinks as the first of them
   says, with `none` not at all; **Given** none, **Then** as DeepSeek has it think (FR-032; FR-025 of
   [007](../007-inference-accounting/spec.md)).
5. **Given** an account without credit, a provider that does not answer or is too busy, a reply that breaks off,
   or one that was withheld, **Then** the run fails in the fixed words for that case, and nothing that
   DeepSeek's server said is stored or shown (INV-RUN-10, FR-032).
6. **Given** a provider that says nothing yet, **When** the owner cancels the run, **Then** the call ends within a
   second and the stream with it (INV-RUN-26; GAP-269 closed 2027-01-01).
7. **Given** a name that DeepSeek took back (`deepseek-chat`, `deepseek-reasoner`) or never had, **Then** 422 with
   the names to choose from, before anything is written; **Given** a model that came out after this release,
   **Then** it is served under its own name (FR-032).
8. **Given** images in a thread, **Then** the model that reads images gets them, and a run on one that reads
   text only fails before the provider is asked, in words that name the other (FR-032).

### Edge Cases

- Two programs answer one call at the same moment, or one claims it while the other reports its end:
  an answer takes the lock of its owner's row and a write of a call's record the lock of the Action, so
  one is after the other and the later one is refused (`test_mysql_meetings.py`, on a MySQL server).
- Concurrent admissions on one thread: admission locks the user row, the erasure receipt, then
  the thread before reading active runs, and a status write that makes a run active locks the
  same three before the run. SQLite ignores these locks, so the two meet on a MySQL server, at each
  step of both, each beside itself, the other and the erasure of the account (`test_mysql_meetings.py`);
  a Core unit test pins the order of the locking statements and the session of the check.
- A finished run may re-enter an active status for a new execution attempt, which the ledger
  records as a new epoch (INV-LED-01 in [006](../006-execution-ledger/spec.md)), but not while
  another run of its thread is active: the write answers 409 as admission does (mutants M-RUN-39
  to M-RUN-42). Its old terminal timestamps and its failure text are cleared when it does
  resume (mutants M-RUN-08 and M-RUN-25 keep them and are killed). The engine's own turn start
  cannot reach this: `assert_execution_active` refuses a finished run before the turn begins, so
  the writes in question come from the administrator's status route and from a status write that
  arrives after its run has finished.
- A late provider thread that reports completion after cancellation must not revive the run
  (mutant M-RUN-10).
- A run stopped or cancelled while a managed model answers (its owner cancels it, or the client
  closes its stream, for example when a page is left) is cancelled at once; the model call in
  progress runs to its end, and its usage is recorded and settled against the run, which stays
  cancelled (INV-INF-14 in [007](../007-inference-accounting/spec.md), decided on 2026-12-18).
- A coding run that its owner streams with `keep_running` (016 T080) is the one exception to a
  closed stream's cancel: it goes on until it ends or its owner cancels it, and the owner follows
  its stream again with `GET /v1/runs/{run_id}/stream`; every other run is still cancelled when its
  stream closes (016: PI-21, INV-HRN-06 in [014](../014-agent-harness/spec.md)).
- Core stops while replies are being written, as at every release: those that do not end within four seconds are
  cancelled, their runs end as `cancelled`, and their threads take the next run (INV-RUN-12; GAP-132 closed
  2026-12-23). A process that is killed leaves its runs `in_progress`, and their owners can cancel them.
- A coding run that declares explorers (016 T081) may start explorers: runs of its own owner that
  the engine creates through its own entry point, bound to the run by the reserved metadata key
  `coding_explorer` (INV-AUT-03 in [015](../015-execution-authority/spec.md)), each streamed
  through `POST /v1/completions` like any run and cancelled when the explore call ends or the
  run's stream closes. The explore call's Action is the engine's alone: the run's pending list
  leaves it out and its owner's `PUT` or `DELETE` gets 409; another run's function named `explore`
  is unchanged (016: INV-COD-28).
- `expired` has no timestamp column; `expires_at` is the run's deadline, not a terminal
  timestamp, and no status change moves it.
- Foreign run ids answer 404, like missing ones, since GAP-10 of [002](../002-identity-access/spec.md)
  was closed on 2026-12-12; the inference route authenticates the caller before it looks the run up.
- The clock that a run's model is told is the run's start, so it can be up to an hour old when the run is
  taken up again, and a run that works for longer without a break is told its start until it ends. On a
  host that may serve a prompt again the model is told the hour and not the minute (`between 09:00 and
  10:00 UTC`), so an assistant there cannot say what the exact time is unless a tool tells it.
- The second try is a turn of the same run, in the same context (nothing was saved), so it counts
  against the turn limit, and a model that ends every turn empty costs two provider calls before
  its run fails. Every worker of the engine flags an empty turn since GAP-93 was closed (2026-12-23);
  before, only those that save what a model said (DeepSeek, Qwen, Ergo and the default worker) did.
  DeepSeek's own API (`deepseek-ai/`), whose chat-only path beside the engine could not be built, was not
  served from 2026-12-26 (T066, GAP-160) until a worker of the engine took its place (FR-032, 2027-01-01).
- DeepSeek keeps a silent connection open for up to ten minutes before a reply begins, and sends comments
  meanwhile. Core waits as long as its read timeout says, which these comments renew.
- A reply on DeepSeek's own API that reaches its limit of output tokens in the middle of a call ends its run
  with `output_limit_exceeded`; of a coding run the model is told so (INV-COD-39).
- A chat, like every run without the coding tool, still ends with a reply that its limit of output tokens
  cut off: its reader sees the piece and can ask for the rest. What a coding run does then is INV-COD-39 of
  [016](../016-coding-agent/spec.md).

- Every run counts its turns over all the calls that continue it: the limit (200; a research worker's:
  its Assistant's `max_turns`) bounds the run, so a run that is resumed after a client's tool result goes
  on from its count, not from a new budget (INV-RUN-20, since 2026-12-27; `dev` at e0e16e4 counted per
  request outside Agent Mode).
- (from dev at e0e16e4) The base workers whose files are named `DEPRECATED_` still serve their models
  (Llama on Together and Hyperbolic, every Ollama model, ServiceNow's). Every rule here holds for them.
- The temporary supervisor Assistant of a research run is removed when the run has ended, a worker's
  Assistant when the worker's run has; the worker's thread, and an Assistant that a run which ended
  away from its engine left, are removed by the thread purge 24 hours later (FR-023, INV-RUN-19), or when
  the conversation is deleted, whichever is first (FR-030). All of
  them belong to the run's owner, so the erasure of the account takes them
  ([002](../002-identity-access/spec.md); the erasure path was not examined for this pass).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (one active run): A thread MUST have at most one non-terminal run, whether a run is
  admitted or a finished run is set back to an active status, and a finished run MUST NOT block
  the next. Invariant: INV-RUN-01.
- **FR-002** (admission authority): A run MUST be admitted only on a thread the caller owns with
  an assistant the caller owns or was shared (a protected one only with its owner's protected
  key), and its id, owner, status, clock and deadline MUST be assigned by the server. A request
  MUST NOT need any of them, and one that carries them, as older clients do, MUST NOT have a say
  in them. Invariant: INV-RUN-02.
- **FR-003** (model): The effective model MUST be resolved once at admission (explicit override,
  else the assistant's model), trimmed, and never blank; only FR-018 may replace it. Invariant:
  INV-RUN-03.
- **FR-004** (status and timestamps): A run MUST carry exactly the timestamp of its current
  terminal status and none while active; only a status transition writes a terminal timestamp,
  and a field patch that carries one is refused. Writing the status a run already has MUST leave
  its timestamp as it was, and no status change moves the deadline (`expires_at`). The failure
  text (`last_error`, `incomplete_details`) MUST survive a failure and a change between two
  active statuses, and MUST be cleared when a run completes, is cancelled or expires, or leaves
  a terminal status. Once a run is cancelled its engine MUST NOT write a field of it, the failure
  text above all: what it would report is the cancel. The text that the engine stores in
  `last_error` is a fixed message or words written for the caller (cut to the 256 characters of
  the column), never the text of an exception, and the `failed` transition MUST NOT depend on
  writing it (INV-ARC-03, GAP-18).
  Invariant: INV-RUN-04 (enforced since 2026-12-12; was partial: GAP-13; GAP-76 closed
  2026-12-22).
- **FR-005** (cancellation): The owner's cancellation MUST refuse a finished run, and
  cancellation MUST be irreversible: no status write moves a cancelled run to another status. The
  status write itself (the administrator's route, the engine) is a trusted path that moves a
  finished run to any status, `cancelled` included. Invariant: INV-RUN-05.
- **FR-006** (owner and fields): Only the owner MUST read (a run or a list of runs), patch or
  cancel a run, through the service and through every route; only lifecycle fields MUST be
  writable and usage MUST be read-only. Invariant: INV-RUN-06.
- **FR-007** (status authority): Only an administrator MUST set a run's status through the API.
  Invariant: INV-RUN-07.
- **FR-008** (quarantine first): Run admission MUST take the account quarantine fence before any
  other check (lock order user, receipt, thread). Invariant: PI-01.
- **FR-009** (evidence-preserving purge): Retention purge MUST NOT delete a run that owns or roots
  an execution epoch, originates an execution event, is under an evidence retention hold or
  parents a delegation, in any of the daemon's passes. Invariant: PI-12.
- **FR-010** (a turn with nothing to say finishes nothing): A model turn that ends with no reply
  and no tool call MUST complete no run and leave nothing in the thread or its history, whichever of the
  engine's workers read it. The engine MUST
  ask the model once more, a second empty turn in a row MUST fail the run in fixed words, and a
  turn that gave something MUST earn the next empty one its own second try. In a coding run an empty
  turn shares that try with every other reply that is of no use (FR-065 of
  [016](../016-coding-agent/spec.md)). A reply is text that
  a reader can read: reasoning, a plan and white space are not one. The output of a research
  role is judged by the research branch of the engine. Invariant: PI-13.
- **FR-011** (every tool exchange reaches the model): A prompt that Core writes as text itself
  MUST carry each tool call in its assistant turn, as Core's `<fc>` block, and each result in a
  user turn that names its tool, for every model family; while a model writes its calls, the end
  of each call MUST close its block. Invariant: PI-17.
- **FR-012** (a long run keeps its task): Every context that a run sends its model MUST keep the
  thread's first user message (the task) and the run's own request in full and hold only whole
  tool exchanges, the newest one among them, within the model's window. A coding run meets it by
  the condensation of [016](../016-coding-agent/spec.md); an ordinary run does not yet (GAP-53).
  Invariant: PI-19 (partial).
- **FR-013** (a context grows at its end): Every call of a run MUST begin with all that the call before
  it was sent, until its history is cut or condensed. The time that the model is told MUST be one for all
  the calls of the run: when it began, or the present when it is taken up again an hour or more later.
  Where the model's host may serve the start of a prompt again (INV-INF-18 in
  [007](../007-inference-accounting/spec.md)) that time MUST name the hour alone, so that the next run of
  a chat goes on from this one, and a history that no longer fits MUST be cut by whole quarters of its
  budget, without leaving out what a cut to fit would have kept of the newest request and the newest tool
  exchange. What a request asks of such a host's cache MUST NOT leave the history out: it names no cache
  point, unless a deployment asks for one on Kimi (GAP-175, closed 2026-12-30). Invariant: INV-RUN-08.
- **FR-014** (calls are asked for in the form that is read): A worker that takes its model's calls as data
  alone MUST NOT tell the model to write a call, a plan or a decision record as text, whatever the role of
  the run and the settings of its Assistant, nor ask for one so when it asks again. A worker that reads
  them from the text MUST go on saying how they are written. Every managed model MUST be told the same of
  a coding task. A worker that offers its tools to the provider as data MUST take the calls that come as
  data. Invariant: INV-RUN-09.
- **FR-015** (a run whose model could not answer is no finished run): A run whose call to its model failed
  MUST NOT be completed, whichever of the engine's workers made the call and whoever serves the model. The
  worker MUST raise the failure and the engine alone MUST decide how the run ends: in fixed words, with a
  reason code and one error frame, after a coding run has asked again where that may help (FR-065 of
  [016](../016-coding-agent/spec.md)). Nothing that a server or a connection said of the failure may be
  stored as the model's reply or sent to a client. Before a worker saves anything of a turn it MUST ask the
  engine what the turn was. An Ollama server that sends nothing for the read timeout
  (`OLLAMA_READ_TIMEOUT_SECONDS`, 600 by default) has failed the call, and the Run says so. Invariant:
  INV-RUN-10.
- **FR-016** (what is said in a run is not in the log): No line of Core's log may hold what a run's model is
  sent or what it says, thinks, decides or calls, also where Core cannot read that, nor the commands and the code
  that its tools run, what those print, what their files are called, or the ticket of their room, on whichever
  worker and whether the run is a chat or a coding task. No setting of an operator's may let through the lines
  that a library writes below INFO, which hold requests and answers. A line MUST name the run where it speaks of
  one, and MAY name the model, the tool, a file's id, sizes and what failed. The beginning of what a model's server says of its own failure MAY be written, without known
  secrets and without the key of the call; an error that Core raises MUST NOT carry it. Invariant: INV-RUN-11.
- **FR-017** (a stop in order leaves no run behind): When the API is asked to stop, every run whose reply is still being
  written MUST end before the process does, as after its owner's cancel, whether its client watches it or not. The
  time for it MUST be limited, and shorter than what a container is given. Invariant: INV-RUN-12.
- **FR-018** (the model of a queued run, from dev at e0e16e4): The first inference request of a run that
  is still `queued` MAY name another model, which the run then takes. A run that has left `queued` MUST
  keep its model (409), and a research worker's run MUST NOT be moved into, out of or within the managed
  routes. Usage MUST be recorded for the model that was called. INV-RUN-03 still says "once at
  admission" and needs restating (proposed). Proof: `apps/core/tests/unit/test_run_model_authority.py`.
- **FR-019** (one execution, from dev at e0e16e4): A run MUST be executed by one inference request at a
  time and never after it has ended: a second request, and a request for a completed, failed, cancelled
  or expired run, MUST be refused (409) before a model is called. The completions route takes a claim of
  the run under its row lock, renews it while the request executes and drops it at the end; the claim of
  a killed worker expires as the harness's lease does (INV-HRN-08 of
  [014](../014-agent-harness/spec.md)). A run that waits for its client may be asked again while the
  request that asked is still ending: that one waits for it. Invariant: INV-RUN-13 (since 2026-12-26,
  GAP-161 closed).
- **FR-020** (a run's own settings, from dev at e0e16e4): `instructions` that are not blank replace the
  Assistant's for the run (the research supervisor takes its own). An explicit reasoning effort MUST be
  one that the run's model supports (422), an inherited one that is not is dropped, and the effort of a
  call is the request's, else the run's, else the Assistant's, else the model's default
  ([004](../004-agent-configuration/spec.md), story 4). Every other setting of a run request MUST be
  applied to the run's model calls and tools, or refused with 422, and the run MUST record what its models
  are asked with: `temperature` (0 to 2) and `top_p` (0 to 1) replace the Assistant's for the run. On a
  managed model (since 2026-12-29) GPT-OSS and the Qwen models take both, from 0 to 1, the range that
  Amazon Bedrock documents, and a request above it is refused; Kimi and Ergo set their own, so a request
  that names either is refused. An Assistant's untouched 1 leaves a managed model its own default, its
  value above the model's range is held to it, and the run records what the calls send, none where they
  send none; `max_completion_tokens` caps the completion of each model call of
  the run and of its research workers; `tool_resources.file_search` names the vector stores that file
  search searches, `{}` none; `tool_choice` `auto`, `response_format` `text` or `auto` and
  `truncation_strategy` `auto` keep what Core does, and another value is refused, as is
  `max_prompt_tokens` and another tool resource. A value that the released SDKs send by themselves
  (`temperature` 1.0, `top_p` 1.0, `tool_choice` `none`, `max_completion_tokens` 1000,
  `max_prompt_tokens` 500) is read as not set; `parallel_tool_calls` is what Core does, `true`, whatever
  is sent. Invariant: INV-RUN-14 (met since 2026-12-27; on a managed model since 2026-12-29, GAP-243
  closed). The SDK of this repository no longer sends such values.
- **FR-021** (a client's tool call, from dev at e0e16e4): For a call of a client's function that the
  Assistant declares, the engine MUST record one Action, send one `tool_call_manifest` frame, set the run
  to `action_required` and end the stream. A call of a function that is not declared is answered with an
  error result and handed to nobody (INV-AUT-09 of [015](../015-execution-authority/spec.md)). A call
  that Core executes itself (an MCP server's) MUST NOT be offered as the client's pending action, and
  while Core runs it the client MUST NOT be able to submit its result or write its Action (INV-RUN-18,
  met since 2026-12-27).
- **FR-022** (every call is answered, from dev at e0e16e4): Every tool call that Core keeps in a thread
  MUST reach each later model call with a result: what the tool returned, or fixed words that say that
  none came (the run was cancelled or removed, or its time ran out). Invariant: PI-19 (only whole
  exchanges). Met since 2026-12-26 (GAP-162): the context builder answers each call directly after it,
  and a delegation that is stopped writes its result.
- **FR-023** (research delegation, from dev at e0e16e4): A deep research run MUST be executed by a
  temporary supervisor Assistant of the run's owner, recorded in the ledger before it acts, whose tools
  are the scratchpad and `delegate_research_task` alone. Each delegation MUST create a temporary worker
  Assistant, thread and run of the same owner, record the link to the parent run and its Action in the
  ledger before the worker's first model call, stream the worker through `POST /v1/completions` as the
  owner with the run's delegated model (a managed model only as the parent's own, and then never with a
  caller's provider key), relay the worker's output and give its report, or fixed words of its failure,
  as the result of the call. A cancel of the tree's first run MUST stop its workers at their next turn or
  tool call. The tree's budgets are FR-020 of [009](../009-tool-integration/spec.md). Once the runs of a
  worker's thread or of a temporary Assistant have ended, the thread purge removes it (24 hours later
  by default, `RESEARCH_LEFTOVER_RETENTION_HOURS`), unless an evidence retention hold names the tree
  or the owner used the thread; the runs, their actions and the ledger stay (INV-RUN-19, since
  2026-12-27) until the conversation is deleted (FR-030) or their period is over (FR-014 of
  [006](../006-execution-ledger/spec.md)).
- **FR-024** (research reports, from dev at e0e16e4): A research role MUST end with one synthesis call
  without tools when its tool phase closes (a budget of 009 FR-020, or 8 research turns of a supervisor,
  12 of a worker) and MUST complete only with a report that cites pages read successfully (the
  supervisor's: by any run of the tree; a worker's: by itself). A report without citations or with other
  addresses gets one correction call and then fails the run, as does a run that read no source. Progress
  commentary and text-protocol markup are no report. A research deadline closes research and never cancels
  the run: it bounds the wait for the next part of a model's reply or of a tool's work, not the time that
  the reader of the stream takes. On every worker the engine judges the report and alone stores it and
  completes the run; a worker that cannot run research (NVIDIA, ServiceNow, vLLM) refuses such a run in
  fixed words before a model is asked. Invariant: INV-RUN-15 (met since 2026-12-27; the managed GPT-OSS
  worker runs research with Core's own credential since T076). Proof: `apps/core/tests/unit/test_research_contract_v2.py`.
- **FR-025** (failure codes and the buffered reply, from dev at e0e16e4): The error frame of a failed
  run MUST carry a code when the failure is one of `insufficient_credit`, `output_limit_exceeded`,
  `context_window_exceeded` or `provider_config_error`, and the code MUST follow from what failed, not
  from words of a server's message. A client that asked for a buffered reply MUST get the same words and
  code. The run stores the words alone. The buffered reply meets it since 2026-12-26 (GAP-164); codes
  from typed causes only since 2026-12-27 (GAP-169, INV-RUN-17). A reply that reaches its limit of output tokens
  with words in it is no failure: the run MUST end with them, on every model (GAP-274, closed 2027-01-01).
- **FR-026** (events and lists, from dev at e0e16e4): `GET /v1/runs/{run_id}/events` MUST send the pending
  calls of a run that waits for its client once and end, and MUST end for a run that has ended
  (INV-RUN-16, met since 2026-12-26). The run lists MUST be owner-scoped (FR-006) and limited (1 to 100, 20 by default) with
  `has_more`, and a list that has more MUST take a cursor (INV-RUN-06; all three lists take `after`
  since 2026-12-27).
- **FR-027** (a cancelled reply ends well-formed): When a cancel cuts a reply, a streamed reply MUST
  end with a `status` frame `cancelled` and `[DONE]`, and a buffered reply MUST answer 409 with the
  code `run_cancelled`; a request whose own task is cancelled, as when its client leaves or the
  process stops, stays cancelled. This holds on every worker, also on one that keeps the words of the
  reply and is then refused the status that it writes: that refusal is no failure of the run. The
  provider's stream that the cancel cuts MUST be closed once, with no error left behind (INV-RUN-21;
  GAP-238 and GAP-240, found by a run of the whole stack on 2026-12-27, dev at 751d308 broke the stream
  off and logged the error; GAP-275, closed 2027-01-01).
- **FR-028** (a brace that opens a reply opens no call by itself): A reply that begins with a brace
  MUST reach the client and the thread as written, unless it is a call written bare: an object with a
  name and arguments, or a block with both keys that cannot be read. A long reply without arguments
  MUST be handed on before it is whole (INV-RUN-22; GAP-244, found in local DEV on 2026-12-29).
- **FR-029** (one answer to a call): A call of the client's own function MUST keep the answer that its
  thread got first: the same answer again MUST add nothing and get the stored message back, and another
  one MUST be refused with 409. Of a call that has its answer, or that is `completed`, an owner's write
  of its Action MUST only be able to say how it ended, once: a claim (`processing`), another end and
  another result are refused with 409, and the end said again changes nothing. A call that was given up
  without an answer can be claimed again. An answer MUST be stored with both names of its call, the
  Action's id and the id that the model gave it, whichever of them the client sent, and a call of another
  thread is none of this one's. A call that has its answer MUST NOT be among those that Core says wait for
  their client (`GET /v1/actions/pending/{run_id}`, the Run's events), whatever its Action says. What the
  engine writes about its own calls is not held to this.
  Invariant: INV-RUN-23 (GAP-257, closed 2026-12-30).
- **FR-030** (a deleted conversation leaves nothing in its runs): When a thread is gone, every run of it, and
  every run that the engine started for one of them, MUST lose its instructions, metadata, tool
  definitions, tool resources, pending calls and errors, and its Actions their arguments, results and
  decision texts. The ids, model, status, times, counts and the names of the tools MUST stay, with the time
  at which the run was emptied, which its owner reads in the run's metadata and no client writes. It MUST
  happen when the owner deletes the thread, for each run that has ended; a run still at work, and one whose
  thread went another way, MUST be emptied by a pass that looks every hour, at the latest a day after the
  run's last sign of life. A thread that only a killed engine left MUST go with it, and before the run is
  empty, since nothing leads to it afterwards. What the engine still writes into an emptied run, and a
  message that is stored after its thread went, MUST go with the next pass; a client's write to such a run,
  its fields, its metadata, a call or the answer to one, MUST be refused (409). An open evidence hold MUST
  keep all of it, and MUST be looked for while nobody can place one; one that is placed once the deletion
  has begun comes too late. A run that cannot be emptied now MUST stop neither the deletion nor the other runs.
  Invariant: INV-RUN-24 (GAP-260, closed 2026-12-31).
- **FR-031** (a call in the form of its model's family): Every worker that reads its model's text, and the
  compatible route, MUST read the calls that the model writes in the form of its own family: DeepSeek (three
  forms), Kimi (two), GPT-OSS, Qwen, GLM, Llama (three), Mistral (three), Nemotron, Apriel, Phi and Gemma. Which
  forms a reply may hold MUST follow from the name of the model that was asked, and MUST be every family's where
  that name says of none. A call MUST be handed on once, when it is whole, in Core's own form, and each value
  that its form writes without a type MUST get the type that the function's schema declares; one that does not fit
  stays as it was written, and the check of the arguments says so (INV-AUT-24). While a call comes its reader MUST
  be told that one is on its way, and nothing else of it. Text MUST stay text where it is no call: another family's
  form, a form in a block of code, a mark that the reply only names, a bare object that names no function that the
  model was shown. Once a form is confirmed by the first thing that only it has, whatever is wrong with it MUST
  make it a call that was lost: counted, not carried out and not shown. What is code follows Markdown: a block
  between fences or in `<pre>`, a line that is indented by four columns more than the text or the list item that
  it belongs to and does not go on with the words of the line before, and what stands between backticks in a line,
  each also inside a quotation. With one exception: behind words in such an indented line a form MUST be a call,
  unless the same block showed one before it, because some models call without a new line, also where their reply
  ends with an example of code. A call counts as a word of its line: each of several in indented lines MUST be
  made, and so MUST one that stands right behind another. A token that only ends a
  reply is left out at the very end of one, also where the reply names it there without backticks: nothing tells
  the two apart. A call that comes as data and in the text MUST be one call, also where its text lacks the mark
  that ends it. The reading MUST take a time that grows with the length of the text and no faster, whatever a
  model repeats. Where a family's form is read and which reader of its makers it follows MUST be known in one place
  of Core, and in no client, SDK or portal. The compiled reader and the one in Python MUST find the same.
  Invariant: INV-RUN-25 (GAP-268, closed 2027-01-01).
- **FR-032** (DeepSeek's own API): A model named `deepseek-ai/` and then DeepSeek's own name for it MUST be
  served by a worker of the engine, on the credential that FR-024 of [007](../007-inference-accounting/spec.md)
  names and no other, with the events, tools, limits and ends of every other run; a coding run too. What is
  known of its models (window, limit of output, images) MUST stand in one place, as DeepSeek documents it, and a
  name that this place does not know MUST be passed on. One that DeepSeek ended, or that cannot be one of its
  names, MUST be refused (422) in words that name the choices, before anything is written. A request that shows
  functions MUST bring back the reasoning of every earlier reply of the thread, whichever run it was of, because
  the API refuses it otherwise; where Core has none, one space stands in its place, which the API takes for text. The engine
  MUST keep that reasoning once for each turn, in the metadata of the turn's message, where its owner can read it
  and where it goes with the message; no client can write it there. It MUST count as a part of the context, and
  MUST NOT be sent to another provider, with a request without functions, or with an exchange that a coding run's
  condensation shortened. The effort `none` MUST turn thinking off, `low`, `high` and `max` MUST be passed on, and
  without an effort the request MUST say nothing of it; a summary and a stateless completion MUST be asked without
  thinking, which would use up their limit. A failure that passes MUST end an ordinary run in fixed words that
  say which it was, and one whose account is empty (402) with `provider_config_error`. A cancel MUST end the wait
  for the provider's next word, on every worker, and whether a worker keeps the words that came before it MUST NOT
  depend on its moment. Invariant: INV-RUN-26 (GAP-269, closed 2027-01-01).

### Key Entities *(include if feature involves data)*

- **Run** (aggregate root): owner, thread, assistant, effective model, status, terminal
  timestamps, usage (read model), turn counters, metadata.
- **Action** (entity inside Run): a tool call awaiting its result.
- **Research tree** (from dev at e0e16e4): the first run of a deep research request and the runs of its
  workers, linked in the execution ledger ([006](../006-execution-ledger/spec.md)).

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 31 invariants of this context (26 aggregate, 5 process) are proved by at least
  one test (227 test functions, some of them on a MySQL server); checked by
  `test_registry.py`. PI-19 is partial: its proofs for coding runs pass and its proof for ordinary
  runs is the strict expected failure of GAP-53.
- **SC-002**: All 536 required run mutants are killed; checked by
  `python mutation/run_kill_list.py --context runs`, and with `--mysql` for M-RUN-45, M-RUN13-10,
  M-RUN23-21 and M-RUN24-35.
- **SC-003**: After remediation, GAP-13 (medium) is closed and detected by its strict expected
  failure turning into an unexpected pass. It was closed on 2026-12-12. GAP-19 (medium, a model
  turn with no reply and no tool call completed the run) was found while the rule PI-13 was
  written and closed with it on 2026-12-13, so it has no expected failure: its regression tests
  and 21 required mutants guard it. GAP-46 and GAP-47 (medium: a prompt that Core wrote itself hid
  tool calls and dropped tool results, and two calls written back to back were lost) were found
  while the local source of [016](../016-coding-agent/spec.md) was checked, and closed with PI-17 on
  2026-12-18; their regression tests and 6 required mutants guard them. GAP-51 (medium: Ollama's
  chat API refused every history that carried a tool call, because its arguments came as a string)
  was found while OpenHands was run against that route and closed with PI-17 restated on
  2026-12-19; its regression tests and 4 required mutants guard it. GAP-53 (medium: an ordinary
  run's context loses its task first and may cut a tool exchange) was catalogued open with PI-19 on
  2026-12-19, when the condensation of [016](../016-coding-agent/spec.md) closed it for coding runs;
  its strict expected failure turns into an unexpected pass, and fails the suite, when it is fixed.
  GAP-87 (medium: a prompt cache could serve no run but the first half of a coding run) was found and
  closed with INV-RUN-08 on 2026-12-23; its regression tests and 20 required mutants guard it. GAP-91
  (medium: a run on Ergo could be completed with nothing done, because its model was told to write its
  calls as text, which its worker never reads, and because a turn of reasoning alone completed the run)
  was found when five tasks of a public benchmark were run on Ergo, and closed the same day with
  INV-RUN-09, which is new, and PI-13 restated; its regression tests and 23 required mutants guard it.
  GAP-93 (medium: on six kinds of worker a run whose model server was away, refused or broke off was
  completed, and on eight one whose provider's key was missing) was found when every worker was driven
  through every end that a reply can have, and closed the same day with INV-RUN-10, which is new, and PI-13
  restated for all workers; its regression tests and 45 required mutants guard it. GAP-117 (high: on the
  Llama models of Together and Hyperbolic a call that came as data was lost, and the run was completed after
  its first reply) was found when the whole stack ran one coding task on every kind of model, and closed the
  same day with INV-RUN-09 restated; its regression test and 5 required mutants guard it. GAP-122 (medium: two
  workers wrote every conversation into Core's log, and a call that could not be read, the computer's commands
  and the interpreter's errors stood there too) was found in the log of the same runs and closed that day with
  INV-RUN-11, which is new; its regression tests and 27 required mutants guard it. GAP-132 (high: a stop of Core
  left every reply that was being written `in_progress`, and its thread refused the next run) was found by an
  independent reading and closed that day with INV-RUN-12, which is new; its regression tests and 5 required
  mutants guard it. GAP-251 (low: the sandbox's log named a file whose upload failed) was found when the
  specifications were compared with the code, and closed on 2026-12-30 with INV-RUN-11 restated. GAP-257
  (medium: a second answer to one call was taken, and an answered call could be run again) was found by
  the same comparison and closed that day with INV-RUN-23, which is new; its regression tests and 22
  required mutants guard it, one of them on a MySQL server. GAP-175 (medium: each call of a run on Kimi paid
  in full for all that was said before it, because its requests had the host keep the instructions alone) was
  read on 2026-12-26 and closed on 2026-12-30, when calls to both Kimi models had shown it, with INV-RUN-08
  restated; its regression tests and 3 required mutants guard it. GAP-260 (medium: a deleted conversation
  left its instructions, its tools' arguments and what they answered in its runs) was found when the
  code was read for what a deletion reaches, and closed on 2026-12-31 with INV-RUN-24, which is
  new; its regression tests and 24 required mutants guard it. GAP-268 (medium: a call in the form of its model's
  own family was shown to its reader or lost) came from the product's own list of work, and was closed on
  2027-01-01 with INV-RUN-25, which is new; its regression tests and 111 required mutants guard it. GAP-269 (low:
  the call of a cancelled run went on until its model's server said its next word) was found when DeepSeek's own
  API was connected, whose server may say nothing for minutes, and closed the same day with INV-RUN-26, which is
  new; its regression tests and 64 required mutants guard the two. GAP-275 (medium: a cancelled reply of seven workers
  ended with an error) was found when another model read that closure, and closed the same day with INV-RUN-21
  restated; its regression tests and 4 required mutants guard it.
- **SC-004**: The run status vocabulary is identical across runs, the ledger, the reconciler and
  the SDK (INV-ARC-02 in [001](../001-platform-baseline/spec.md), PI-11 in
  [012](../012-client-sdk/spec.md)).
- **SC-005** (from dev at e0e16e4): FR-018 to FR-026 each have a proof that fails when the behaviour is
  removed. At e0e16e4 parts of FR-018, FR-021, FR-024 and FR-025 have unit tests in `apps/core`; the
  rest come with the tasks of Phase 25.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified. The baseline did not edit it
  (AGENTS.md forbade edits under `apps/` until the cutover); since Core releases from this
  monorepo, the maintainer has had the gaps closed here (GAP-13 on 2026-12-12).
- The run worker, inference providers and tool execution are infrastructure; this spec covers
  the run aggregate's rules and the purge, of model output only whether a turn gave anything at
  all (PI-13), not what it said, and of the prompt only that every tool exchange reaches the model
  when Core writes the prompt as text itself (PI-17), what a context keeps when the history no
  longer fits (PI-19), that one call's prompt begins like the last one's (INV-RUN-08) and that it asks for
  calls in the form that the worker reads (INV-RUN-09). Of a call to the model that failed it covers how the
  run ends (INV-RUN-10), not why the call failed.
- Process invariants this context takes part in but does not own (PI-02, PI-03, PI-04, PI-05,
  PI-06, PI-07, PI-11, PI-14, PI-15) are specified by their owners and listed in the contract.
- The code that a model wrote through the code interpreter tool runs in the execution sandbox
  ([013](../013-execution-sandbox/spec.md)): a run owns the workspace of its code (kept for that
  run and swept after a day without use), the sandbox owns how the code is isolated and how an
  execution ends (PI-14). This spec does not cover what the code does.
- An empty turn that comes from a cap is still an empty turn (PI-13): a model that spends the
  assistant's `max_tokens` on hidden reasoning ends with the finish reason `length` and nothing to
  say, the engine asks once more with the same request, and the run then fails in fixed words. (A coding
  run tells its model that it was cut off before it asks once more, INV-COD-39 of
  [016](../016-coding-agent/spec.md).) The
  playground assistant now starts on Auto, so it has no cap of its own to spend
  ([004](../004-agent-configuration/spec.md), INV-AGT-05, GAP-26); an owner who sets a cap that is
  too small for the model's reasoning still gets the failed run, and the log line `EMPTY_TURN`
  names why.
- A Run whose Assistant has Agent Mode on ([014](../014-agent-harness/spec.md)) is executed under
  the agent harness: one worker at a time, every step recorded, an explicit end with a reason
  code, and its Actions and its ledger attempt end in the transaction of its terminal status
  (PI-15, which this context takes part in). The statuses, the routes and the rules above are
  unchanged; `RunService._transition_with_artifact_recovery` calls the harness for such Runs
  only, and the `Run` read model shows `current_turn`, the count of the Run's turns (INV-RUN-20).
- The metadata of a Run is a field that a client writes, and the engine keeps some of its own
  bookkeeping in it. [015](../015-execution-authority/spec.md) reserves those keys (listed in its
  data model): a create, an update or a field patch that names one is refused with a 422 and
  changes nothing, and the engine's own entry point writes them as trusted (INV-AUT-03). The user
  that a worker acts as is the Run's owner and is never read from the metadata (INV-AUT-04). Runs
  written before 2026-12-16 keep their metadata; a read-only program lists the ones that a client
  wrote the engine's keys into (INV-AUT-20, 015 research, M5). `current_turn` is the engine's
  too: a field patch that names it is refused whole with a 422 (INV-AUT-14, GAP-39). The rule that
  says which Assistant a caller may use for a Run moved to `services/assistant_access.py`, where
  the message service reads it as well (INV-AUT-15).
- What is marked "from dev at e0e16e4" describes the code on `dev` at that commit, also where the
  text before it speaks of 25af2f7. Passages that a task number follows state what must hold, not what
  the code does yet.
