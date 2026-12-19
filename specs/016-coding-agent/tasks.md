# Tasks: Coding agent

**Input**: Design documents from `/specs/016-coding-agent/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested for every phase that builds code (every proposed invariant needs a test and a
required mutant when it is catalogued).

**Organization**: Phase 0 is this change: the design, done. Phases 1 to 4 are the five pull requests
of [plan.md](plan.md) (phase 2 is two: 2a and 2b), each into `dev`, each green, none merged by its
author; the reference CLI is a later phase. This context is not catalogued yet, so it has no
Convergence phase: the context `coding` and its rules enter the catalogue in phase 2a (T017) and
phase 2b (T031), and the phase 1 rules enter the contexts `identity` and `accounting` (T015). The
cross-context order in [001 tasks](../001-platform-baseline/tasks.md) is updated by the phase that
catalogues each rule. The follow-ups at the end are the maintainer's decisions M1 to M16 of
[research.md](research.md); none blocks phase 1.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US11)

## Phase 0: Design (this change, done)

- [X] T001 Verify on `dev` at `cb63f42` the facts the design rests on, each with a command that reproduces it (research.md, section 2)
- [X] T002 Read the outside facts: OpenHands' tools, condenser and message shape, the licences of OpenHands, OpenCode and SWE-bench, the Claude Agent SDK's terms, the condensation evidence, the model cards, the SWE-bench harness, the OpenAI client's retries, Claude Code's cloud environments, gVisor's host socket flag, the Agent Client Protocol and its Python SDK, editors' ACP support and the extension registries of VS Code's forks (research.md, section 3)
- [X] T003 Write spec.md (11 user stories, 38 requirements, 12 success criteria), plan.md (constitution check, the proposed amendment of IX and VI in two steps, the five pull requests and the later CLI), data-model.md, quickstart.md and the contracts of each phase, egress-and-abuse.md and clients-and-self-hosting.md included
- [X] T004 Write the proposed rules (INV-IAM-10, INV-INF-08 to 13, INV-TRN-03, INV-COD-01 to 18, PI-16) and the proposed gaps PG-01 and PG-02, each with its planned proof and required mutants (contracts/proposed-invariants.md)
- [X] T005 Record the decisions D1 to D37, the maintainer items M1 to M16 and the risks R1 to R15 (research.md); revise the design for the allow-listed network (D17, M4), for client apps and self-hosted deployments (D29 to D34), for the route's sources on self-hosted deployments (D31, M15) and for the step after the CLI for editors (D35, M16), all decided on 2026-12-17; record the review of the design on 2026-12-17 (M2, M3, M4, M7, M8, M10 and M14)

## Phase 1: the OpenAI-compatible route (US1, US2, US3, US10; one pull request)

- [X] T006 [US1] Add a context window, a fixed `created` value and tool and reasoning-effort support to each entry of `clients/bedrock_models.py`, from the capability data that the maintainer provides (M8); leave a value out until that data gives it [done 2026-12-17: the fields exist, `created` is the date the models were first listed and the tool and reasoning-effort support is what the managed transport already sends; every window is left out until the data of M8 arrives, so the route lists no `context_window` for a managed model yet; since 2026-12-18 the windows are those of the provider's documentation (T013, research O18)]
- [X] T007 [US3] Key dependency for the new routes: `Authorization: Bearer` or `X-API-Key`, the one key check, the same-key rule, one fixed refusal (INV-IAM-10) [done 2026-12-17: `presented_key` and `authenticate` in `routers/openai_compat_router.py`]
- [X] T008 [US1] Request model and checks: honoured, accepted and not applied (named in `X-ProjectDavid-Ignored-Params`), refused with 400 naming the parameter; text parts joined; tool results that answer no call refused (INV-INF-11) [done 2026-12-17: `parse_request` in `services/openai_compat_service.py`; `stop` stays refused until T013; since 2026-12-18 it is accepted for the two Qwen text models (T013)]
- [X] T009 [US2] Per-owner completions in flight, a Redis counter with an expiry; every limit checked before the claim (INV-INF-12) [done 2026-12-17: `services/inflight_limit.py`, one sorted set per owner whose entries expire after `OPENAI_COMPAT_SLOT_SECONDS`, so a slot that a process that died left behind is freed]
- [X] T010 [US2] The accounted call through the managed transport with no Run; translation into `chat.completion.chunk` frames; `[DONE]` only after settlement; the error frame; keepalive comments; the non-streamed body only after settlement (INV-INF-09) [done 2026-12-17: `managed_events` and `CompletionProducer`; a request that the provider refuses now raises `ManagedRequestRejected` in the transport so the route can answer 400 `provider_rejected`, and a caller who leaves cancels the call only before the provider's final usage; reasoning text is returned as `reasoning_content`, as M9 proposes, behind one constant]
- [X] T011 [US1] `GET /v1/models` and `GET /v1/models/{model}` (INV-INF-08) [done 2026-12-17]
- [X] T012 [US3] One log line per request with no content; the canary test over logs and tables (INV-INF-10) [done 2026-12-17]
- [ ] T013 [US2] Take from the maintainer's capability data whether `stop` is honoured, which error code an over-long input gets, and the exact windows (M8); record them in research.md [in part, 2026-12-18: every managed model's window comes from the provider's documentation, a rounded figure as its lower bound (research O18), and Qwen3 Coder Next's 262,144 from a live check (O22); from that check it was decided on 2026-12-18 that `stop` is accepted for Qwen3 Next 80B A3B and Qwen3 Coder Next only, and that the endpoint's refusal of an over-long input is answered 400 `context_length_exceeded` with the hold released (M8; `BedrockModel.stop`, `ManagedContextLengthExceeded`, M-INF09-05, M-INF09-06, M-INF11-05, M-INF11-06); still waiting for the maintainer's data: the windows still rounded (Kimi, Qwen3 Next 80B, Qwen3 VL) and `stop` for the other models]
- [X] T014 [US10] The `local` source and model limits: `OPENAI_COMPAT_SOURCES` (`managed` by default, `local` opt-in); the deployment's active base and fine-tuned deployments from its registry and the models of its own servers that `MODEL_LIMITS` names; the call through the Run path's worker with no admission or settlement, recorded as a usage attempt of the owner; windows from the deployment records or `MODEL_LIMITS`, caps from `MODEL_LIMITS` or 4,096; the owner check on fine-tuned models in the resolver that the route, the Run path and the stateless mode share (INV-INF-13, INV-TRN-03; FR-035, FR-036) [done 2026-12-17, with one correction: the Run path records no usage attempt for the deployment's own models (the accounting scope covers Hyperbolic, Together AI and Bedrock only, research E35), so a local call of the route is accounted as the Run path accounts it and records nothing; whether such calls are metered is M17. The stateless mode now refuses an opaque id (`vllm/` and a name with no slash, such as `vllm/ftm_...`) that resolves nowhere instead of sending it to the configured server, as the Run path already does]
- [X] T015 Catalogue INV-IAM-10 in `identity`, INV-INF-08 to 13 in `accounting` and INV-TRN-03 in `training` with PG-02 recorded as closed: catalogue entries, specs 002, 007 and 010 (spec.md, data-model.md), `tests/invariants/test_openai_compat.py`, required mutants, rendered contracts, the kill list [done 2026-12-17: PG-02 is GAP-45, closed; 25 test functions (38 test cases) and 25 required mutants (M-IAM10-01 to M-IAM10-04, M-INF08-01 to M-INF13-04, M-TRN03-01 and M-TRN03-02), all killed]
- [ ] T016 [P] Run the official OpenAI Python client and OpenHands end to end against a test deployment (SC-001), and against the self-host stack with an active vLLM deployment of a Hugging Face model and `OPENAI_COMPAT_SOURCES=managed,local` (the route's part of SC-012)
- [X] T050 [US10] A client's tool exchange reaches a model of the `local` source: the prompts that Core writes as text itself carry each call as an `<fc>` block and each result in a user turn named after its tool, and two calls written back to back stay two calls (research E37) [done 2026-12-18, found while the `local` source was checked; registered and closed in the runs context as GAP-46 and GAP-47 with PI-17 (005: T041 to T044; 001: T086)]

**Checkpoint (2026-12-17, phase 1 built)**: the route, its `local` source, the model limits map
and the owner check on fine-tuned models are in one pull request into `dev`, off unless the
operator sets `OPENAI_COMPAT_ENABLED=true`. Eight invariants are catalogued and proved and GAP-45
(PG-02) is closed. T013 has the windows and, since 2026-12-18, `stop` for the two Qwen text
models and `context_length_exceeded` for an over-long input (M8, O22); the windows still rounded
wait for the maintainer's data; T016 waits for a test deployment; CHK014 (the defaults confirmed
by measurement) is not yet measured for the route.

- [X] T051 [US2] A managed call that its reader leaves runs to its end and settles, on the route and on the Run path (decided on 2026-12-18, research D38): each managed call runs in a task of its own (`_ManagedCall` in `clients/unified_async_client.py`), the route keeps a managed completion and its slot until the call ends, INV-INF-09 restated and INV-INF-14 catalogued in `accounting` with the mutants M-INF09-07, M-INF14-01 and M-INF14-02 [done 2026-12-18]
- [X] T052 [US2] Account erasure waits for a managed call that outlives its caller (raised in the review of this phase on 2026-12-18, research D39): erasure refuses (409) while an attempt of the account is reserved or streaming, in any process, and while a managed call of the account still runs in the erasing process; the end of an admitted attempt is recorded while the erasure is pending; an operator command closes the attempt of a call that died, with proof; PI-18 catalogued in `identity` with the mutants M-PI18-01 to M-PI18-07, INV-IAM-04 restated, GAP-50 closed, constitution 1.8.0 [done 2026-12-18] (001: T092; 002: T015; 007: T010)

## Phase 2a: coding tools in gVisor sessions, no network (US4, US5, US9, US10; one pull request)

- [ ] T017 Apply step 1 of the amendment (principle IX's unit of disposal) and the sentence in principle X from plan.md, with the Sync Impact Report; catalogue the context `coding` (spec 016, aggregates CodingWorkspace, WorkspaceSession, ContextCondensation) with INV-COD-01 to 11, INV-COD-18 and PI-16
- [ ] T018 [US5] Isolation seam: a session launch kind (a long-lived sentry with an interactive guest process; closing kills every process) beside the one-script launch; gVisor only (INV-COD-02)
- [ ] T019 [P] [US5] Environments: `CODING_ENVIRONMENTS`, the `standard` root with `ripgrep` and without network utilities, `HOME` under the private `/tmp`, refusal of a missing or writable root, or of one that holds a socket file, at start-up
- [ ] T020 [US4] Guest helper: the shell on a terminal (timeouts, the no-output return, input, control keys, reset, the output cap) and the file editor (view, create, str_replace, insert; atomic writes; paths resolved in the guest) (INV-COD-03, 06, 08)
- [ ] T021 [P] [US4] Workspace store and routes: import in a sandbox, the baseline, the undo history on the host, export of a diff or an archive through the Files service, delete, the retention sweep, thread deletion, and the coding workspace root added to the sandbox's account drain (INV-COD-03, 04)
- [ ] T022 [US5] Session manager: one live session per workspace keyed by attempt, the closing reasons, the per-owner limit, the idle and lifetime sweeps, the CPU rate where cgroups are used and the CPU-time budget measured on the sandbox's host processes (INV-COD-05, 06)
- [ ] T023 [US5] Admission by attempt: the coding token (Run, attempt, Action, scope), Core's check under the Run's row lock, values from the Run's snapshot, and the harness hook that closes the session when the attempt ends (INV-COD-05, PI-16)
- [ ] T024 [US4] Core: the `coding` tool type (explicit mode, Agent Mode, environment), the two definitions and the instruction block, the coding mixin, the platform names (or spec 015's registry), the cut-off rule, the completion budget default from the managed registry or `MODEL_LIMITS`, and the refusal of a chat-only route (INV-COD-01, 07, 09, 11; FR-010, FR-021)
- [ ] T025 [P] [US4] Record: the `coding_session_opened`, `coding_session_closed` (with `cpu_seconds`) and `coding_call_finished` events and their detail keys in the ledger's allow-list (INV-COD-10)
- [ ] T026 [P] Read-only audit of Assistants whose own functions are named `terminal` or `file_editor`, before the names are activated (M3, R1)
- [ ] T027 [P] [US9] SDK: the `workspaces` client (create, import_archive, upload_directory with git's file list and the size check before upload, retrieve, export, download_diff, delete), `coding` in `PLATFORM_TOOLS`, SDK tests over scripted routes (FR-033; spec 012)
- [ ] T028 [US9] The coding frames of the stream: `coding_call`, `coding_output`, `coding_edit` and `coding_result`, sent by the coding mixin, capped like the model's view, only to the stream of the request that drives the Run, never stored or logged; the SDK's four events and their mapping; SDK tests over a scripted stream (INV-COD-18; FR-034)
- [ ] T029 [P] [US10] Self-host stack, phase 2a part: the coding settings in the env example with network off, and the doctor command's message for a host that cannot run gVisor (FR-037; spec 011)
- [ ] T030 Tests: `tests/invariants/test_coding_agent.py` (INV-COD-18 included), the real-runtime probes inside a session, required mutants, the SC-011 end-to-end test through the SDK, and a coding Run on the self-host stack with a local model (the coding part of SC-012); measure a session's start-up, memory, CPU and density as spec 013's benchmarks did (M6)

## Phase 2b: allow-listed network for sessions (US8, US10; one pull request)

- [ ] T031 Apply step 2 of the amendment (principles IX and VI) from plan.md, with the Sync Impact Report; catalogue INV-COD-14 to 17 in `coding`; update spec 009 (the outbound policy's new caller), spec 011 (the self-host stack's new service) and spec 013 (the session's socket)
- [ ] T032 [US8] The egress proxy container: its image (Core's outbound policy module included), its network (outbound internet only, no route to the platform's networks, host rules that refuse private, link-local and metadata ranges), the CA files, and per-session sockets opened and removed at the sandbox service's request (INV-COD-14)
- [ ] T033 [US8] The proxy's checks in the order of contracts/egress-and-abuse.md, section 3: the list before resolution, IP literals and plain HTTP refused, TLS ended with the deployment CA, the `Host` check, no upgrade, downloads only with the git fetch exception, credentials refused and cookies removed, principle VI's policy with pinning (reusing `outbound_network_policy`), verified TLS upstream, redirects handed to the client, the fixed texts (INV-COD-15, 16)
- [ ] T034 [US8] Bounds and record: requests per minute, connections, bytes each way, time per request; one log line per request without path, query, header value or body; the session's totals in `coding_session_closed`; the switch and the owner gates (INV-COD-17)
- [ ] T035 [P] [US8] Session side: the `network` and `allowed_hosts` fields and their 422 refusals, the EgressPolicy in the admission answer, the socket mounted alone at `/run/egress` with `--host-uds=open` for sessions with network only, the guest relay and the proxy and CA variables, the instruction block's network sentence, the refused-requests fact line, `[network: not available]`, and `refused_hosts` in `coding_result`
- [ ] T036 [P] [US8] The default host list and the deny list (contracts/egress-and-abuse.md, section 5), as accepted on 2026-12-17 (M4)
- [ ] T037 [P] [US10] Self-host stack, phase 2b part: the proxy service on a network of its own in the compose file and its packaged copy, the socket volume shared with the sandbox, the launcher creating the CA files once and never overwriting them, and a start-up log line when a declaration asks for network on a stack without the proxy; the platform package's tests (FR-037)
- [ ] T038 Tests: `tests/invariants/test_coding_egress.py` (the decision table, a counting resolver), the network probes inside a real session (contracts/egress-and-abuse.md, section 8), the log canary, required mutants; measure installs and clones against the bounds and adjust the defaults (M4, M6)

## Phase 3: condensation for coding Runs (US6, US10; one pull request)

- [ ] T039 [US6] The budget from the managed registry's window, or `MODEL_LIMITS`, or `CODING_DEFAULT_CONTEXT_WINDOW`; the measured size from the provider's reported prompt size and an estimate; the trigger and the target (contracts/context-condensation.md, section 1)
- [ ] T040 [US6] Masking with a recorded boundary; the summary call (accounted, linked to the Run), the summary message with the reserved metadata key and its `context_summarised` event; the trust check; the fallback; `context_exhausted` (INV-COD-12, 13)
- [ ] T041 Catalogue INV-COD-12, INV-COD-13 and PG-01 (an open gap of `runs` with a strict expected failure for ordinary Runs); tests over a replayed 300-turn transcript, with a managed model's window and with a window from `MODEL_LIMITS`; required mutants

## Phase 4: the comparison (US7; one pull request)

- [ ] T042 [US7] `tools/eval/swebench/`: the seeded, stratified instance lists, a driver per arm, the predictions writer, the usage collector and the report; unit tests of the pure parts under `tools/tests/`
- [ ] T043 [US7] Run the development list, tune arm B on it only, run the held-out list once, and commit the numbers-only report under `specs/016-coding-agent/evaluation/` (M10)

## Later phases (not planned in detail)

- [ ] T044 [US11] The reference CLI `projectdavid-code` in the SDK package: pack the repository, run, stream the events, confirm, `git apply`; `--plan`, `--network`, `--model`, `--continue`; never commits or pushes; tests against a scripted deployment (FR-038, research D34)
- [ ] T045 Approve mode, explorer sub-runs, steering, and coding Runs that go on when their stream closes (M13)
- [ ] T046 [US11] The CLI's ACP mode (`projectdavid-code --acp`, ACP v1 through the protocol's Python SDK): sessions, the coding events as tool-call updates with diffs and output, plan and build as session modes, cancellation, and the diff applied through the editor's permission request and file writes; tests against a scripted ACP client (FR-038, research D35, M16)
- [ ] T047 Credentials for private registries and repositories, added by the egress proxy to requests for their own hosts (like Claude Code's network secrets), and a caching mirror in front of the default registries (research R10)
- [ ] T048 Responses API and Anthropic Messages adapters; provider keys on the route, hosted or self-hosted (M1, M15)
- [ ] T049 If VS Code, Cursor and Windsurf users need more than the ACP client extensions give: a VS Code extension over the CLI's event stream, published to the Marketplace and to Open VSX; tools that run on the user's own machine would need their own design (M16)

## Dependencies

- Phase 1 depends on nothing and can start at once. Phase 2a needs spec 014 (merged) and uses spec
  015's registry if it has landed. Phase 2b needs phase 2a. Phase 3 needs phase 2a. Phase 4 needs
  phases 1, 2a and 3 (phase 1 for arm A, phases 2a and 3 for arm B; both arms run without network).
  The CLI (T044) needs phase 2a, and phase 2b for `--network`; its ACP mode (T046) needs the CLI.
- Inside phase 1: T006 and T007 first; T008 to T012 and T014 then; T015 closes the pull request.
- Inside phase 2a: T017 first; T018, then T020 and T022, then T023 and T024; T028 after T024;
  T019, T021, T025 to T027 and T029 in parallel; T030 closes the pull request.
- Inside phase 2b: T031 first; T032, then T033 and T034; T035 to T037 in parallel; T038 closes the
  pull request.

## Follow-ups for the maintainer (research.md, section 7)

- Decided on 2026-12-17, in the review of this design or before it: M2 (402); M3 (OpenHands' names,
  after the audit); M4 (an allow-list, with the proposed default list, up to 20 owner names and the
  proposed rollout); M7 (the amendment of IX and VI in two steps, each a MAJOR version); M10 (the
  evaluation as proposed); M14 (compute and egress metered per session and charged once billing
  has a rate; the tariffs and the financial model are the maintainer's, the integration is planned
  jointly); M15 (managed, plus the deployment's own open models when the operator turns them on;
  provider keys later); M16 (an ACP mode of the CLI; a VS Code extension only if needed).
- Provided by the maintainer: M8, the capability data of each managed model (windows, caps and
  `stop`), from which phase 1 takes its values (T006, T013). Until it arrives, the windows are
  those of the provider's documentation or of a live check (research O18, O22); decided on
  2026-12-18: `stop` for the two Qwen text models and `context_length_exceeded` for an over-long
  input, with the hold released; still open are `stop` for the other models, the windows that are
  still rounded and the caps for coding agents (research M8).
- Open: M1 tenant provider keys on the hosted platform's route; M5 retention and size; M6 session
  limits; M9 reasoning text on the route (built as proposed, behind one constant); M11 condensation
  for ordinary Runs; M12 the allow-listed environments; M13 the later phases; M17 metering calls to
  the deployment's own models (found while building phase 1).
