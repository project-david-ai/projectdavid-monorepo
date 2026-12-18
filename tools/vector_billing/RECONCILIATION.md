# Core vector inventory reconciliation

## Accounting verification

Replay the immutable owner event stream independently and compare it to the
current native/raw inventory and suspension rows. Verify owner/store versions,
operation identities, publication receipts, deltas, effective times, and
owned SQL locators. Do not treat a missing row, point, generation, source, or
collection as proof of a historical billing cutoff. Conflicts block destructive
reconciliation; no balancing entry or fabricated detach is generated. The
existing managed generation sweep protects any live metered receipt and
missing-source tombstones refuse to invent an effective time.

Shared logical store IDs are caller supplied. Cross-owner historical ID reuse
is conservatively treated as unresolved by this audit, not silently flattened
into another owner's ledger.

## Physical cleanup

The new operator CLI defaults to dry run. It scans one bounded Qdrant page per
invocation, validates all observed marked identities, and protects every
retained raw point and current managed processing/published generation
(including suspended inventory). It checks retained point existence and
generation counts first. With explicit --apply, it deletes only exact immutable
IDs and verifies absence. SQL accounting and keyed receipts never change in
a physical sweep. Repeat from the returned next_offset; a new full pass
catches late writes. Failure or uncertain acknowledgement is safe to retry.

Example (from the Core runtime, against a verified isolated development stack):

    python -m src.api.entities_api.daemons.reconcile_vector_inventory --owner-id TEST_OWNER --store-id TEST_STORE
    python -m src.api.entities_api.daemons.reconcile_vector_inventory --owner-id TEST_OWNER --store-id TEST_STORE --apply
    python -m src.api.entities_api.daemons.reconcile_vector_inventory --scan-unowned

The optional --offset accepts the JSON value returned as next_offset. Null
means the scan reached the end. Dry run and apply both revalidate under the
canonical owner fence. The independent SQL history replay and retained-point
checks are full owner/store reads; only the destructive scroll page is
bounded. No automated scheduler is added in this slice.

Unknown physical collections without a verified SQL owner locator, malformed
markers, missing publications, and conflicting cross-owner evidence require
operator investigation. Do not infer owner identity from collection names or
file paths. The legacy SQL-only permanent deletion helper refuses to bypass
the two-phase flow when the inventory schema is present.

## Account erasure

Migration e2b9a7d40c15 follows d7e4a1c92f60 and adds
pd_vector_erasure_cutoffs. A newly quarantined account captures a trusted UTC
microsecond cutoff in its credential-revocation transaction. Close all verified
retained units at that exact cutoff; first drain scheduled expiries through
the cutoff. Paused units detach with zero delta.

The cutoff survives an accounting conflict via independent savepoints;
quarantine is not rolled back just because vector evidence is inconsistent.
A retry uses the original cutoff. The accounted bit means Core inventory
closure only; it is NOT wallet settlement, worker drain, or erasure
completion. The existing request/worker/runtime/physical-erasure gates still
apply, and active or unresolved inventory prevents physical cleanup and
relational locator removal. A pre-existing pending erasure with outstanding
inventory and no precise cutoff requires reconciliation rather than backdating.

Direct content and embeddings are not copied into new evidence; existing
immutable billing events and hashed request receipts remain retained.
The cutoff uses the established pseudonymous erasure subject hash. This is
not anonymous data. Retention/minimisation of historical billing identifiers
must be approved before production billing.

## Proofs

    python -B tools/vector_billing/run_reconciliation_proof.py
    python -B tools/vector_billing/run_proof.py
    python -B tools/vector_billing/run_deletion_proof.py
    python -B tools/vector_billing/run_lifecycle_proof.py

The shared migration fixture now includes the cutoff revision, equality
with the ORM metadata, guarded downgrade, empty downgrade and re-upgrade.
The new proof uses real Core SQL writers/erasure quarantine, disposable MySQL
and in-memory Qdrant. Full final multi-resource erasure/remote runtime drain
remains covered by the existing erasure suites; this new proof covers the
vector accounting gate, not a complete account destruction certificate.

Do not activate billing or run live production migrations. Production
operation requires release procedure, migration verification, approved
retention and reconciliation policy, and the later Portal bridge/cutoff/wallet
acceptance. This patch does not automatically release holds or charge money.
