# Data model: Run execution

Reverse-engineered from `packages/orm` (`models.py`), `packages/common` (`runs_schema.py`,
`enums.py`), Core's `runs_service.py`, `runs_router.py` and `daemons/purge_expired_runs.py`.
Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### Run (root)

| Field | Meaning | Rule |
|---|---|---|
| `id`, `user_id`, `created_at` | identity, owner, clock | server-assigned (INV-RUN-02) |
| `thread_id`, `assistant_id` | where and what runs | owned thread; owned or shared assistant (INV-RUN-02) |
| `model` | effective model | resolved at admission, trimmed, never blank (INV-RUN-03); from dev at e0e16e4: the first inference request of a `queued` run may replace it (FR-018) |
| `reasoning_effort` | effort fixed at admission (from dev at e0e16e4) | the run request's (422 when the model does not support it), else the Assistant's where the model supports it, else none; the effort of a call is the inference request's, then this, then the Assistant's, then the model's default (FR-020) |
| `status` | lifecycle state (`StatusEnum`) | written through `_apply_status_transition`; admin-only through the API (INV-RUN-07) |
| `started_at`, `completed_at`, `failed_at`, `cancelled_at` | lifecycle clocks | exactly the current terminal status's timestamp, written only by a status transition (INV-RUN-04; GAP-13 closed 2026-12-12); `started_at` is also a lifecycle field a patch may write |
| `expires_at` | the deadline, stamped by the server at admission one hour after `created_at` | server-assigned (INV-RUN-02); not a terminal timestamp, and no status change moves it (INV-RUN-04); informational: the run's read model returns it and no Core code decides on it (the purge looks at the status and at `created_at`) |
| `usage` | token usage | read model fed by the usage attempt ledger; never patched (INV-RUN-06) |
| `current_turn`, `last_error`, `incomplete_details`, `meta_data` | lifecycle fields | the only fields a patch may write (`MUTABLE_RUN_FIELDS`), together with `started_at`; a patch that carries `completed_at`, `failed_at` or `usage` is refused (422), whole. `last_error` and `incomplete_details` are the failure text: a failure keeps it, as does a change between two active statuses, and completion, cancellation, expiry and the return to an active status from a terminal one clear it; the engine writes none of these fields into a cancelled run (409; INV-RUN-04, GAP-76 closed 2026-12-22). `last_error` is a 256-character column: the engine stores a fixed message in it, or the words of a failure raised for the caller cut to the width, never the text of an exception, and the `failed` transition does not wait for that write (INV-ARC-03; GAP-18 closed 2026-12-12). A run that reaches its turn limit stores `Maximum conversation turns exceeded` there, and the turn limit and the size of the last tool batch in `incomplete_details`; a run whose model ends two turns in a row with no reply and no tool call stores `EMPTY_REPLY` (PI-13); a run whose call to its model failed stores the words of that failure, on every worker (INV-RUN-10), and a coding run whose second reply in a row that is of no use was cut off at its limit or did not arrive whole stores `REPLY_CUT_OFF` or `REPLY_BROKEN` (INV-COD-39 and INV-COD-36 of [016](../016-coding-agent/data-model.md)) |
| instructions, tools, generation settings, `required_action`, `tool_resources` | execution inputs and outputs | written by admission and the worker. Admission records what the models are asked with (FR-020, INV-RUN-14, `services/run_settings.py`): `temperature` and `top_p` (the request's, else the Assistant's; on a managed model only what its calls send, else null, FR-020), `max_completion_tokens` (the request's cap, else null), `max_prompt_tokens` null, `tool_choice` `auto`, `parallel_tool_calls` true, `response_format` `text`, `truncation_strategy` `auto` and `tool_resources` (the request's, else the Assistant's). Every worker takes the sampling and the cap from the run, and file search searches the stores that the run records |

**Action** (entity inside Run, table `actions`): a tool call (`tool_call_id`, `tool_name`,
`function_args`, `turn_index`) awaiting its `result`, with `status`, expiry, and `is_processed` and
`processed_at`, which are set when a write of its status completes it (never before GAP-257 was closed on
2026-12-30, so older calls have neither). A delegation in the ledger names the parent action
([006](../006-execution-ledger/data-model.md)).

## Status machine

Usual flow:

```text
queued -> in_progress -> action_required <-> in_progress
                      -> completed | failed | cancelled | expired      (terminal)
```

What the code enforces:

- `_apply_status_transition` is the one place where a status and its clocks are written.
  `update_run_status` calls it (admin-only over HTTP, INV-RUN-07; the engine calls it through the
  native execution service) and accepts any target except when the run is cancelled (409:
  cancellation is irreversible, INV-RUN-05), so a finished run may re-enter `in_progress` for a
  new execution attempt, which the ledger records as a new epoch. A completed, failed or expired
  run may do so only while no other run of its thread is active (409 "Thread already has a
  non-terminal run.", INV-RUN-01); the engine's turn start cannot reach it, because
  `assert_execution_active` refuses a finished run first.
- `cancel_run` (the owner's cancellation) refuses a finished run with 400 (INV-RUN-05), whereas
  the status write moves a finished run to `cancelled` as it does to any other status (the
  status matrix proof pins it); the native execution service cancels a delegated run tree through the
  same transition.
- `_apply_status_transition` moves the terminal timestamps with the status: `completed`, `failed`
  and `cancelled` set their own timestamp and clear the other two, and writing the status a run
  already has leaves its timestamp as it was; `expired` and every active status clear all three.
  `completed`, `cancelled`, `expired` and the return to an active status from a terminal one also
  clear `last_error` and `incomplete_details`; `failed` keeps them, and so does a change between
  two active statuses. No transition moves `expires_at` (INV-RUN-04).
- `update_run_fields` takes the run's row for every caller, so what it decides from the status still
  holds when it writes. It refuses the engine once the run is cancelled (409, as the status write
  does): an engine that checked the status just before the cancel gets its next write refused and
  reports the refusal as a failure, which a cancelled run does not have (INV-RUN-04, GAP-76). The
  owner's own patch is taken as before.
- A model turn finishes a run only when it gave something. Every worker of the engine asks
  `_judge_turn` when its stream ends, before it saves anything, and `_flag_empty_turn` is part of the
  answer: a
  turn with no tool call and no text that a reader can read (reasoning, a plan and white space
  are not text) saves nothing to the thread or its history, writes no status and sends no
  `complete` frame. The engine then asks the model once more (`LOST_REPLY_RETRIES`, a turn of the
  same run, so it counts against `max_turns`) and fails the run with `EMPTY_REPLY` when that turn
  is empty too, or when an empty one was the last that the run had; a turn that gave something earns the next
  empty one its own second try. A research
  role is judged by the research branch of the engine instead (PI-13; GAP-19 closed 2026-12-13, on every
  worker since 2026-12-23).
- A run whose call to its model failed is `failed`, never `completed` (INV-RUN-10; GAP-93 closed
  2026-12-23). No worker tells the client of a failure or ends the run itself: it raises, and
  `process_conversation` stores the fixed words, writes the status and sends one error frame. A server's
  own text is in the log alone. Until then six workers (vLLM, Ollama, Hermes, Llama, and the text protocols
  of DeepSeek and the default worker) sent an error frame of their own and returned, which the engine read
  as a finished turn.
- What is said in a run lives in its thread's messages and in its actions, never in Core's log (INV-RUN-11;
  GAP-122 closed 2026-12-23). A worker writes how many messages it sends, a reader of calls how long the one was
  that it could not read, and the computer's and the interpreter's clients the size of a command and of an output.
  The sandbox names a file that it could not store to the reader alone, and the API's log has no level below INFO,
  whatever `LOG_LEVEL` says (GAP-251 closed 2026-12-30).
- A run that the API was serving when it was asked to stop is `cancelled` (INV-RUN-12; GAP-132 closed 2026-12-23). The
  server gives its open requests four seconds (`--timeout-graceful-shutdown` in `docker/api/supervisord.conf`) and
  cancels the rest; `stop_all`, the application's shutdown handler, waits up to `STOP_SECONDS` more until each has
  written the last status of its run. The registry of open requests is the one that account erasure reads
  (`request_activity.py`). A process that was killed leaves its runs `in_progress`.
- A run's tool exchanges (the call turns of the assistant and the `tool` messages with their
  results) reach the model however its prompt is written. Where Core writes it as text itself (the
  vLLM worker, and the local source of the OpenAI-compatible route in
  [016](../016-coding-agent/spec.md)), `text_protocol_history` rewrites each call as the `<fc>`
  block of Core's tool protocol in its assistant turn and each run of results as one user turn
  named after its tool, before any family template runs; while a model writes its calls, the end
  of each call closes its block (PI-17; GAP-46 and GAP-47 closed 2026-12-18).
- A run's context, when its history passes what the model's window holds, keeps the thread's first
  user message (the task), the run's own request and only whole tool exchanges, the newest one
  among them (PI-19). A run that declares the coding tool is condensed by the engine
  ([016](../016-coding-agent/data-model.md)): its summaries are messages of the thread, role
  `user`, with the metadata key `condensation`, which only the engine writes. Every other run goes
  through the legacy truncation (`ConversationTruncator`), which leaves out the oldest messages
  first and may cut through an exchange (GAP-53, open).
- What a run sends its model grows at its end, so that a host with a prompt cache can serve each call
  from the one before (INV-RUN-08; GAP-87 closed 2026-12-23; what such a host serves is in
  [prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md) of 007). The engine sets one
  clock for all the calls that one worker makes of a run (`_run_clock`): the run's `started_at`, or the
  present when that lies an hour or more back. Nothing of it is stored. Where the managed model's host may
  serve a prompt again (`prompt_reuse` in Core's catalogue) the clock names the hour alone and the legacy
  truncation leaves out whole quarters of its budget at a time; elsewhere it names the second and cuts to
  fit.
- A model is asked for its calls in the form that its worker reads (INV-RUN-09; GAP-91 closed 2026-12-23).
  A worker says that it takes them as data alone (`NATIVE_STREAM_ONLY`, every managed model's), and none of
  its models is told the text protocol (`TEXT_PROTOCOL_INSTRUCTIONS`: `<fc>`, `<plan>` and `<decision>`
  tags), whatever the role of the run. The workers that read calls from the text go on telling it. Four kinds
  of them offer the tools to their provider as data all the same (Qwen, Kimi, GPT-OSS and Llama): they take
  the calls that come as data, and read the text where none did (GAP-117 closed 2026-12-23).
- One non-terminal run per thread (INV-RUN-01), at admission and when a finished run resumes;
  the terminal statuses are `completed`, `failed`,
  `cancelled` and `expired`. `cancelling` exists in the vocabulary without special handling in
  `runs_service.py`.
- The published string of `StatusEnum.pending_action` is `action_required`; the SDK compares
  against the string (PI-11; GAP-09 in [012](../012-client-sdk/spec.md) was closed on 2026-12-12).

## A client's tool call (from dev at e0e16e4)

`consumer_tool_handlers_mixin._handover_to_consumer`: a declared function of the client's becomes an
Action (`pending`), a `tool_call_manifest` frame (`run_id`, `action_id`, `tool_call_id`, `tool`, `args`)
and the run status `action_required`; the call turn of the assistant is a message of the thread. The
client stores the result (`POST /v1/messages/tools`) and asks `POST /v1/completions` for the same run.
An undeclared function gets an error result and no Action. A call of an MCP tool takes the same Action
and status while Core runs it and stores its result itself. Nothing writes a result for a call whose run
ends before one came: each later model call of the thread is sent it with fixed words
(`services/tool_exchanges.py::complete_tool_exchanges`, since 2026-12-26) (FR-022).

A call has one answer (FR-029, INV-RUN-23). `MessageService.submit_tool_output` finds the call that an answer
names among the calls of the thread's runs: by the Action's id, else the newest with the id that its model
gave it, since models use these ids again. It stores the first answer with both ids, returns the stored one
to whoever sends the same words again, and refuses other words with 409. The answer names a call of the
thread or none; one that names none is stored as it was sent.

| The call | An owner's write of its Action |
|---|---|
| not `completed`, without an answer in the thread | any status, as before; so a program that failed gives the call back |
| answered, its end not recorded yet | `completed` or `failed`, with a result or without; anything else gets 409 |
| `completed`, or answered and `failed` | the same end again changes nothing, and a result can be added where none is stored; anything else gets 409 |

The write takes the lock of the Action before it looks. The engine's own writes are not held to the table. A client
that hands in its answer and says no more leaves the Action on `pending`; the call is answered all the same, and
`ActionService.get_pending_actions` does not hand it out again.

## Deep research (from dev at e0e16e4)

| Object | What it is |
|---|---|
| supervisor | a temporary Assistant of the run's owner (`is_research_ephemeral`), tools: scratchpad and `delegate_research_task`, `max_tokens` 8192; it executes the run under the run's id; reserved in the ledger as the `supervisor` actor and removed when the run has ended |
| worker | a temporary Assistant (`is_research_worker`), web search and scratchpad, `max_turns` 24, on a thread and a run of its own; the Assistant is removed when the run has ended, the thread stays |
| worker's run metadata | `root_run_id`, `parent_run_id`, `parent_action_id`, `scratch_pad_thread`, `batfish_owner_user_id`; the parent's `delegated_model` says which model the worker runs on. All are the engine's own keys (INV-AUT-03) |
| turns | a supervisor gets 8 research turns and a worker 12, then one synthesis call without tools, and one correction call if its citations do not hold (FR-024) |
| budgets | FR-020 of [009](../009-tool-integration/spec.md), counted from the ledger events of the tree's first run ([006](../006-execution-ledger/data-model.md)) |
| frames on the parent's stream | `research_status`, `scratchpad_status`, `web_status` and `delegation` chunks |

The engine judges a research report and alone stores it and completes the run, on every worker that
runs research. The NVIDIA, ServiceNow and vLLM workers run none, and a deep research run on them
fails before a model is asked. A research deadline bounds the wait for the next part of a reply or of
a tool's work, not the time that the reader of the stream takes (INV-RUN-15).

## Reading a run (from dev at e0e16e4)

`GET /v1/runs/{run_id}/events` polls the run every half second, off the event loop, and ends: with one
`action_required` event per pending call once the run waits for its client, or with one last event
named after the run's status once the run has ended (INV-RUN-16). `GET /v1/runs`,
`/v1/threads/{thread_id}/runs` and `/v1/assistants/{assistant_id}/runs` take `limit` (1 to 100, 20),
`order` and `after`, the id of the last run of the page before, and answer `has_more`; a cursor that
is not a run of the list is 422 (INV-RUN-06). The status filter of `/v1/runs` may leave out the
cursor's run by then: the cursor only marks the place.

## Failure codes (from dev at e0e16e4)

`safe_errors.terminal_error_code` puts a `code` on the error frame from the type of the failure alone,
never from the words of an exception (INV-RUN-17): `insufficient_credit` from the billing service's
refusal; `output_limit_exceeded` where the Run ends on replies that their limit of output tokens cut off in a call
or before a word (one that it cut off in its words completes the Run);
`context_window_exceeded` where its context no longer fits or a provider refuses it as too long;
`provider_config_error` where a provider answers the caller's key or model with 401, 402, 403 or 404. No code
is stored on the run. The buffered form of
`/v1/completions` answers the frame's words (`content`) and its `code`, with 402 for
`insufficient_credit` (FR-025).

## A deleted conversation (INV-RUN-24)

`conversation_cleanup.py` empties a run once its thread is gone. `ThreadService.delete_thread` asks for it
right after it has deleted the thread; pass 4 of `daemons/purge_orphaned_threads.py` finds every other run
of a thread that is gone, once an hour.

| Of the run | After it |
|---|---|
| `id`, owner, `thread_id`, `assistant_id`, `model`, `status`, all clocks, `usage`, `current_turn`, generation settings | as before |
| `instructions`, `last_error`, `incomplete_details`, `required_action`, `tool_resources` | empty |
| `tools` | the type of each, nothing else |
| `meta_data` | the engine's own keys and `conversation_deleted_at`, the time in Unix seconds; every key of the client's is gone |
| its Actions | `tool_name`, `tool_call_id`, `status` and clocks stay; `function_args`, `result` and `decision_payload` are empty |

Which conversation a run belongs to: that of its own thread, or of the run that it worked for, which the
engine names in the metadata of a research worker's (`root_run_id`) and an explorer's run. Only where the
ledger or the explorer's mark confirms that the engine made the run is its thread taken for a worker's and
deleted. A run is over when it has ended, or when its creation, its start, its claim and its attempts in
the ledger are all older than a day. Each run is a transaction of its own that decides under the run's row and
under that of the run it worked for, where an evidence hold is written.

The same pass empties a run again that got something after it (a tool's answer, the next call, the error it ended
with); `conversation_deleted_at` keeps the first time. It deletes the messages whose thread is gone: one that was
being saved as its thread went is stored after it, and no foreign key ties the two. A client's write to an emptied
run answers 409.

## Purge (PI-12)

The daemon makes three passes, all through `_batch_delete_runs`: runs in the `expired` status,
`queued` runs created more than `STUCK_RUN_MAX_AGE_HOURS` (24 hours by default) ago and
`pending_action` runs created longer ago than that. The age counts from `created_at`, not from
the moment the run began to wait, so a run that is awaiting a client's tool result when it turns
a day old is deleted however recently it began to wait. No invariant or test covers the age rule
of the last two passes (an observation in the
[gap report](../001-platform-baseline/gap-report.md)). `_batch_delete_runs` deletes a run only
when none of these exists: an epoch whose `run_id` or `root_run_id` is the run, an execution
event that originated from it, an evidence retention hold on it as root, or a delegation it
parents. A run whose thread is gone goes a year after it was made, by another program and with the same
guards (`_unreferenced`; FR-014 of [006](../006-execution-ledger/data-model.md)).
Each guard is proved on its own, through the `expired` pass; the event guard and the
delegation guard (the second and the fourth) are proved with rows the ledger service never
writes, because the service keeps them redundant with the epoch guard; the database's
`RESTRICT` keys would refuse the delete of such a run as a second layer.

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner, quarantine fence (PI-01, PI-02) |
| Conversation ([003](../003-conversation/spec.md)) and Agent configuration ([004](../004-agent-configuration/spec.md)) | Upstream: the thread and the assistant of every run |
| Execution ledger ([006](../006-execution-ledger/spec.md)) | Downstream conformist: one epoch per run attempt; reconciliation (PI-05) and lineage (PI-07) |
| Inference accounting ([007](../007-inference-accounting/spec.md)) | Downstream: attempts carry run lineage; usage flows back as a read model |
| Client SDK ([012](../012-client-sdk/spec.md)) | Downstream conformist: polls runs and must recognise every status |
| Agent harness ([014](../014-agent-harness/spec.md)) | Downstream extension, for a Run in Agent Mode only: the Run and Action services call it (the attempt's end in `_transition_with_artifact_recovery`, the fence and the record in `create_action` and `update_action_status`, `current_turn`, `Action.turn_index`); no table, column or status is added; PI-15 spans both contexts |

## Locks (proved on MySQL)

Admission takes **User row -> erasure receipt -> Thread** (`runs_service.py`: "Canonical lock
order"), then reads the thread's active runs. A status write that makes a run active takes the
same three and then the **Run** row (`update_run_status`), so a run that resumes and a run that
is admitted cannot both pass their check; it does so for every active target, because the run's
status, and so whether the write is a resume, is only known once the run is locked. A resume
reads the thread's other runs in a session of its own, begun after the Thread lock, so that they
are current whatever the isolation level of the locking session is: under REPEATABLE READ its
snapshot began with its first read of the run, before the lock, and would not show a run admitted
in between. SQLite ignores `SELECT ... FOR UPDATE`, so `test_mysql_meetings.py` lets an admission and a
resume meet each other, themselves and the erasure of the account on a MySQL server, at each step of
both (T009); the Core unit test `test_run_resume_beside_active_run.py` pins the order of the locking
statements and the session of the check. For an Agent Mode Run the harness takes two more locks after the Run row, the Run's
open Actions and then the attempt (the ledger epoch), in that order everywhere
([014](../014-agent-harness/data-model.md)). Since 2026-12-22 every transaction that writes to such a
Run's record, a status write and an Action's among them, asks for what is committed before its first
statement and takes the Run's row before the Run's Actions and its attempt (PI-22,
[006](../006-execution-ledger/data-model.md), "Locks"); the suite reads that order off the statements,
and lets each writer meet the owner's cancel, another worker and itself on MySQL (GAP-73 to GAP-75,
GAP-78).
