# Implementation Plan: Inference accounting and credentials

**Branch**: `007-inference-accounting` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/007-inference-accounting/spec.md`

## Summary

Specify the Inference accounting and credentials bounded context as it exists on `dev` and make
its rules executable: 7 aggregate invariants on InferenceUsageAttempt, ProviderKey and
Credential and the process invariants PI-03 (dispatch once), PI-04 (honest recovery) and PI-09
(secret release), proved by 14 test functions and guarded by 16 required mutants. The code keeps
every rule today, so the context has no remediation tasks. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

Since then the OpenAI-compatible route of [016](../016-coding-agent/plan.md) added INV-INF-08 to
INV-INF-14 (2026-12-17 and 2026-12-18): 17 invariants, 38 test functions and 42 required mutants.
On 2026-12-19 running OpenHands against the route found that it refused the prompt cache key that
OpenHands sends with every request (GAP-52, closed the same day): 40 test functions and 44 required
mutants. The same day the coding agent's phase 3 found, while it proved its summary call accounted,
that the usage ledger refused every managed call of an Agent Mode Run, because only a supervisor
was ever bound to a run's accounting (GAP-54, high, closed the same day): the engine binds the
harness's actor when it opens the attempt, INV-INF-02 is restated, and the context has 43 test
functions and 47 required mutants (T012). Later that day the route gained OpenAI's Responses API
for Codex, which speaks nothing else (INV-INF-15, T013): 18 invariants, 53 test functions and 69
required mutants. On 2026-12-20 it gained Anthropic's Messages API for Claude Code, under a prefix
and a switch of its own (INV-INF-16, T014): 19 invariants, 64 test functions and 108 required
mutants. On 2026-12-21 the policy that the platform ships to the billing service was held to Core's
completion caps, so that a coding call on Auto is never refused for a ceiling (INV-INF-17, T015): 20
invariants, 67 test functions and 114 required mutants. The same day an independent review found
that the caller of a reply that is sent whole was never looked for, so a call to a local model ran
on for nobody and kept its slot: the route now asks at least once in every keepalive, and a caller
who has left ends the call (INV-INF-14, T016): 20 invariants, 71 test functions and 128 required
mutants. A second reading of the merged coding agent then found bodies whose JSON answered a plain
500 (GAP-70, low, closed the same day; T017): 20 invariants, 73 test functions and 133 required
mutants. On 2026-12-22 the first run of the suite on a MySQL server found that the revocation of a
provider key failed when it met a call that uses it (GAP-78, medium, closed the same day; T019): 20
invariants, 77 test functions and 135 required mutants. On 2026-12-23 prompt caching was asked for
([contracts/prompt-caching.md](contracts/prompt-caching.md)). The hosts that have it need no switch, but
all owners share one cache there, and what it stored was shown to nobody (GAP-88, medium, and GAP-90, low,
both closed the same day): every request to such a model begins with its owner's mark, and the compatible
routes show the written tokens (INV-INF-18, T020): 21 invariants, 83 test functions and 155 required
mutants. The same day an independent reading of the released code found five promises that did not hold at
their edges (GAP-109, GAP-112 and GAP-114 to GAP-116, all medium and closed the same day; INV-INF-09,
INV-INF-11 and INV-INF-12 restated; T021 to T025): 21 invariants, 94 test functions and 195 required mutants.
On 2026-12-18 the review of that pull request found that an erasure could delete the attempt of a
managed call that ran on after its caller left, and refused the call's end: the end of an attempt
admitted before the quarantine is now recorded while the erasure is pending, the erasure waits for
it, and the operator command `daemons/recover_inference_attempts.py` closes the attempt of a call
that died, with proof (PI-18 and GAP-50 belong to identity, [002](../002-identity-access/plan.md);
this context's part is T010).

On 2026-12-26 the context was read again, from `dev` at `e0e16e4`, with what a second developer had
added without the spec: managed model families and public names, images, reasoning effort, BYOK
resolution, output budgets, the billing bridge and its local provisioning. The documents now state it
(FR-022 to FR-035 and two contracts). Core unit tests prove most of it, the catalogue little: the
counts stay 21 invariants, 97 test functions and 201 required mutants. The shortfalls found are tasks
T029 to T040 (Phase 4), all closed since; T040 on 2026-12-30, after a measurement on both Kimi models (O52 of
016's research): what Core asked of Kimi's cache left a Run's history out of it.

By 2026-12-29 the catalogue held the rules of FR-022 to FR-034 (T034), what a hold must cover (INV-INF-26,
T041) and the local billing setup (INV-INF-30, T042). On 2026-12-30 the documents were compared with `dev` at
4607329a: a key rotation had been built for both keys that protect stored secrets, and no document said so but
the operator's runbook. On 2027-01-01 the documents for callers and operators were held against the code in the
same way: one page says how inference runs, and a proof runs its examples and those of the READMEs (INV-INF-32,
FR-038, T045). INV-INF-31 states the rotation (FR-037, T044): 34 invariants, 136 test functions and 256 required
mutants.

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: SQLAlchemy 2 services `inference_usage_service.py`,
`inference_usage_query_service.py`, `provider_key_service.py`, `credential_service.py`;
`cryptography` (Fernet) and `hmac`; routers `usage_router.py` and `provider_keys_router.py`;
schemas `usage_schema.py` and `provider_keys_schemas.py` from `projectdavid_common`; `httpx` for the
providers and the billing bridge; Pillow for the images of vision models; Redis for the in-flight
slots of the compatible routes

**Storage**: MySQL tables `inference_usage_attempts` (with check constraints for the usage
arithmetic, transport status and authority), `provider_keys`, `credentials`; the suite uses one
SQLite database per test bound to Core's `SessionLocal`, and a MySQL server for the requests that meet

**Testing**: pytest (`tests/invariants/test_inference_accounting.py`,
`tests/invariants/test_credentials.py`, `tests/invariants/test_openai_compat.py`,
`tests/invariants/test_managed_bridge_policy.py` and `tests/invariants/test_prompt_cache.py`), the
required kill list
(`python mutation/run_kill_list.py --context accounting`); what is not catalogued is proved by Core
unit tests in `apps/core/tests/unit` (spec, FR-022 to FR-031) and `packages/platform/tests`

**Target Platform**: the Core API container and the run worker that dispatches inference

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: at the baseline, the context's tests in a few seconds and its then 16 mutants
in well under a minute on 4 cores

**Constraints**: the baseline edited nothing under `apps/` or `packages/` (since the cutover,
changes land here); offline; encryption and fingerprint keys generated at test time (gitleaks runs
on every commit)

**Scale/Scope**: 3 aggregates, 34 invariants (31 aggregate, 3 process), 22 gaps (all closed)

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v1.8.0 (principle II rechecked on 2026-12-18; the other rows unchanged since v1.0.0), principle I
against v6.2.0 on 2026-12-23, the whole table against v8.0.0 on 2026-12-26 and against v8.3.0 on
2026-12-30, whose principle V asks that every key which protects stored secrets can be replaced.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-INF-02, INV-INF-03, INV-INF-05, INV-INF-06 enforced; foreign provider keys are not found; since 2026-12-19 an Agent Mode Run's calls are verified under the live harness actor of its own attempt (INV-INF-02 restated, GAP-54 closed); since 2026-12-23 no owner is served what another owner's request left in the prompt cache of a managed model (INV-INF-18, GAP-88 closed) |
| II Erasure fenced and durable | Passes, with a note | PI-03 enforced: accounting admission takes the quarantine fence; since 2026-12-18 the end of an admitted attempt is recorded while erasure is pending, and erasure waits for it (PI-18, owned by identity). A provider client that holds a caller's own key is closed five minutes after its last call (INV-INF-19, T029) |
| III Aggregates own their invariants | Passes | usage arithmetic held in the service and the database (INV-INF-01) |
| IV Evidence append-only and verifiable | Passes | attempt identity is immutable; observations are written once (INV-INF-02, PI-03, PI-04) |
| V Secrets never leave, errors say nothing | Passes | INV-INF-04, INV-INF-06, INV-INF-07, PI-09 enforced; keyed operations fail closed; a request that is refused as invalid is answered without what it carried (T033, GAP-174 closed), a revoked key leaves the provider clients (T029, GAP-170 closed), and both keys that protect stored secrets can be replaced without losing one (INV-INF-31) |
| VI Outbound access policy-gated | Not applicable | provider calls are made by the run worker, outside this context |
| VII One published language | Passes | no finding in this context |
| VIII Invariants are executable | Passes | 34 of 34 invariants proved, 256 required mutants; FR-035's rule is INV-RUN-08 of 005 |
| X Agent execution is explicit, bounded and durable | Passes | what a host's cache served and stored is recorded with each call and shown in the summaries (T036); since 2026-12-30 a Kimi Run's history is kept too (FR-035, T040; GAP-175 closed) |

## Project Structure

### Documentation (this feature)

```text
specs/007-inference-accounting/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # attempts, provider keys, credentials, their lifecycles
├── contracts/
│   ├── invariants.md        # generated: this context's invariants and mutants
│   ├── prompt-caching.md    # what a host's prompt cache serves, which models have one, what Core does for it
│   ├── managed-billing.md   # what Core asks of the operator's billing service
│   └── models-keys-and-usage.md  # model names, provider keys and usage routes
├── checklists/
│   └── requirements.md      # spec quality checklist
└── tasks.md                 # the baseline's tasks and what was found since
```

Research, the gap report and the quickstart are shared:
[001-platform-baseline](../001-platform-baseline/).

### Source Code (repository root)

```text
apps/core/src/api/entities_api/
├── services/inference_usage_service.py        # reserve_attempt, _validate_lineage, claim_attempt,
│                                              # finalize_attempt, recover_abandoned_attempt
├── services/inference_usage_query_service.py  # run usage summaries and the owner's usage reads
├── services/provider_key_service.py           # _fingerprint, resolve_for_inference, revoke
├── services/credential_service.py             # Fernet encryption, owner and kind checks, retired keys that still read
├── cli/rotate_credential_keys.py              # moves stored rows to new keys (INV-INF-31; runbook: apps/core/SECURITY.md)
├── services/inflight_limit.py                 # the owner's completions in flight (INV-INF-12)
├── clients/bedrock_models.py                  # the managed models: names, caps, windows, efforts, prompt_reuse
├── clients/bedrock_runtime_config.py          # the operator's endpoint and key file
├── clients/managed_billing_bridge.py          # admit, settle, reject (contracts/managed-billing.md)
├── clients/managed_vision.py                  # the checks of images and of a vision model's input
├── clients/inference_accounting_context.py, inference_usage.py, inference_usage_persistence.py  # the meter and the record of a call
├── clients/prompt_cache.py                    # owner_mark, mark_request (INV-INF-18)
├── clients/unified_async_client.py            # the one transport: the client cache, admission, the mark, settlement
├── orchestration/workers/bedrock/             # what a Run sends each managed family, its budget and effort
├── routers/inference_router.py                # POST /v1/completions: the Run route and the stateless mode, BYOK
├── services/openai_compat_service.py, openai_responses_service.py, anthropic_messages_service.py  # what a caller is shown
├── routers/usage_router.py
└── routers/provider_keys_router.py
apps/core/docs/inference.md                    # the reference for callers and operators (INV-INF-32)
packages/orm/src/projectdavid_orm/projectdavid_orm/inference_usage.py   # InferenceUsageAttempt
packages/orm/src/projectdavid_orm/projectdavid_orm/provider_keys.py     # ProviderKey
packages/common/src/projectdavid_common/schemas/provider_keys_schemas.py  # write-only secret
packages/platform/projectdavid_platform/billing_provisioning.py          # pdavid provision-billing (FR-032)
packages/platform/projectdavid_platform/managed_bridge_policy.dev.json   # the shipped policy (FR-020)
tests/invariants/test_inference_accounting.py  # the proofs (new)
tests/invariants/test_credentials.py           # the proofs (new)
tests/invariants/test_prompt_cache.py          # the proofs of INV-INF-18, beside those of INV-RUN-08 and INV-CNV-10
tests/invariants/mutation/kill_list_prompt_cache.yaml  # M-INF18-01 to M-INF18-20
tests/invariants/mutation/kill_list_upkeep.yaml  # M-INF31-01 to M-INF31-08
tests/invariants/mutation/kill_list.yaml       # M-INF-01 to M-INF-12, M-PI03-01, M-PI03-02, M-PI04-01, M-PI09-01 (new)
```

**Structure Decision**: the context's tests and mutants live in the shared suite under
`tests/invariants/`; the baseline read the production code and edited none of it.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
