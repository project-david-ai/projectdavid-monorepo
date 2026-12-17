# Tasks: Coding agent

**Input**: Design documents from `/specs/016-coding-agent/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: requested for every phase that builds code (every proposed invariant needs a test and a
required mutant when it is catalogued).

**Organization**: Phase 0 is this change: the design, done. Phases 1 to 4 are the five pull requests
of [plan.md](plan.md) (phase 2 is two: 2a and 2b), each into `dev`, each green, none merged by its
author. This context is not catalogued yet, so it has no Convergence phase: the context `coding` and
its rules enter the catalogue in phase 2a (T016) and phase 2b (T028), and the phase 1 rules enter
the contexts `identity` and `accounting` (T014). The cross-context order in
[001 tasks](../001-platform-baseline/tasks.md) is updated by the phase that catalogues each rule. The
follow-ups at the end are the maintainer's decisions M1 to M14 of [research.md](research.md); none
blocks phase 1.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US8)

## Phase 0: Design (this change, done)

- [X] T001 Verify on `dev` at `cb63f42` the facts the design rests on, each with a command that reproduces it (research.md, section 2)
- [X] T002 Read the outside facts: OpenHands' tools, condenser and message shape, the licences of OpenHands, OpenCode and SWE-bench, the Claude Agent SDK's terms, the condensation evidence, the model cards, the SWE-bench harness, the OpenAI client's retries, Claude Code's cloud environments and gVisor's host socket flag (research.md, section 3)
- [X] T003 Write spec.md (8 user stories, 32 requirements, 10 success criteria), plan.md (constitution check, the proposed amendment of IX and VI in two steps, the five pull requests), data-model.md, quickstart.md and the contracts of each phase, egress-and-abuse.md included
- [X] T004 Write the proposed rules (INV-IAM-10, INV-INF-08 to 12, INV-COD-01 to 17, PI-16) and the proposed gap PG-01, each with its planned proof and required mutants (contracts/proposed-invariants.md)
- [X] T005 Record the decisions D1 to D28, the maintainer items M1 to M14 and the risks R1 to R11 (research.md); revise the design for the allow-listed network decided on 2026-12-17 (D17, M4)

## Phase 1: the OpenAI-compatible route (US1, US2, US3; one pull request)

- [ ] T006 [US1] Add a context window, a fixed `created` value and tool and reasoning-effort support to each entry of `clients/bedrock_models.py`, from the providers' model cards; leave the window out where it is not verified (M8)
- [ ] T007 [US3] Key dependency for the new routes: `Authorization: Bearer` or `X-API-Key`, the one key check, the same-key rule, one fixed refusal (INV-IAM-10)
- [ ] T008 [US1] Request model and checks: honoured, accepted and not applied (named in `X-ProjectDavid-Ignored-Params`), refused with 400 naming the parameter; text parts joined; tool results that answer no call refused (INV-INF-11)
- [ ] T009 [US2] Per-owner completions in flight, a Redis counter with an expiry; every limit checked before the claim (INV-INF-12)
- [ ] T010 [US2] The accounted call through the managed transport with no Run; translation into `chat.completion.chunk` frames; `[DONE]` only after settlement; the error frame; keepalive comments; the non-streamed body only after settlement (INV-INF-09)
- [ ] T011 [US1] `GET /v1/models` and `GET /v1/models/{model}` (INV-INF-08)
- [ ] T012 [US3] One log line per request with no content; the canary test over logs and tables (INV-INF-10)
- [ ] T013 [US2] Confirm with the provider whether `stop` is honoured, which error code an over-long input gets, and the exact windows (M8); record the answers in research.md
- [ ] T014 Catalogue INV-IAM-10 in `identity` and INV-INF-08 to 12 in `accounting`: catalogue entries, specs 002 and 007 (spec.md, data-model.md), `tests/invariants/test_openai_compat.py`, required mutants, rendered contracts, the kill list
- [ ] T015 [P] Run the official OpenAI Python client and OpenHands end to end against a test deployment (SC-001)

## Phase 2a: coding tools in gVisor sessions, no network (US4, US5; one pull request)

- [ ] T016 Apply step 1 of the amendment (principle IX's unit of disposal) and the sentence in principle X from plan.md, with the Sync Impact Report; catalogue the context `coding` (spec 016, aggregates CodingWorkspace, WorkspaceSession, ContextCondensation) with INV-COD-01 to 11 and PI-16
- [ ] T017 [US5] Isolation seam: a session launch kind (a long-lived sentry with an interactive guest process; closing kills every process) beside the one-script launch; gVisor only (INV-COD-02)
- [ ] T018 [P] [US5] Environments: `CODING_ENVIRONMENTS`, the `standard` root with `ripgrep` and without network utilities, `HOME` under the private `/tmp`, refusal of a missing or writable root, or of one that holds a socket file, at start-up
- [ ] T019 [US4] Guest helper: the shell on a terminal (timeouts, the no-output return, input, control keys, reset, the output cap) and the file editor (view, create, str_replace, insert; atomic writes; paths resolved in the guest) (INV-COD-03, 06, 08)
- [ ] T020 [P] [US4] Workspace store and routes: import in a sandbox, the baseline, the undo history on the host, export of a diff or an archive through the Files service, delete, the retention sweep, thread deletion, and the coding workspace root added to the sandbox's account drain (INV-COD-03, 04)
- [ ] T021 [US5] Session manager: one live session per workspace keyed by attempt, the closing reasons, the per-owner limit, the idle and lifetime sweeps, the CPU rate where cgroups are used and the CPU-time budget measured on the sandbox's host processes (INV-COD-05, 06)
- [ ] T022 [US5] Admission by attempt: the coding token (Run, attempt, Action, scope), Core's check under the Run's row lock, values from the Run's snapshot, and the harness hook that closes the session when the attempt ends (INV-COD-05, PI-16)
- [ ] T023 [US4] Core: the `coding` tool type (explicit mode, Agent Mode, environment), the two definitions and the instruction block, the coding mixin, the platform names (or spec 015's registry), the cut-off rule and the completion budget default (INV-COD-01, 07, 09, 11; FR-021)
- [ ] T024 [P] [US4] Record: the `coding_session_opened`, `coding_session_closed` (with `cpu_seconds`) and `coding_call_finished` events and their detail keys in the ledger's allow-list (INV-COD-10)
- [ ] T025 [P] Read-only audit of Assistants whose own functions are named `terminal` or `file_editor`, before the names are activated (M3, R1)
- [ ] T026 [P] SDK: the workspace methods (spec 012)
- [ ] T027 Tests: `tests/invariants/test_coding_agent.py`, the real-runtime probes inside a session, required mutants; measure a session's start-up, memory, CPU and density as spec 013's benchmarks did (M6)

## Phase 2b: allow-listed network for sessions (US8; one pull request)

- [ ] T028 Apply step 2 of the amendment (principles IX and VI) from plan.md, with the Sync Impact Report; catalogue INV-COD-14 to 17 in `coding`; update spec 009 (the outbound policy's new caller) and spec 013 (the session's socket)
- [ ] T029 [US8] The egress proxy container: its image (Core's outbound policy module included), its network (outbound internet only, no route to the platform's networks, host rules that refuse private, link-local and metadata ranges), the CA files, and per-session sockets opened and removed at the sandbox service's request (INV-COD-14)
- [ ] T030 [US8] The proxy's checks in the order of contracts/egress-and-abuse.md, section 3: the list before resolution, IP literals and plain HTTP refused, TLS ended with the deployment CA, the `Host` check, no upgrade, downloads only with the git fetch exception, credentials refused and cookies removed, principle VI's policy with pinning (reusing `outbound_network_policy`), verified TLS upstream, redirects handed to the client, the fixed texts (INV-COD-15, 16)
- [ ] T031 [US8] Bounds and record: requests per minute, connections, bytes each way, time per request; one log line per request without path, query, header value or body; the session's totals in `coding_session_closed`; the switch and the owner gates (INV-COD-17)
- [ ] T032 [P] [US8] Session side: the `network` and `allowed_hosts` fields and their 422 refusals, the EgressPolicy in the admission answer, the socket mounted alone at `/run/egress` with `--host-uds=open` for sessions with network only, the guest relay and the proxy and CA variables, the instruction block's network sentence, the refused-requests fact line, `[network: not available]`
- [ ] T033 [P] [US8] The default host list and the deny list (contracts/egress-and-abuse.md, section 5), reviewed by the maintainer (M4)
- [ ] T034 Tests: `tests/invariants/test_coding_egress.py` (the decision table, a counting resolver), the network probes inside a real session (contracts/egress-and-abuse.md, section 8), the log canary, required mutants; measure installs and clones against the bounds and adjust the defaults (M4, M6)

## Phase 3: condensation for coding Runs (US6; one pull request)

- [ ] T035 [US6] The budget from the registry's window, the measured size from the provider's reported prompt size and an estimate, the trigger and the target (contracts/context-condensation.md, section 1)
- [ ] T036 [US6] Masking with a recorded boundary; the summary call (accounted, linked to the Run), the summary message with the reserved metadata key and its `context_summarised` event; the trust check; the fallback; `context_exhausted` (INV-COD-12, 13)
- [ ] T037 Catalogue INV-COD-12, INV-COD-13 and PG-01 (an open gap of `runs` with a strict expected failure for ordinary Runs); tests over a replayed 300-turn transcript; required mutants

## Phase 4: the comparison (US7; one pull request)

- [ ] T038 [US7] `tools/eval/swebench/`: the seeded, stratified instance lists, a driver per arm, the predictions writer, the usage collector and the report; unit tests of the pure parts under `tools/tests/`
- [ ] T039 [US7] Run the development list, tune arm B on it only, run the held-out list once, and commit the numbers-only report under `specs/016-coding-agent/evaluation/` (M10)

## Later phases (not planned in detail)

- [ ] T040 Approve mode, explorer sub-runs and steering (M13)
- [ ] T041 Credentials for private registries and repositories, added by the egress proxy to requests for their own hosts (like Claude Code's network secrets), and a caching mirror in front of the default registries (research R10)
- [ ] T042 Responses API and Anthropic Messages adapters; tenant provider keys on the route (M1)

## Dependencies

- Phase 1 depends on nothing and can start at once. Phase 2a needs spec 014 (merged) and uses spec
  015's registry if it has landed. Phase 2b needs phase 2a. Phase 3 needs phase 2a. Phase 4 needs
  phases 1, 2a and 3 (phase 1 for arm A, phases 2a and 3 for arm B; both arms run without network).
- Inside phase 1: T006 and T007 first; T008 to T012 then; T014 closes the pull request.
- Inside phase 2a: T016 first; T017, then T019 and T021, then T022 and T023; T018, T020 and T024 to
  T026 in parallel; T027 closes the pull request.
- Inside phase 2b: T028 first; T029, then T030 and T031; T032 and T033 in parallel; T034 closes the
  pull request.

## Follow-ups for the maintainer (research.md, section 7)

- M1 tenant provider keys on the route; M2 402 or 429; M3 the tool names; M4 network for sessions
  (decided: an allow-list; open: the default list, owners' additions, the rollout); M5 retention and
  size; M6 session limits; M7 the amendment of IX and VI and its versions; M8 the windows and
  `stop`; M9 reasoning text on the route; M10 the evaluation's size, cost and margin; M11
  condensation for ordinary Runs; M12 the allow-listed environments; M13 the later phases; M14
  billing of a session's compute and egress.
