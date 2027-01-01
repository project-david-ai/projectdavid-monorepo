# Tasks: Agent configuration

**Input**: Design documents from `/specs/004-agent-configuration/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). The
baseline registered no gap for this context; Phase 2 keeps the rules held as the code changes and
records GAP-26, which a later run found and closed.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US3)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-AGT-01 to INV-AGT-04 under context `agent` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove owner-only management and soft deletion (INV-AGT-01) in `tests/invariants/test_assistants.py`
- [X] T003 [P] [US2] Prove the protected playground assistant and the reserved id namespace (INV-AGT-02, INV-AGT-03) in `tests/invariants/test_assistants.py`
- [X] T004 [P] [US3] Prove that generic updates preserve MCP-managed tools (INV-AGT-04) in `tests/invariants/test_assistants.py`
- [X] T005 Required mutants M-AGT-01 to M-AGT-05 in `tests/invariants/mutation/kill_list.yaml`
- [X] T006 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 4 invariants proved by 6 test functions, 5 of 5 mutants killed, no gap.

## Phase 2: Keep the rules held

- [X] T007 When GAP-10 is fixed ([002 tasks](../002-identity-access/tasks.md), T008), move the 403 assertions for shared users and strangers in `tests/invariants/test_assistants.py` to 404 in the same change [done 2026-12-12: a stranger is told what a missing assistant is told, word for word; a shared user keeps 403 because they can already see the assistant; two new proofs, `test_only_an_owner_learns_whether_a_user_to_share_with_exists` and `test_an_assistant_that_is_not_shared_cannot_be_used_or_configured_by_anyone_else`] (001: T031)
- [X] T008 MEDIUM [US2] GAP-26: create the Playground assistant on Auto max tokens, not on the column's default of 2048 that counts a thinking model's hidden reasoning [done in `apps/core`, 2026-12-14: `bootstrap_playground_assistant` creates the row with `max_tokens=null()` as `create_assistant` already does for an explicit Auto; `test_the_playground_assistant_starts_on_auto_max_tokens` fails on the code from before the fix (the stored value is 2048), M-AGT-06 and M-AGT-07] (INV-AGT-05) (001: T057)
- [X] T009 Decide whether the Playground assistants stored with 2048 before T008 move to Auto by a data migration, or keep their value until their owner clears it [decided 2026-12-27: they keep their value until their owner clears it; no migration, which would change a value that an owner may have chosen on purpose]

## Dependencies and execution order

- Phase 1 is complete; T007 landed with the GAP-10 fix on 2026-12-12 and T008 with the GAP-26 fix
  on 2026-12-14. T009 was decided on 2026-12-27. Phase 3 is open; T011 goes with
  [002 tasks](../002-identity-access/tasks.md) T025.

**Checkpoint (2026-12-12, non-disclosure)**: GAP-10 closed. 4 invariants proved by 8 test
functions, 5 of 5 mutants killed (M-AGT-01 was rewritten against the moved lines), no gap; the
identity mutants M-IAM-34 to M-IAM-39 guard the assistant checks.

**Checkpoint (2026-12-14, Auto max tokens)**: GAP-26 closed. 5 invariants proved by 10 test
functions, 7 of 7 mutants killed (M-AGT-06 and M-AGT-07 are new), no open gap.

## Phase 3: Convergence (2026-12-26)

From dev at e0e16e4. The GAP ids and `INV-AGT-06`, `INV-AGT-07` are proposals: the task that
names one also registers it (`tests/invariants/gaps.yaml`, `invariants.yaml`, the gap report),
with its test and required mutant. Each finding was reproduced on a SQLite database through the
production services or routes unless the task says "by reading". Paths are under
`apps/core/src/api/entities_api/`. The erasure fence that the assistant writes lack (GAP-157) is
[002](../002-identity-access/tasks.md)'s T026.

- [X] T010 HIGH [US4] GAP-152, FR-008: one `PUT /v1/assistants/{id}` with an explicit null breaks an assistant. `{"temperature": null}`, and the same for `top_p`, `response_format` and `max_turns`, answers 500 after the NULL was committed (`services/assistants_service.py:657-665` sets every key that was sent); from then on the assistant's read, the owner's whole list and every Run that reads it fail. `{"model": null}` answers 200 and breaks its Runs; `name` and the five flags answer 500 instead of 422; `users`, `vector_stores` and `tools` null remove every share, store and tool. Done when: a null is refused with 422 for every field that cannot be empty and nothing is stored, what null does for `users`, `vector_stores` and `tools` is stated in the schema (recommended: refused; an empty list empties), rows that already hold such a NULL are repaired or read with the default, and a test over every field of `AssistantUpdate` (proposed INV-AGT-06) with a required mutant holds it. [done in `apps/core`, 2026-12-26: GAP-152 and INV-AGT-06, `NEVER_NULL` (422) and `READ_WITH` in `services/assistants_service.py`; refused in Core, so no release of the shared schema is needed; M-AGT06-01, M-AGT06-02]
- [X] T011 HIGH [US1] GAP-151, FR-010, INV-AGT-01: when the owner of a shared assistant is erased, every user it was shared with becomes its owner: they read its instructions, which they could not before, rewrite them, change the shares and delete it. The foreign key empties `owner_id` and the back-fill fallback admits any associated user (`services/assistants_service.py:323`, the legacy branches of the summaries `244-262` and of the list `767-775`, `services/assistant_access.py:41-45`). Done when: an assistant without an owner is read, changed, shared and deleted through the management API by nobody (whether it may still run for those it was shared with is decided with 002 T025), rows from before `owner_id` are back-filled by a migration before the fallback goes, and a test that erases the owner of a shared assistant holds it with a required mutant that restores the fallback. [done in `apps/core`, 2026-12-26: GAP-151, the fallbacks are gone and migration 5c2e9a1f7b34 back-fills `owner_id` where it is certain; the users of a share may still run it; M-AGT01-01, M-AGT01-02, M-AGT-01 rewritten]
- [X] T012 MEDIUM [US4] GAP-156, FR-009: accepted fields are dropped. `webhook_url` and `webhook_secret` are in both schemas and no column; create drops them and update even echoes `webhook_url` in its 200 (`packages/common/src/projectdavid_common/schemas/assistants_schema.py`, `services/assistants_service.py:405-446, 657-665`); a `users` list drops the ids that name no user (`assistants_service.py:690-696`), and a `vector_stores` list the ids that are not the caller's (`assistants_service.py:697-708`, by reading), so a mistyped id removes a share or a store without a word. Done when: the webhook fields are stored or leave the schemas and the SDK, a share or store list with such an id is refused and changes nothing (answering alike for a foreign and a missing id, INV-AUT-06), and a test (proposed INV-AGT-07) with a required mutant holds it. [done 2026-12-26: GAP-156 and INV-AGT-07; the webhook fields left the schemas and Core refuses them from older releases; a `users` list with an unknown id answers 422; no vector store list is kept (there is no link table), so every non-empty one answers 422]
- [X] T013 LOW [US1] two requests at once answer 500: a creation with the same client-chosen id as another, and a second identical share, end in the unique key's error (`services/assistants_service.py:394-447, 858-861`; by reading). Done when: the second creation answers as a creation of a taken id does, the second share succeeds without a change, and a MySQL meeting covers both. [done 2026-12-26: a creation answers the unique key's error like a taken id; the share was already in turn behind the erasure fence; INV-AGT-03 restated, `test_mysql_meetings.py`, M-AGT03-01 and M-AGT03-02]

## Phase 4: an assistant for the Playground's coding tasks (2027-01-01)

- [X] T014 MEDIUM [US2] FR-002, INV-AGT-02 restated: give each owner a second protected assistant, for the coding tasks that the Playground starts. `PlaygroundBootstrapRequest.kind` names it, `playground_assistant_id` derives its id, and every place that knew one protected id knows both: reading and changing it, its MCP tools, the list of summaries (only for a client that asks, so that one from before this change finds what it expects) and the inventory of an account's protected resources. The SDK names the kind only where it is not the chat's, which an older Core accepts. A Core without this change answers `kind` with 422. An image that is built by hand, with a common package from before it, still opens the chat's. 5 new test functions in `test_assistants.py`, one in the SDK's `test_core_contracts.py`, one in `test_research_assistant_inventory.py`; 14 required mutants (M-AGT02-01 to -14) [done 2027-01-01] (001: T249)

## Phase 5: what a list of assistants says (2027-01-01)

- [X] T015 LOW [US1] FR-011, INV-AGT-01 extended: say in an assistant's summary whether it has the coding tool, so that a client that lists its agents can tell the coding ones apart without reading each of them. `AssistantSummary.coding` is asked of the database (`services/assistants_service.py::_HasCodingTool`, `JSON_CONTAINS` on MySQL), so a page still reads no tool's schema. Additive: a client that does not know the field loses nothing, and a Core without it leaves the field out. 1 new test function in `test_assistants.py` and the same on a MySQL server in `test_mysql_assistants.py`; 4 required mutants (M-AGT01-03 to -06, the last two on MySQL) [done 2027-01-01] (001: T251)
