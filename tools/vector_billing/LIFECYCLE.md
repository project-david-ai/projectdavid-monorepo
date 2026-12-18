# Shadow vector inventory lifecycle

This slice keeps immutable native/raw publication evidence and keyed upload
receipts intact during reversible unavailability. A separate current pause
table tracks suspended identities. The owner and store event streams record
suspend and resume with the same monotonic sequence and byte-total
contract as publish and detach. Permanent detach of a paused identity
has a zero byte delta; it retires the pause, not the original receipt.

- Soft store deletion suspends native and raw inventory in its transaction.
- Soft source deletion suspends only managed inventory attached to that
  canonical File ID, across its stores. A raw file path is not a File ID.
- Stored managed source expiries are drained at the actual UTC deadline
  before new inventory mutations. The existing expiry daemon also commits
  logical expiry separately from physical removal. Late nonmonotonic
  evidence is rejected rather than backdated. A missing physical replica
  does not delay an already known expiry.
- No public restore endpoint exists in the supplied source. The internal
  resume hook requires the owner fence and an authorized, flushed SQL
  restoration; it checks store identity and managed source/generation
  eligibility. The visibility boundary excludes paused identities even if
  a manual SQL state change makes their store/source appear active.
- Maintenance is independent of the shadow-publication environment flag.

## Migration and rollback

Revision d7e4a1c92f60 follows b6f3ac421d90. It expands the existing action
check and creates pd_inventory_pauses. It rejects upgrades with active
inventory from the earlier schema because past hidden/expired intervals
cannot be reconstructed from that inventory. Stop shadow publication
before migration. Verify both inventory tables are empty; do not delete
evidence to satisfy the guard. Downgrade rejects any lifecycle evidence.
Use the monorepo migration and ORM release procedure; MySQL DDL is not
transactional across the entire revision. If DDL fails partway, inspect
the physical schema and Alembic head before any retry.

## Local acceptance

From the dedicated feature worktree:

    python -B tools/vector_billing/run_lifecycle_proof.py
    python -B tools/vector_billing/run_proof.py
    python -B tools/vector_billing/run_deletion_proof.py

All three use the same isolated MySQL 8.0.45 launcher and in-memory Qdrant.
The baseline migration proof now DDL-tests the new revision, guards,
downgrade and metadata comparison before the existing tests run on the
new schema. The lifecycle proof tests rollback, permanent detach after
pause, nested suspension, restoration eligibility, expiry ordering, idle
expiry, and rejection of late evidence.

## Restrictions

This is shadow accounting, not wallet enforcement or a cutoff certificate.
A future bridge must drain due expiries under the owner fence before
certifying any cutoff, and quarantine unresolved history. Full native
source-expiry writer / erasure / raw physical reconciliation audit and an
authorized restoration entry point remain separate. Never extend an expired
source with an out-of-band SQL expiry edit. Do not infer legacy raw source
ownership from path strings. No billing activation, production migration,
or live-service change is authorized by this patch.
