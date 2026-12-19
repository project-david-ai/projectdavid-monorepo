# Core storage billing pilot (development only)

Portal requires migration 0020. Core requires the updated, unreleased
c5e3a9138b72 migration with MEDIUMTEXT proposals and the terminated phase.
Check actual table definitions on databases that previously ran a pilot revision.
Do not drop or reset billing evidence to upgrade a pilot database.
Nothing enrolls automatically. Existing owners and unmetered legacy stores
remain unchanged. Never enable on production or enroll a real customer yet.

- Core owns the inventory/event stream and the user-row lock. A positive event
  for an enrolled owner requires an exact, unique grant from Portal. The
  proposal journal commits independently, before network I/O, using a bounded
  second DB connection without FK locks. An uncertain outcome blocks further
  growth until reconciled. A rejection is sent only after checking the
  committed event stream under the canonical owner lock and durably fencing
  the authorization. A positive receipt is sent only from committed SQL.
- Raw pilot writes reserve before Qdrant upsert, and the same immutable point
  identity is used in the physical write and SQL receipt. Native document
  processing still stages hidden generations before exact byte authorization.
- Query checks funded access under the owner lock before and after Qdrant.
  Enrolled owners cannot query unmarked legacy points. The funding cutoff uses
  the database clock, independent of Portal availability.
- Each coordinator step commits independently under the owner lock.
  Drain known expiries first, forward events in order, attest funded hour
  boundaries, settle midnight boundaries, and durably reserve/activate renewal
  before forwarding confirmation. 402 does not release uncertain money.
- Local transport activation requires VECTOR_STORAGE_BILLING_TRANSPORT=1,
  VECTOR_INVENTORY_SHADOW=1, VECTOR_STORAGE_BRIDGE_URL and a dedicated absolute
  VECTOR_STORAGE_BRIDGE_SECRET_FILE. HTTPS required unless isolated development
  explicitly sets VECTOR_STORAGE_ALLOW_DEV_HTTP=1. The Portal peer must also
  enable its independent vector bridge. No production env/compose changes.
- For controlled development activation, run the operator module
  `python -m src.api.entities_api.daemons.reconcile_vector_storage_billing OWNER --enroll-empty`
  for never-used owners. For existing owners, use `--enroll-existing` with
  QDRANT_URL configured. This validates the inventory and physical locators,
  rejects unmarked points, and records the owner and store boundaries.
  Activation fences reads and growth until the first successful renewal.
  A 402 leaves the inventory intact and unfunded. No history is billed.
- Without flags, the command reconciles one step. Use `--no-renew` to drain
  evidence without starting another hour. Supervisor runs `--serve` with work
  disabled unless VECTOR_STORAGE_BILLING_AUTOMATION=1, transport and shadow
  are all enabled. Every 30 seconds it scans enrolled owners in pages of
  100 and processes at most 32 steps per owner. Errors defer that owner.
- Publish storage prices without a separate customer opt-in workflow.
  Internal enrollment binds the payer to inventory and establishes the first
  funded interval. Publishing prices does not activate legacy accounts.
- Enrolled raw batches use one ordered proposal, one funding grant and one
  SQL transaction. Reconciliation checks the full list before acknowledgement.
- On authorized erasure, Core drains the immutable stream through the original
  quarantine cutoff. Portal requires a pending erasure, zero inventory and no
  unresolved grants before posting the final partial-day debit. A lost reply
  replays the same receipt. Core keeps physical cleanup blocked until the
  close is acknowledged. Existing worker and request drain checks still apply.
  Portal detaches settled storage accounts with residual credit and preserves
  financial evidence. No automatic refund or transfer is issued.
- The isolated MySQL proof uses the actual Core SQL and HTTP handlers,
  in-memory Qdrant, the real response-binding client, and a synthetic Portal
  peer. A separate isolated MySQL and PostgreSQL run used the authenticated
  Portal bridge over HTTP and in-memory Qdrant. A 500-point batch crossed
  the free allowance with one reservation and one transfer despite replay
  and a lost acknowledgement. Deployed service verification with live Qdrant,
  the installed ORM and production migrations remains pending.
