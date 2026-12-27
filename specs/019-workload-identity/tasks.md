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

## Phase 3: the cutover (operator, after approval; the runbook's steps)

- [ ] T013 Recovery point; apply the identities in interim; move the host to its new role (steps 1, 2)
- [ ] T014 Install the broker; recreate the two services with the overlay; check with test objects (steps 3, 4)
- [ ] T015 Remove the host role's data access; load the guard; set the metadata options; preflight (steps 5 to 7)
- [ ] T016 Management-only profiles for the other hosts; remove the storage policy from the old role and revoke its sessions; rotate what it could read; verify backups (steps 8, 9)
