# Implementation Plan: Run execution

**Branch**: `005-run-execution` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/005-run-execution/spec.md`

## Summary

Specify the Run execution bounded context as it exists on `dev` and make its rules executable:
22 aggregate invariants on Run and the process invariants PI-01 (quarantine-first admission),
PI-12 (evidence-preserving purge), PI-13 (a turn with no reply and no tool call completes no
run), PI-17 (every tool exchange reaches a model whose prompt Core writes as text, or that
Ollama serves) and PI-19 (a long run's context keeps its task, its request and whole tool
exchanges; partial), proved by 132 test functions and guarded by 295 required mutants. One invariant was only
partly kept (GAP-13); it became a remediation task and was closed in `apps/core` on 2026-12-12.
The first convergence pass over the context then found proofs that
let 20 plausible faults live (the other clocks and the failure text after a status change, the
run lists, the deadline, two purge guards), closed by T012 to T015, and the run engine's raw
exception text, which belongs to GAP-18 and was closed with it by T011. The second pass found seven more (run routes that did
not hand the caller's id to the service, the create route's key kind, the order of the
quarantine fence and the thread checks, the deadline on expiry), closed by T019 to T022. The
third pass corrected wording (T027 to T029). The fourth found a rule the code did not keep: the
status write let a finished run be set back to an active status while another run of its thread
was active, which admission refuses (T030, closed with a lock and a check in `update_run_status`,
two test functions and four mutants), and a requirement that over-stated who refuses a finished
run's cancellation (T031). The fifth, after GAP-18 was closed, found that the proofs of the
engine's three ways of failing a run (a failed provider stream, the guard around the
conversation, the turn limit) let seven plausible faults live, closed by T032 to T034 with two
test functions and six mutants of INV-ARC-03. A fix that followed (2026-12-13) gave the context
its third process invariant: a run that completed with `<think></think>` as the agent's message,
because the model had streamed reasoning and nothing else, showed that no invariant said when a
model turn finishes a run. PI-13 says it, GAP-19 records the defect and its closure (T037 to
T040), and eight test functions and 21 mutants guard it. Another feature gave it the fourth
(2026-12-18): checking the local source of the OpenAI-compatible route
([016](../016-coding-agent/plan.md)) found that a prompt Core writes as text itself (the vLLM
worker's) presented a tool call as an empty turn and, in six of the eight family templates,
dropped the result, and that two calls written back to back were lost. PI-17 says what such a prompt must
carry, GAP-46 and GAP-47 record the defects and their closure (T041 to T044), and three test
functions and six mutants guard it. The coding agent's phase 3 gave it the fifth (2026-12-19):
the condensation of a coding run's context ([016](../016-coding-agent/plan.md)) keeps the task, the
request and whole exchanges, which the legacy truncation of every other run does not. PI-19 says
what every context must keep; it is partial, because GAP-53 records the legacy truncation's faults,
open by decision until the maintainers decide whether ordinary runs adopt the condensation (016
research M11), with a strict expected failure (T049, T050). Since 2026-12-22 two that start work on one
thread also meet on a MySQL server (T009), which found nothing to change here. Prompt caching
([016](../016-coding-agent/tasks.md), T114) gave the context its eighth aggregate invariant
(2026-12-23): INV-RUN-08 says that what a run sends its model grows at its end. GAP-87 records what
kept a prompt cache from serving a run and its closure (T057), and ten test functions and 20 mutants
guard it. The ninth came the same day: when five tasks of a public benchmark were run on Ergo, one ended
after its first call, because Ergo's model was told to write its calls as text and its worker reads none
there. INV-RUN-09 says that a model is asked for its calls in the one form that its worker reads, GAP-91
records the defect, with a turn of reasoning alone that completed a run on Ergo, and its closure (T058),
and six test functions and 23 mutants guard it and that half of PI-13. The tenth followed the same day, when
every worker was driven through every end that a model's reply can have: on six of them a failed call to the
model completed the run. INV-RUN-10 says that every worker raises what fails and that the engine alone ends
the run, PI-13 now holds on all of them, GAP-93 records the defect and its closure (T059), and seven test
functions and 45 mutants guard both. One coding task on every kind of model, on the whole stack, then showed
that Llama's worker offered its tools as data and read its calls from the text alone: INV-RUN-09 is restated,
GAP-117 records the defect and its closure (T061), and a test function and 5 mutants guard it. The log of those
runs held every conversation with two kinds of model. INV-RUN-11 says that no line of it holds what is said in a
run, GAP-122 records the defect and its closure (T062, T064), and six test functions and 27 mutants guard it. An
independent reading of the whole change then asked what a stop of Core leaves. INV-RUN-12 says that it leaves no
run behind, GAP-132 records the defect and its closure (T065), and three test functions and 5 mutants guard it. The
shared method is recorded in
[001 research](../001-platform-baseline/research.md).

A pass of 2026-12-26 reverse engineered what `dev` at e0e16e4 had gained without a specification (the model of a
queued run, reasoning effort, a client's tool call, deep research, failure codes and the buffered reply, the
stream and list routes) into stories 11 and 12 and FR-018 to FR-026, and found the defects that Phase 25 of
[tasks.md](tasks.md) holds (GAP-160 to GAP-169, catalogued and closed since). The catalogue then held 17
invariants of this context, 77 test functions and 210 required mutants. INV-RUN-13 to INV-RUN-22 came with that
phase and with what runs of the whole stack showed after it (GAP-238, GAP-240, GAP-243, GAP-244). A comparison of
the specifications with `dev` at 4607329a on 2026-12-30 restated INV-RUN-11, which now covers what a run's files are
called and the lines of libraries (GAP-251, T098). It also asked what happens when two programs answer one call, and
nothing in Core kept the first one's answer apart: INV-RUN-23 does now, and GAP-257 records the defect and its closure
(T099). The same day calls to both Kimi models settled what the reading of 2026-12-26 had left open: a run's requests
to Kimi had its host keep the instructions alone. They name no cache point now, INV-RUN-08 is restated and GAP-175
closed (T100). On 2026-12-31 the code was read for what a deletion reaches: a deleted conversation left
much of itself in its runs. INV-RUN-24 says that it does not, and GAP-260 records the defect and its closure (T101,
T102). On 2027-01-01 the reader of a model's text learned the forms in which each model family writes a call:
INV-RUN-25 is new, and GAP-268 records the defect and its closure (T122). The forms were taken from the readers that
their makers or the servers of their models publish, not from memory, except for two (Nemotron Nano and Apriel).
The same day DeepSeek's own API got a worker of the engine (INV-RUN-26, T123). It is a small one on top of the
worker that serves the Qwen and Kimi models: its calls and its reasoning come as data there too. What is new is what
DeepSeek asks for, the reasoning of earlier replies, and where that is kept: in the metadata of the reply's message, so
that no table changed. No package of DeepSeek's or for it was added. Its documentation was read for all of this
(the pages are named in `clients/deepseek_models.py` and `deepseek_native.py`); no live model was asked.

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI router `runs_router.py`, SQLAlchemy 2 service
`runs_service.py`, the purge daemon `daemons/purge_expired_runs.py`; Pydantic 2 schemas and the
status vocabulary from `projectdavid_common` (`runs_schema.py`, `enums.py::StatusEnum`)

**Storage**: MySQL tables `runs` and `actions` (`projectdavid_orm`), read alongside the ledger
tables for purge; the suite uses one SQLite database per test bound to Core's `SessionLocal`, and a
MySQL server for the requests that meet

**Testing**: pytest (`tests/invariants/test_runs.py`, `test_prompt_cache.py` and
`test_coding_model_calls.py` for INV-RUN-08, `test_run_completion.py` for INV-RUN-09 and PI-13,
`test_coding_reply_ends.py` for INV-RUN-10, INV-RUN-11 and PI-13 on every worker,
`test_run_execution.py` for INV-RUN-13 to INV-RUN-21 and INV-RUN-23, `test_evidence_retention.py` for INV-RUN-24,
`test_native_tool_calls.py` and `test_coding_reply_ends.py` for INV-RUN-25, `test_deepseek_provider.py` for INV-RUN-26,
`test_tool_history.py` for PI-17 and `test_coding_condensation.py` for PI-19; GAP-13, GAP-19,
GAP-46, GAP-47 and GAP-51 are closed, and GAP-53 is open with one strict xfail), the required kill list
(`python mutation/run_kill_list.py --context runs`)

**Target Platform**: the Core API container and its purge daemon

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's four main test files (382 tests) in about three minutes, and the mutants
that need no MySQL server (313 of the 316 that there were) in about 16 minutes on 4 cores, both with other
checks beside them (2026-12-30)

**Constraints**: the baseline made no edit under `apps/` or `packages/`; convergence tasks
change `apps/core` on the maintainer's request to close every gap (T008 and T011, 2026-12-12);
offline; no real inference provider

**Scale/Scope**: 1 aggregate (Run with Action), 29 invariants (24 aggregate, 5 process), 30 gaps (29
closed; GAP-53 open); the publisher of the run status language

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.0.0; the row of principle X was added against v6.2.0 on 2026-12-23, and the plan was checked again against
v8.3.0 on 2026-12-30, which names what the log may not hold (principle V), and against v8.5.0 the same day, which
names the one answer to a call (principle III); it passes. On 2026-12-31 it was checked for INV-RUN-24 (principle
II) and passes, and on 2027-01-01 against v8.7.0 for INV-RUN-25 (principles III and X) and INV-RUN-26 (II, V and X).*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-RUN-02 and INV-RUN-06 enforced, on the service and on every route; foreign run, thread and assistant ids answer like missing ones (GAP-10, owned by [002](../002-identity-access/spec.md), closed 2026-12-12) |
| II Erasure fenced and durable | Passes | PI-01 enforced: admission takes the quarantine fence first; INV-RUN-24 enforced: what an owner deletes of a conversation is gone from the records of its runs too (GAP-260, medium, closed 2026-12-31) |
| III Aggregates own their invariants | Passes with a gap | INV-RUN-01 enforced at admission and when a finished run resumes; INV-RUN-04 enforced, for every status change and not only the common ones; GAP-13 (medium, a field patch wrote terminal timestamps without a status change) closed 2026-12-12 and GAP-76 (low, a cancelled run could carry the text of a failure) closed 2026-12-22; PI-13 enforced: a model turn with no reply and no tool call completes no run and saves nothing, the engine asks once more and then fails the run in fixed words (GAP-19, medium, closed 2026-12-13; on Ergo since GAP-91, medium, closed 2026-12-23); INV-RUN-09 enforced: no run is completed because its model wrote a call in a form that its worker was never going to read (GAP-91), or because its provider sent one in the form in which the tools were offered (GAP-117, high, closed 2026-12-23); INV-RUN-10 enforced: no run is completed whose call to its model failed, on any worker (GAP-93, medium, closed 2026-12-23), and PI-13 holds on every worker of the engine since then; PI-19 partial since 2026-12-19: a coding run's context keeps its task, its request and whole exchanges (016 phase 3), an ordinary run's does not yet (GAP-53, medium, open by decision, 016 research M11); INV-RUN-23 enforced: a call of the client's own function keeps the answer that it got first, whoever gives another one is told so, and the call no longer waits for its client (GAP-257, medium, closed 2026-12-30); INV-RUN-25 enforced: no run is completed because its model wrote a call in the form of its own family (GAP-268, medium, closed 2027-01-01) |
| IV Evidence append-only and verifiable | Passes | PI-12 enforced: purge keeps every evidence-bearing run |
| V Secrets never leave, errors say nothing | Passes | the run engine stores a fixed text, or the words of a failure raised for the caller, in `Run.last_error` and streams the same in its error frame; the exception goes to the server log with the run id, the `failed` transition does not depend on writing the reason, and a refused transition does not stop the frame: GAP-18 (INV-ARC-03) closed 2026-12-12, tasks T011 and T032 to T034; the run list route and the creation of an action, which belong to this aggregate, answer an unexpected failure with a fixed message too (M-ARC03-24 and M-ARC03-25); INV-RUN-11 enforced: the log holds nothing of what is said in a run, on any worker, nor what its files are called, at any level that an operator can set (GAP-122, medium, closed 2026-12-23; GAP-251, low, closed 2026-12-30) |
| VI Outbound access policy-gated | Passes (not owned here) | runs drive the web reader; PI-06 is enforced since GAP-04 closed on 2026-12-11 in [009](../009-tool-integration/spec.md) |
| VII One published language | Passes here | the vocabulary is one `StatusEnum` (INV-ARC-02 in [001](../001-platform-baseline/spec.md)); the SDK's mismatch, GAP-09 in [012](../012-client-sdk/spec.md), was closed on 2026-12-12 |
| VIII Invariants are executable | Passes | 31 of 31 invariants proved (PI-19 partly by its strict expected failure), 536 required mutants |
| X Agent execution explicit, bounded and durable (since v6.2.0 also what any run sends its model) | Passes | INV-RUN-08 enforced for chats and agents alike: one clock for all the calls of a run, cuts far apart where the host may serve a prompt again (GAP-87, medium, closed 2026-12-23), and no request that has such a host leave the history out (GAP-175, medium, closed 2026-12-30) |

At e0e16e4 the rows above were not the whole picture: a run could be executed twice at once and a tool call could stay
without a result (III, X), and settings that a client set were dropped. Phase 25 of [tasks.md](tasks.md) closed that.

The baseline was allowed to fail principle III here because it described existing behaviour; the
failure was a gap with a task in [tasks.md](tasks.md), closed on 2026-12-12.

## Project Structure

### Documentation (this feature)

```text
specs/005-run-execution/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # Run, Action, the status machine, purge rules
├── contracts/
│   └── invariants.md        # generated: this context's invariants, gaps and mutants
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # done baseline tasks + Convergence tasks
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── routers/runs_router.py               # admin-only PUT /runs/{id}/status, PATCH /runs/{id}/fields,
│                                        # each route's hand-over of the caller's id (INV-RUN-06)
├── services/runs_service.py             # create_run, _apply_status_transition, cancel_run,
│                                        # update_run_status (the thread lock and the resume check,
│                                        # INV-RUN-01), update_run_fields (the run lock),
│                                        # TERMINAL_TIMESTAMP_FIELDS (INV-RUN-04),
│                                        # list_runs, list_runs_by_assistant_id, _assert_owner
├── daemons/purge_expired_runs.py        # _batch_delete_runs (PI-12)
├── services/conversation_cleanup.py     # what a deleted conversation leaves in its runs: nothing (INV-RUN-24)
├── daemons/purge_orphaned_threads.py    # purge_deleted_conversations: the hourly pass for it
├── orchestration/engine/orchestrator_core.py  # process_conversation: the three places where the engine
│                                        # fails a run (a failed provider stream, the guard around
│                                        # the conversation, the turn limit), each through fail_run;
│                                        # _flag_empty_turn and the second try of an empty turn (PI-13);
│                                        # _judge_turn: what a turn was, asked by every worker before it
│                                        # saves anything (PI-13, INV-RUN-10, INV-COD-39);
│                                        # _handle_chunk_accumulation and _update_stream_state close a
│                                        # call's block at its end (PI-17, GAP-47)
├── clients/renderers/tool_history.py    # text_protocol_history: each call and result as text (PI-17, GAP-46)
├── clients/vllm_raw_stream.py           # render_prompt applies it before any family template;
│                                        # _sse_frames raises what fails and hands over the server's
│                                        # finish reason (INV-RUN-10)
├── clients/ollama_client.py             # raises what fails and hands over why the reply ended (INV-RUN-10)
├── clients/call_faults.py               # http_fault, broke_off: what a failed call was (INV-RUN-10)
├── clients/delta_normalizer.py          # hands over the provider's finish reason once, before the turn is judged;
│                                        # _ReplyText: the words, the thoughts and the calls of a text (INV-RUN-22, -25)
├── clients/native_tool_calls.py         # NativeCalls: the forms in which the model families write a call (INV-RUN-25)
├── clients/deepseek_models.py           # what DeepSeek documents of its models, the names it ended, the efforts (INV-RUN-26)
├── orchestration/workers/deepseek/deepseek_native.py  # DeepSeekWorker: what DeepSeek's API asks for beyond the others' (INV-RUN-26)
├── services/reply_reasoning.py          # the reasoning that is kept with a reply for its provider (INV-RUN-26)
├── utilities/deadlines.py               # before_deadline: a wait for a reply ends with its run (INV-RUN-26, GAP-269)
├── orchestration/mixins/context_mixin.py  # _set_up_context_window: the legacy truncation for ordinary
│                                        # runs (GAP-53), the condensation of 016 for coding runs (PI-19);
│                                        # _today and _host_reuses_prompts: the clock (INV-RUN-08);
│                                        # _operational_protocols: no word of the text protocol to a
│                                        # model whose calls are taken as data alone (INV-RUN-09)
├── orchestration/instructions/include_lists.py  # TEXT_PROTOCOL_INSTRUCTIONS, the blocks of that protocol
├── utilities/conversation_truncator.py  # ConversationTruncator, the legacy truncation (GAP-53);
│                                        # _cut_in_steps, by quarters of the budget (INV-RUN-08)
├── cache/message_cache.py               # the history that a run's first call is made from: 50 messages go at once
├── orchestration/workers/base_workers/  # all eleven raise what fails (INV-RUN-10) and save nothing and
│                                        # complete nothing when a turn is empty (PI-13);
│                                        # ergo_base.py asks for the managed models' message (INV-RUN-09);
│                                        # none writes a word of the conversation into the log (INV-RUN-11)
├── routers/inference_router.py          # which request may execute a run, the model of a queued run, the
│                                        # stream and the buffered reply (from dev at e0e16e4)
├── orchestration/mixins/consumer_tool_handlers_mixin.py  # a client's tool call (FR-021)
├── services/message_service.py          # submit_tool_output: the first answer to a call stays (INV-RUN-23)
├── services/actions_service.py          # answer_to, _repeats_the_end: an answered call ends once (INV-RUN-23)
├── orchestration/mixins/delegation_mixin.py  # research delegation (FR-023)
├── services/native_execution_service.py # assert_execution_active, cancel_execution_tree, research_control
└── utilities/safe_errors.py             # fail_run, public_text, SafeError, the fixed texts (GAP-18,
                                         # EMPTY_REPLY for GAP-19) and terminal_error_code
packages/common/src/projectdavid_common/schemas/enums.py     # StatusEnum
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py # Run, Action
tests/invariants/test_runs.py            # the proofs (new)
tests/invariants/test_error_text.py      # the engine's three ways of failing a run (INV-ARC-03, GAP-18)
tests/invariants/test_run_completion.py  # a turn with no reply and no tool call finishes nothing (PI-13, GAP-19), and
                                         # a model is asked for its calls in the form that is read (INV-RUN-09, GAP-91),
                                         # and calls are read in the form in which the tools were offered (GAP-117)
tests/invariants/test_coding_reply_ends.py  # every worker over every end of a reply: a failed call completes no run (INV-RUN-10,
                                         # GAP-93), an empty turn neither (PI-13); what the log holds of a run (INV-RUN-11,
                                         # GAP-122); 016's proofs of INV-COD-39 beside them
tests/invariants/test_native_tool_calls.py  # each family's form of a call, whole, in pieces, broken and only named (INV-RUN-25)
tests/invariants/test_deepseek_provider.py  # runs on a stand-in for DeepSeek's API that refuses what it documents (INV-RUN-26)
tests/invariants/test_tool_history.py    # every family sees each call and result; two calls back to back (PI-17)
tests/invariants/test_coding_condensation.py  # a long run keeps its task and whole exchanges (PI-19; GAP-53 strict xfail)
tests/invariants/test_prompt_cache.py    # each request begins with the one before it (INV-RUN-08, GAP-87)
tests/invariants/mutation/kill_list_prompt_cache.yaml  # M-RUN08-01 to M-RUN08-20
tests/invariants/mutation/kill_list_reply_ends.yaml  # M-RUN10-01 to 24, M-RUN11-01 to 20, M-PI13-26 to 46
tests/invariants/mutation/kill_list_native_calls.yaml  # M-RUN25-01 to 79
tests/invariants/mutation/kill_list_deepseek.yaml  # M-RUN26-01 to 49
tests/invariants/mutation/kill_list.yaml # M-RUN-01 to M-RUN-42, M-PI01-01 and 02, M-PI12-01 to 05 (new),
                                         # M-PI13-01 to 25, M-RUN09-01 to 19, M-PI17-01 to 10, M-PI19-01; the engine's failure paths: M-ARC03-11 to 16
                                         # and 42 to 47
apps/core/tests/unit/test_run_field_patch_terminal_clocks.py   # a patch never writes a terminal clock (GAP-13)
apps/core/tests/unit/test_run_resume_beside_active_run.py      # a resume is refused beside an active run; lock order
apps/core/tests/unit/test_empty_turn.py                        # three workers and the engine over reasoning-only, empty and
                                                               # white-space turns (PI-13, GAP-19)
apps/core/tests/unit/test_vllm_tool_history.py                 # the vLLM worker's prompt and stream over tool exchanges (GAP-46, GAP-47)
apps/core/tests/unit/test_native_tool_calls.py                 # 26 forms over the compiled reader and the one in Python, cut at every sign (GAP-268)
```

**Structure Decision**: the baseline read the production code and never edited it; the
context's tests and mutants live in the shared suite under `tests/invariants/`. The Core unit
test file runs the same refusal against a stand-in session, so it also proves that nothing is
committed and that no session is opened for a refused patch. The resume test uses a file
database and records the statements of one resume: SQLite ignores row locks, but it shows which
statements lock, in which order, and that the check reads in a session of its own.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
