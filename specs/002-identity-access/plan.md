# Implementation Plan: Identity and access

**Branch**: `002-identity-access` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-identity-access/spec.md`

## Summary

Specify the Identity and access bounded context as it exists on `dev` and make its rules
executable: 9 aggregate invariants on User, ApiKey and AccountErasure and the erasure process
invariant PI-02, proved by 28 test functions (19 in `test_iam.py`, 9 more for INV-IAM-08 on
the routes of the other contexts) and guarded by 45 required mutants. Two invariants were not
kept at the baseline
(GAP-05, GAP-10); they became remediation tasks and were closed on 2026-12-12, GAP-05 in
`apps/core` and GAP-10 in `apps/core` and `packages/services`. The shared method is recorded in
[001 research](../001-platform-baseline/research.md).

Since then the context gained INV-IAM-10 (the bearer key of the OpenAI-compatible routes,
2026-12-17) and the process invariant PI-18 (2026-12-18): erasure deletes nothing while an
inference call admitted before the quarantine has not ended, the end of such a call is recorded
while erasure is pending, and only proof closes a call that died. PI-18 closes GAP-50 (medium),
raised in the review of the coding agent's first pull request, once managed calls ran on after
their caller left. On 2026-12-22 INV-IAM-11 followed (the check of a key holds up no other request),
which closes GAP-77 (medium), and the meetings of two requests on a MySQL server, which closed GAP-78
(medium). On 2026-12-23 INV-IAM-12 followed (the hash of the service's own key is computed once),
which closes this context's part of GAP-83 (medium). The context now has 14 invariants, proved by 54
test functions and guarded by 75 required mutants.

On 2026-12-26 a brownfield pass read the code again (`dev` at e0e16e4), described what the
artifacts had left out (self-service and administrator routes, provisioning, what an erasure
removes and keeps) and found five shortfalls, proposed as GAP-150, GAP-154, GAP-157, GAP-158 and
GAP-159 with INV-IAM-13 to INV-IAM-16; the work is Phase 13 of [tasks.md](tasks.md). GAP-150,
GAP-154, GAP-157, GAP-158 and GAP-159 were closed the same day; with them, INV-IAM-15 and
INV-IAM-17 the context has 19 invariants.

Since 2026-12-29 an erasure also waits until the coding agent's two proxies have confirmed that they dropped
the account's access. The rule is INV-COD-59 of [016](../016-coding-agent/plan.md); this context's part is the
order of the steps in `account_erasure.py` (FR-021, Phase 15 of [tasks.md](tasks.md)).

Since 2026-12-31 an administrator can close the access of one account and open it again without deleting
anything (FR-022, INV-IAM-18, Phase 16 of [tasks.md](tasks.md)), which closes GAP-263 (medium).

Since 2027-01-01 an administrator can also end the protected key that a Portal holds for an account (FR-003,
INV-IAM-03, Phase 17). A Portal that has to replace such a key could make a new one before, and the old one went on
working for good.

Since 2027-01-02 a process remembers every key that it has checked, where it remembered the service's own alone
(FR-014, INV-IAM-12 restated, Phase 18). `_is_key_of` keeps a fingerprint of it for its stored hash, and the row is read
at every request as before. Why it is a fingerprint, and why nothing ends with time alone: 001 research D14.

## Technical Context

**Language/Version**: Python 3.12 for the suite; Core runs on Python 3.11 and 3.12

**Primary Dependencies**: FastAPI dependencies (`dependencies.py::get_api_key`), passlib/bcrypt
for key hashes, SQLAlchemy 2; Core's own `serializers.py` (`UserUpdate`) and
`projectdavid_common` (`users_schema.py`, `api_key_schemas.py`)

**Storage**: MySQL tables `users`, `api_keys`, `account_erasures` (`projectdavid_orm`); the suite
uses one SQLite database per test bound to Core's `SessionLocal`, and a MySQL server for the
requests that meet

**Testing**: pytest (`tests/invariants/test_iam.py`, and `test_mysql_meetings.py` with a server),
strict xfail for gaps, the required kill list (`python mutation/run_kill_list.py --context identity`)

**Target Platform**: the Core API container

**Project Type**: web service (one bounded context of Core)

**Performance Goals**: the context's tests in a few seconds (bcrypt dominates); its 45 mutants in
about a minute on 4 cores (measured 2026-12-12: 65 seconds)

**Constraints**: the baseline edited nothing under `apps/` or `packages/`, and the convergence
tasks edit `apps/core` with the maintainer's approval; offline; key secrets are generated at run
time, never committed

**Scale/Scope**: 3 aggregates, 20 invariants (18 aggregate, 2 process), 13 gaps (12 closed, GAP-223 open in part);
upstream of every other context

## Constitution Check

*GATE: checked against [.specify/memory/constitution.md](../../.specify/memory/constitution.md)
v8.0.0, from dev at e0e16e4 (2026-12-26), and again v8.3.0 on 2026-12-30, whose principle II names what an
erasure waits for outside the database; it passes.*

| Principle | Today | Evidence |
|---|---|---|
| I Tenant isolation | Passes | INV-IAM-08 enforced (GAP-10 closed 2026-12-12) and authentication itself (INV-IAM-02); a thread's answer gives no other user's profile (INV-IAM-14), and what an erasure keeps belongs to nobody (INV-CNV-01, INV-AGT-01) |
| II Erasure fenced and durable | Passes | PI-02, INV-IAM-04, INV-IAM-05, INV-IAM-13, INV-IAM-16 and PI-18 enforced (GAP-50, GAP-78, GAP-150, GAP-157 and GAP-159 closed); an erasure waits for the proxies that hold the account's access (INV-COD-59 of 016) |
| III Aggregates own their invariants | Passes | INV-IAM-07 and INV-IAM-09 enforced; GAP-05 (medium, profile updates acknowledged and dropped) closed 2026-12-12 |
| IV Evidence append-only and verifiable | Not applicable | the receipt is state, not evidence |
| V Secrets never leave, errors say nothing | Passes | hash-only key storage (INV-IAM-01); protected keys never revealed, and ended by an administrator alone (INV-IAM-03); what a process remembers of a key that it checked is a fingerprint under a secret of its own, which says nothing of the key and counts only for the hash in its row (INV-IAM-12) |
| VI Outbound access policy-gated | Not applicable | no outbound access |
| VII One published language | Passes | every route is mounted once, so the published schema has no duplicate operation id |
| VIII Invariants are executable | Passes | 20 of 20 catalogued invariants proved, 135 required mutants |
| IX to XI | Not applicable | no untrusted code, agent loop or tool authority in this context |

The baseline was allowed to fail principles I and III here because it described existing
behaviour; each failure is a gap with a task in [tasks.md](tasks.md). Principle III passed
when GAP-05 closed and principle I when GAP-10 closed; the failures of 2026-12-26 are tasks of
Phase 13.

## Project Structure

### Documentation (this feature)

```text
specs/002-identity-access/
├── spec.md                  # what the context promises
├── plan.md                  # this file
├── data-model.md            # User, ApiKey, AccountErasure, the quarantine flow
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
├── dependencies.py                      # get_api_key: admission (INV-IAM-02, PI-02)
├── serializers.py                       # UserUpdate, ADMIN_ONLY_USER_FIELDS (INV-IAM-07, INV-IAM-09)
├── routers/users_router.py              # create_user, get_user, update_user, delete_user (erasure)
├── routers/api_key_router.py            # self-service keys, GET /auth/validate-key
├── routers/admin_router.py              # /v1/admin: provision, keys for users, protection, protected resources
├── routers/files_router.py              # generate_signed_url (INV-IAM-08)
├── routers/inference_router.py          # completions: authenticate, then look the run up (INV-IAM-08)
├── daemons/purge_orphaned_threads.py    # deletes threads without an owner, after the erasure (INV-IAM-16)
└── services/
    ├── admin_provisioning_service.py    # ensure_user_api_key (INV-IAM-15)
    ├── account_access.py                # look, suspend, reopen (INV-IAM-18)
    ├── api_key_policy.py                # read-only keys (015)
    ├── api_key_service.py               # create_key, protected-key guards
    ├── erasure_state.py                 # subject_hash, require_mutable_user
    ├── account_erasure.py               # begin_erasure (quarantine), erase_user
    ├── coding_revocations.py            # what the proxies are told to drop, until they confirm it (016: INV-COD-59)
    ├── erasure_content.py               # what an erasure keeps and removes of what is shared (INV-IAM-13, INV-IAM-16)
    ├── user_service.py                  # update_user, PROFILE_FIELDS (INV-IAM-09)
    ├── runs_service.py                  # _assert_owner, the checks at run admission (INV-IAM-08)
    ├── threads_service.py               # _assert_owner, _is_reader (INV-IAM-08)
    ├── message_service.py               # _assert_thread_owner, _assert_message_owner (INV-IAM-08)
    ├── assistants_service.py            # _assert_owner, sharing and unsharing (INV-IAM-08)
    ├── mcp_registration_service.py      # _assert_assistant_owner (INV-IAM-08)
    └── native_execution_service.py      # assert_assistant_access (INV-IAM-08)
packages/services/src/projectdavid_services/services/file_service.py   # _owned_by (INV-IAM-08)
packages/orm/src/projectdavid_orm/projectdavid_orm/models.py           # User, ApiKey, AccountErasure
tests/invariants/test_iam.py             # the proofs (new)
tests/invariants/mutation/kill_list.yaml # M-IAM-01 to M-IAM-43, M-PI02-01, M-PI02-02 (new)
apps/core/tests/unit/test_user_profile_update.py   # PUT /v1/users/{id} over HTTP: stored or refused (GAP-05)
```

**Structure Decision**: the baseline read the production code and never edited it; the context's
tests and mutants live in the shared suite under `tests/invariants/`. The Core unit test file
exists because the suite calls the route as a function (parsing the body with the route's own
model), while these tests send real HTTP requests through FastAPI.

## Complexity Tracking

No violations to justify beyond the shared decisions in
[001 plan](../001-platform-baseline/plan.md#complexity-tracking).
