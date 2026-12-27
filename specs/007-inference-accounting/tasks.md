# Tasks: Inference accounting and credentials

**Input**: Design documents from `/specs/007-inference-accounting/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). The
context has no registered gap, so there is no Convergence phase; Phase 2 keeps the rules held
as the code changes. Phase 3 adds the rules of the OpenAI-compatible route
([016](../016-coding-agent/tasks.md), phase 1).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US6)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-INF-01 to INV-INF-07, PI-03, PI-04 and PI-09 under context `accounting` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove consistent, owned and immutable usage evidence and owner-only summaries (INV-INF-01 to INV-INF-03) in `tests/invariants/test_inference_accounting.py`
- [X] T003 [P] [US2] Prove dispatch once, the quarantine fence and honest recovery (PI-03, PI-04) in `tests/invariants/test_inference_accounting.py`
- [X] T004 [P] [US3] Prove keyed fingerprints, owner scope, permanent revocation, encrypted credentials, the write-only secret and secret release (INV-INF-04 to INV-INF-07, PI-09) in `tests/invariants/test_credentials.py`
- [X] T005 Required mutants M-INF-01 to M-INF-12, M-PI03-01, M-PI03-02, M-PI04-01 and M-PI09-01 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 10 invariants proved by 14 test functions, 16 of 16 mutants killed, no gap.

## Phase 2: Keep the rules held

- [X] T007 [P] [US3] Prove revocation versus resolution and duplicate claims under MySQL once the concurrency harness exists (part of 001: T043). Claims of different Runs were run on a MySQL 8.0 server by hand on 2026-12-22 (T018, GAP-75); revocation and a claim that comes twice were not [done 2026-12-22: `test_the_revocation_of_a_provider_key_meets`, `test_a_model_call_is_recorded_once` and `test_a_provider_key_is_registered_twice_at_a_time` in `tests/invariants/test_mysql_meetings.py`; what they found is T019] (001: T146)

## Dependencies and execution order

- Phase 1 is complete; T007 depends on the MySQL concurrency harness of 001 T043.
- Phase 3 is complete; its rules are proved offline over a scripted provider and billing service,
  and T016 of [016 tasks](../016-coding-agent/tasks.md) runs real clients against a deployment.

## Phase 3: The OpenAI-compatible route (spec 016, phase 1)

- [X] T008 [US4] Catalogue INV-INF-08 to INV-INF-13 under context `accounting`, prove them in `tests/invariants/test_openai_compat.py` (21 test functions) and add the required mutants M-INF08-01 to M-INF13-04 [done 2026-12-17: `routers/openai_compat_router.py`, `services/openai_compat_service.py`, `services/model_limits.py` and `services/inflight_limit.py`; the managed transport raises `ManagedRequestRejected` for a request the provider refuses, and is otherwise unchanged; on 2026-12-18 it also recognises the endpoint's refusal of an over-long input (`ManagedContextLengthExceeded`, answered `context_length_exceeded` with the hold released) and forwards `stop` only for a model whose registry entry allows it, proved by 2 more test functions and the mutants M-INF09-05, M-INF09-06, M-INF11-05 and M-INF11-06] (016: T007 to T013, T014, T015)

- [X] T009 [US5] A managed call runs to its end whoever stops reading it (decided on 2026-12-18, 016 research D38): catalogue INV-INF-14, run each managed call in a task of its own in `clients/unified_async_client.py` (`_ManagedCall`; the accounting scope releases it instead of closing it), let the route keep a managed completion and its in-flight slot until the call ends (`CompletionProducer`), restate INV-INF-09, prove it in `tests/invariants/test_openai_compat.py` (the route's test rewritten, one new test function with three ways of leaving) and add the mutants M-INF09-07, M-INF14-01 and M-INF14-02 (M-INF09-04 restated) [done 2026-12-18]

**Checkpoint (2026-12-18)**: 17 invariants proved by 38 test functions, 42 of 42 accounting mutants
killed, no gap.

- [X] T010 [US2] The end of an attempt admitted before its account's quarantine is not new work (the accounting side of GAP-50, owned by identity): `finalize_attempt` and `recover_abandoned_attempt` take `_admit_end`, which refuses only an owner that is gone, instead of the fence for new work; `require_inference_drain` gives erasure the account's unfinished attempts; and the operator command `python -m src.api.entities_api.daemons.recover_inference_attempts` lists an owner's unfinished attempts and recovers one only with `--attempt-id` and `--confirmed-inactive` (unit tests in `apps/core/tests/unit/test_recover_inference_attempts.py`) [done 2026-12-18; PI-18 and its mutants M-PI18-01 to M-PI18-07 are counted in identity] (002: T015; 001: T092)

**Checkpoint (2026-12-18, erasure)**: still 17 invariants proved by 38 test functions and 42 of 42
accounting mutants killed; PI-18 is listed in this context's contract as a process invariant of
identity.

- [X] T011 [US4] GAP-52: the OpenAI-compatible route accepts `prompt_cache_key`, `prompt_cache_retention` and `safety_identifier`, applies none of them and names each one that was sent in `X-ProjectDavid-Ignored-Params`, as it does `user`; OpenHands sends `prompt_cache_key` with every request, so the route refused all of them (016 research O23 and D43; 001: T095). The route also answers a history that Ollama's chat API cannot read with 400 `invalid_value` naming `messages` (GAP-51, owned by runs). INV-INF-11 gains two proofs in `tests/invariants/test_openai_compat.py` and the required mutants M-INF11-07 and M-INF11-08 [done 2026-12-19]

**Checkpoint (2026-12-19, OpenHands)**: 17 invariants proved by 40 test functions and 44 of 44
accounting mutants killed; GAP-52 is closed.

- [X] T012 [US1] GAP-54 (high): the usage ledger verifies a call of a run that executes under an attempt of its own under the root actor that the run's accounting is bound to, and only a supervisor that a role activates was ever bound, so the durable claim of every managed call of an Agent Mode Run failed (`Root execution requires its bound actor`) and the run failed at its first model call, a coding run on a managed model among them (016 research E49, found while phase 3's summary call was proved accounted). The engine binds the harness's actor (`bind_accounting_harness`) when it opens the attempt, before any call; each turn's scope inherits the binding; a supervisor that a role activates in the same attempt replaces it for its turn; and `resolve_execution_lineage` accepts the live harness actor of the run's current attempt (slot `agent`, role `agent_harness`) as it accepts a live supervisor (016 research D67). INV-INF-02 is restated, proved by one new test function in `tests/invariants/test_inference_accounting.py` and two in `tests/invariants/test_coding_condensation.py` (the real engine, managed transport, usage ledger and billing client), Core unit tests in `apps/core/tests/unit/test_inference_usage_lineage.py`, and the required mutants M-INF02-01 to M-INF02-03 [done 2026-12-19] (016: T040; 001: T102)

**Checkpoint (2026-12-19, an Agent Mode Run's calls)**: 17 invariants proved by 43 test functions
and 47 of 47 accounting mutants killed; GAP-54 is closed and the context has no open gap.

- [X] T013 [US4] OpenAI's Responses API on the route (016: T048, research O36 and D82): `POST /v1/responses` checks a request into the route's own request (`services/openai_responses_service.py`) and runs the same completion through the beginning that Chat Completions now shares (`_begin` in `routers/openai_compat_router.py`), so its one accounted attempt, its slot and its end after settlement are those of INV-INF-08 to INV-INF-14; catalogue INV-INF-15 (the caller's items reach the model in their order with each call's id, name and namespace kept, stored state is refused by name, nothing is stored, every field accepted without being applied is named), prove it in `tests/invariants/test_openai_compat.py` (10 new test functions; the refused credentials and the read-only key's 403 are also checked on the new path) and add the required mutants M-INF15-01 to M-INF15-21 and M-INF10-02 (the Responses body logged); the finds of M-INF09-07, M-INF11-03, M-INF11-08, M-INF12-01 and M-INF13-03 follow the code [done 2026-12-19] (001: T114)

**Checkpoint (2026-12-19, the Responses API)**: 18 invariants proved by 53 test functions and 69 of
69 accounting mutants killed; no gap.

- [X] T014 [US4] Anthropic's Messages API on the route (016: T076, research O37 and D83): `POST /anthropic/v1/messages`, mounted only when `ANTHROPIC_COMPAT_ENABLED` is `true` and under a prefix of its own (Core's `POST /v1/messages` is untouched), checks a request into the route's own request (`services/anthropic_messages_service.py`) and runs the same completion through the shared beginning (`_begin`, from `routers/anthropic_compat_router.py`), so its one accounted attempt, its slot and its end after settlement are those of INV-INF-08 to INV-INF-14; `check_for_model` accepts and names an effort that is only a hint in the caller's dialect; catalogue INV-INF-16 (the caller's messages reach the model in their order with each call's id kept, each call comes back whole with the input the model wrote, what only Anthropic's service does and a tool reference are refused by name, a deferred tool is never offered, reasoning is shown only when asked for, every field accepted without being applied is named), prove it in `tests/invariants/test_openai_compat.py` (11 new test functions; the shared key check, limits and refusals are also checked on the new path) and add the required mutants M-INF16-01 to M-INF16-37, M-INF10-03 (the Messages body logged) and M-INF11-09 (an effort taken as a hint in every dialect) [done 2026-12-20, with no amendment of the constitution; Claude Code and the official client were run against the route (016 SC-015)]

**Checkpoint (2026-12-20, the Anthropic Messages API)**: 19 invariants proved by 64 test functions
and 108 of 108 accounting mutants killed; no gap.

- [X] T015 [US4] The shipped bridge policy and Core's completion caps say the same (016: T088, research D95): `packages/platform/projectdavid_platform/managed_bridge_policy.dev.json`, the file that `pdavid provision-billing` writes for the billing service, bounds each managed model's completion at the cap of Core's catalogue (Ergo 131,072, GPT-OSS 16,000, Qwen3 Coder Next 16,384, Qwen3 Next 8,192, Kimi and Qwen3 VL 2,048) and its prompt at no less than the model's window; catalogue INV-INF-17, prove it in `tests/invariants/test_managed_bridge_policy.py` (3 test functions, read through the platform's own loader and Core's catalogue) and add the required mutants M-INF17-01 to M-INF17-06 (a ceiling below a cap, above a cap, a prompt ceiling below a window, a changed cap on either side, a policy for a model that Core does not know) [done 2026-12-21, with no amendment of the constitution] (001: T136)
- [X] T016 [US4] A caller who leaves a reply that is sent whole ends a call to a local model (016: T091, the independent review's point 3, 2026-12-21): a stream ends when its client leaves, but nothing told the routes of chat completions, Responses and Messages that the caller of a body that is sent at the end had gone, so a call to a local model ran to its end for nobody and held its slot; while a route waits for such a call it now asks whether the caller is still there at least once in every keepalive, and the request's cancel ends the wait too. The call is abandoned (a local call is cancelled and gives its slot back, a managed call is never cut short and settles, INV-INF-14) and the request is logged once as `client_closed_request` (499) [done 2026-12-21: `_Waiting` in `openai_compat_router.py`, used by the Messages route; INV-INF-14 restated; 4 new test functions (24 cases) in `test_openai_compat.py`; 14 required mutants M-INF14-03 to M-INF14-16, all killed] (001: T138)

**Checkpoint (2026-12-21, the shipped policy)**: 20 invariants proved by 67 test functions and 114
of 114 accounting mutants killed; no gap.

**Checkpoint (2026-12-21, a caller who leaves)**: 20 invariants proved by 71 test functions and 128
of 128 accounting mutants killed; no gap.

- [X] T017 LOW [US4] GAP-70: a body with any JSON in it gets its dialect's refusal, never a plain 500 (016: T101): on the routes of Chat Completions, Responses and Messages a list or an object where one word belongs (a role, a tool's type, an effort) was looked up in a set, which Python refuses with an error that nothing caught, and a body that nests deeper than JSON can be read raised another; both are now refused with the dialect's error object that names the parameter (`_one_of` and `_json_object` in `openai_compat_service.py`, used by the three dialects), before anything is spent. A model's call whose input nests as deep fails a Messages reply like any input that is not a JSON object, with the stream's `error` event where it ended without a word. INV-INF-11 is restated and INV-INF-15 and INV-INF-16 are proved for it [done 2026-12-21: 1 new test function (3 cases) and 1 extended in `test_openai_compat.py`; M-INF11-10, M-INF11-11, M-INF15-22, M-INF16-38 and M-INF16-39] (016: T101; 001: T140)

**Checkpoint (2026-12-21, any JSON)**: 20 invariants proved by 73 test functions and 133 of 133
accounting mutants killed; GAP-70 is closed and the context has no open gap. A managed Run in Agent
Mode that is asked for at the completions route is accounted under its attempt on every managed worker
(INV-INF-02, `test_coding_condensation.py`), which no Run could be before GAP-65 was closed (014: T029).

- [X] T018 MEDIUM [US2] GAP-75: model calls that are claimed at one moment no longer refuse each other on MySQL. The claim looks for its attempt before it writes it, with a locking read that finds nothing; at MySQL's default isolation level that locks the gap where the row would go, for every call whose row would go there too, and 30 of 120 claims that came six at a time failed on a server with new tables, each with the Run that made it. `DurableInferenceAccounting._claim` asks for READ COMMITTED before its first statement, whose locking reads lock no gap. What it locks, and in which order, is unchanged: the owner, the erasure receipt, the Run (a research worker's before its root's) and the attempt. The rule is PI-22, owned by the ledger (006: T017) [done 2026-12-22: `inference_usage_persistence.py`; `test_run_record_locks.py`, with a claim of an ordinary Run and one of a research worker among its writers; M-PI22-19] (001: T142)

**Checkpoint (2026-12-22, claims on MySQL)**: 20 invariants proved by 73 test functions and 133 of 133
accounting mutants killed; the proof and the mutant of T018 are counted in the ledger. No gap.

- [X] T019 MEDIUM [US3] GAP-78 (this context's part): the revocation of a provider key that met a claim of a call with that key was ended by MySQL, answered a plain 500 and left the secret in place. The revocation took the key's row and then, for the foreign key that its change touches, the owner's; the claim takes them the other way round. `ProviderKeyService.revoke` locks the owner's row first [done 2026-12-22: `provider_key_service.py`; 4 test functions of 8 cases in `tests/invariants/test_mysql_meetings.py`, one of them shared with identity (the revocation beside the deletion of the account); the required mutants M-INF-13 and M-INF02-04, which need the server] (001: T146)

**Checkpoint (2026-12-22, calls and keys on MySQL)**: 20 invariants proved by 77 test functions and 135
of 135 accounting mutants killed; no gap open.

- [X] T020 MEDIUM [US6] GAP-88 and GAP-90 (low), this context's part of prompt caching (016: T114, research O43 and D103): the hosts of Ergo 1.0 and the Kimi models keep prompts per account, and every owner reaches them through the operator's one, so an owner could be served, and see in `cached_tokens`, what another owner had sent; and the tokens that a host wrote to its cache were settled but shown to no caller of the compatible routes. `BedrockModel.prompt_reuse` says of each managed model whether its host may serve the start of a prompt again; `mark_request` puts the owner's mark at the head of the system message and of the first tool's description, in the one transport that every managed call passes and before the window is checked; the settlement refuses cached or written tokens for a model without the flag; and the three routes show the written tokens where each dialect has a place for them. Write [contracts/prompt-caching.md](contracts/prompt-caching.md) (why, what a host reuses, which models save money and which do not, what Core does, what is not built), catalogue INV-INF-18, prove it in `tests/invariants/test_prompt_cache.py` (6 test functions of 20 cases) and require M-INF18-01 to M-INF18-20 [done 2026-12-23: the new `clients/prompt_cache.py`, `clients/bedrock_models.py`, `clients/unified_async_client.py`, `services/openai_compat_service.py`, `services/openai_responses_service.py`, `services/anthropic_messages_service.py`; no column, setting or route is added] (016: T114; 001: T152)

**Checkpoint (2026-12-23, prompt caching)**: 21 invariants proved by 83 test functions and 155 of 155
accounting mutants killed; GAP-88 and GAP-90 are closed and the context has no open gap.

- [X] T021 MEDIUM [US4] GAP-109: a GPT-OSS reply that ended inside of its reasoning was settled and then answered with a 502 (016: T133): the model writes its reasoning into its text on Bedrock, between two tags, and `ReasoningPrefix.finish` raised when the second one was missing, whatever the finish reason said. Only a reply that calls itself whole (`stop`, `tool_calls`) is held to it now; any other is handed over with the reasoning that came and its own finish reason, in the three dialects. Restate INV-INF-09, prove it in `tests/invariants/test_openai_compat.py` (1 new test function of 2 cases, both of which fail on the code before the change) and require M-INF09-08 to M-INF09-12 [done 2026-12-23: `clients/bedrock_gpt_oss_stream.py`] (001: T164)
- [X] T022 MEDIUM [US4] GAP-112: credit stayed held for calls that were never served (016: T135): the transport released a hold for a confirmed invalid request alone, so each try that a busy provider turned away (HTTP 429), or that found no connection, kept what the longest reply may cost until somebody looked at it by hand. Both release the hold after the attempt is recorded; a 5xx, a 408, a refusal in other words and a connection that broke after the request had gone out may have been served and keep it. Restate INV-INF-09, prove it in `tests/invariants/test_openai_compat.py` (1 new test function of 12 cases) and `test_coding_model_calls.py` (1 of 2 cases) and require M-INF09-13 to M-INF09-18 [done 2026-12-23: `clients/unified_async_client.py::_confirmed_rejection`, `_NEVER_SENT`] (001: T164)
- [X] T023 MEDIUM [US4] GAP-114: a completion was settled and then answered with a plain 500 (016: T137): a reply that is not streamed was written as strict UTF-8 after the settlement, so half of an emoji in the model's text ended it in all three dialects, and what a Responses reply repeats of its request (a number that JSON cannot carry, a value nested nearly as deep as Python can read) did the same. `read_json` refuses such a request before anything is spent, for the three dialects alike, and `JSONReply` writes every reply and error, escaping what UTF-8 has no bytes for. Restate INV-INF-09 and INV-INF-11, prove it in `tests/invariants/test_openai_compat.py` (3 new test functions of 9 cases, all of which fail on the code before the change, and one older one extended) and require M-INF09-19 to M-INF09-23 and M-INF11-12 to M-INF11-19 [done 2026-12-23: `services/openai_compat_service.py`, `services/anthropic_messages_service.py`, `routers/openai_compat_router.py`, `routers/anthropic_compat_router.py`] (001: T164)
- [X] T024 MEDIUM [US4] GAP-115: Chat Completions refused its own reply when a client sent it back with its reasoning (016: T138): `_messages` knew no `reasoning_content`, which the route itself puts on a message, so a conversation with a model that shows its reasoning ended at its second request with 400. A text there is accepted on an assistant's message, not applied and named as `messages.reasoning_content`, as the two other dialects do with theirs. Restate INV-INF-11, prove it in `tests/invariants/test_openai_compat.py` (1 new test function of 2 cases, both of which fail on the code before the change) and require M-INF11-20 to M-INF11-24 [done 2026-12-23: `services/openai_compat_service.py`] (001: T164)
- [X] T025 MEDIUM [US4] GAP-116: a request over the bound that Core itself puts on its managed vision models was answered as a failure of the provider (016: T139): `prepare_managed_vision_request` raised a plain error, which the compatible routes turned into 502 and a Run into an internal error. The refusals have fixed words of their own (`ManagedVisionTooLong`, `ManagedVisionRefused`), the routes answer 400 with them (`context_length_exceeded` with the bound, `invalid_value` for an image, naming its message) and the model list names the bound (`max_input_bytes`). The bound itself stays what it was. Restate INV-INF-12, prove it in `tests/invariants/test_openai_compat.py` and `test_coding_model_calls.py` (3 new test functions of 6 cases and one stronger; all but the case of another model fail on the code before the change) and in Core's `tests/unit/test_managed_vision_candidate.py`, and require M-INF12-05 to M-INF12-15 [done 2026-12-23: `clients/managed_vision.py`, `services/openai_compat_service.py`, `services/anthropic_messages_service.py`] (001: T164)

**Checkpoint (2026-12-23, an independent reading)**: 21 invariants proved by 94 test functions and 195 of 195
accounting mutants killed; GAP-109, GAP-112 and GAP-114 to GAP-116 are closed and the context has no open gap.
- [X] T026 MEDIUM [US4] GAP-133: credit stayed held for calls that the provider failed before a reply (016: T166): a server error before any reply kept the hold until an operator looked at it, up to four of them in one step of a coding Run. The hold is released after the attempt is recorded, like that of a 429; the operator bears such a call if the provider charges for it. Restate INV-INF-09, prove it in `tests/invariants/test_openai_compat.py` (5 cases added to an older test function) and require M-INF09-24 and M-INF09-25 [done 2026-12-23: `clients/unified_async_client.py`] (001: T187)
- [X] T027 MEDIUM [US4] GAP-134: a whole reply was thrown away when its settlement was not acknowledged (016: T166): it goes out, its hold stays, and the billing service settles it from the attempt's record. Restate INV-INF-09, INV-INF-14, INV-INF-15 and INV-INF-16, prove it in `tests/invariants/test_openai_compat.py` (2 new test functions of 3 cases, one in place of an older one) and require M-INF09-26 and M-INF09-27; M-INF09-01 names the newer proof [done 2026-12-23: `clients/unified_async_client.py`, `clients/call_faults.py`] (001: T188)

**Checkpoint (2026-12-23, a second independent check)**: 21 invariants proved by 97 test functions and 201 of 201
accounting mutants killed; GAP-133 and GAP-134 are closed and the context has no open gap.

- [X] T028 MEDIUM [US4] Name the cache point of section 4 on Kimi's managed requests unless
  `BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE` is set to anything but `true` (it was named only where the variable was
  `true`); prove the unset, `true` and `false` cases in Core's `tests/unit/test_managed_kimi_research.py`
  (contract [prompt caching](contracts/prompt-caching.md), section 4) [done 2026-12-26:
  `orchestration/workers/bedrock/bedrock_kimi.py`]

- [X] T041 MEDIUM [US4] Nothing is bought that is not held for (asked by the maintainer on 2026-12-26): since the budgets follow the request's own input figure, a figure below what the provider counts lets a call cost more than its hold, and no test held the figure to the request. Catalogue INV-INF-26, prove it in `tests/invariants/test_managed_hold.py` (5 new test functions of 59 cases: the real transport with stand-ins for the provider and the billing service, the request that was sent set beside what was asked to be held, also with a tokenizer at hand that counts short) and require M-INF26-01 to M-INF26-11 [done 2026-12-26: the transport holds on the bytes of the request again; the count of another model's tokenizer (pull request 138) could be below what the model reads] (FR-036)

**Checkpoint (2026-12-26, held before bought)**: 22 invariants proved by 102 test functions and 212 of 212
accounting mutants killed; no gap open.
