# Tasks: Workload identity and metadata isolation

**Input**: [spec.md](spec.md), [plan.md](plan.md), [data-model.md](data-model.md)

Phases 1 and 2 are one pull request into `dev`. Phase 3 changes a running deployment and is its
operator's, after approval.

## Phase 1: the build

- [X] T001 [US1] The broker: identity from the kernel and the engine, per-workload sockets, short sessions (`workload_broker.py`) (INV-WLD-01)
- [X] T002 [US1] The SDK's client and `aws.config`, the Compose overlay (INV-WLD-01)
- [X] T003 [US1] Least-privilege roles and instance profiles in Terraform; the permission matrix (INV-WLD-02)
- [X] T004 [US2] The metadata guard: rules, units, verify timer, installer (INV-WLD-03)
- [X] T005 [US3] The purge service and Core's erasure paths: deletion, account erasure, purge daemons, failed uploads (INV-WLD-04, INV-WLD-05)
- [X] T006 [US4] The preflight, the deployment engine's use of it, the workflow's metadata check (INV-WLD-06)
- [X] T007 [US4] The interim mode and rollback (INV-WLD-03, INV-WLD-06)
- [X] T017 [US2] The firewall alone, and its preflight, on a host that runs no workload (INV-WLD-03, INV-WLD-06)
- [X] T008 [US5] Nothing changes without the overlays (INV-WLD-07)

## Phase 2: proofs and documents

- [X] T009 Invariants, tests and required mutants; the catalogue and contracts
- [X] T010 Lab run on a systemd host ([quickstart.md](quickstart.md)); the permission matrix against the IAM policy simulator
- [X] T011 The runbook, this spec, the storage module's note, the baseline's context map
- [X] T012 `verify_live_permissions.py` for the story's test-object checks
- [X] T018 [US1] Terraform: IAM paths and permissions boundaries, and the cutover's transition trust; the runbook changes the host's role last (FR-011, FR-014, INV-WLD-02)

- [X] T019 [US2] `retire-temporary-rules.sh` removes a temporary chain whose jump matches something, a destination for one: it deleted only a jump without a match, emptied the chain and stopped before IPv6 (INV-WLD-03; `test_a_temporary_block_is_removed_whole_and_only_while_the_guard_passes`; M-WLD03-07, M-WLD03-08) [done 2026-12-29]
- [X] T020 The checklist that the other contexts have ([checklists/requirements.md](checklists/requirements.md)), and the constitution check against v8.3.0 [done 2026-12-30]
- [X] T021 [US1] The API's right to ask for the roles that owners make in their own AWS accounts: a policy of its own behind the Terraform variable `connect_owner_accounts`, off by default, that asks for an external ID and denies every role of the deployment's account; the permission matrix knows roles with and without an external ID ([009](../009-tool-integration/spec.md), T039; FR-004, INV-WLD-02 restated; M-WLD02-12 to -15) [done 2026-12-30]

## Phase 3: the cutover (operator, after approval; the runbook's steps)

These boxes stay open here whatever a deployment has done: which hosts were changed, and when, is their
operator's record.


- [ ] T013 Recovery point; apply the identities, the workload roles trusting the host's present role too (step 1)
- [ ] T014 Install the broker; recreate the two services with the overlay; check with test objects (steps 2, 3)
- [ ] T015 Load the guard; set the metadata options; change the host's role; end the transition; preflight (steps 4 to 7)
- [ ] T016 Other hosts; remove the storage policy from the old role and revoke its sessions; rotate what it could read; verify backups (steps 8, 9)
