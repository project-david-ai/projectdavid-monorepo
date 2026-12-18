# Raw vector deletion proof

Run from the dedicated vector worktree in PowerShell:

```powershell
python -B .\tools\vector_billing\run_deletion_proof.py
python -B .\tools\vector_billing\run_proof.py
```

The deletion launcher reuses the publication launcher's verified local images,
disposable MySQL server and in-memory Qdrant. Expected results are six deletion
cases and 22 existing publication cases. Do not use production credentials or
enable shadow publication in the running application.

## Contract

The authorized owner and active store lock fence path deletion. The exact,
case-sensitive path selects raw inventory, even under a case-insensitive
database collation. The existing raw writer creates one ordered detach event
per point; the inventory deletion and raw file metadata commit together.
Managed associations and independent source files are not selected.

Unmarked legacy points have no SQL visibility fence. Their existing confirmed
physical deletion contract is preserved using only immutable point IDs captured
under the tenant fence. If legacy deletion cannot be confirmed, known metered
detaches still commit, the file metadata locator remains, and HTTP 503 tells
the caller to retry. In this case the metered inventory can be removed from
the chargeable total even though legacy visibility is uncertain.

After a confirmed logical commit, exact metered IDs are deleted from Qdrant in
bounded batches. A cleanup failure does not undo the durable detach or expose
the point. A lost or failed commit acknowledgement never triggers metered
physical cleanup. Detach events remain as recovery evidence. A subsequent
upload obtains new point IDs; delayed cleanup cannot target that upload.

Permanent whole-store deletion detaches all raw rows, including pathless rows,
with the committed irreversible intent before physical collection removal.
Receipts and accounting events survive permanent removal.

## Deliberate limits

This slice neither adds a new schema revision nor changes the publication
flag's default. A physical cleanup failure can leave hidden metered points in
Qdrant until the reconciliation worker is implemented; retries are accounting
idempotent but do not sweep old physical orphans. Soft deletion, source expiry,
restoration, account erasure, full reconciliation and wallet enforcement still
require separate lifecycle work. Never activate billing on this slice alone.

The diagnostic uses SQLite with a clock/locking adapter and in-memory Qdrant.
Only the disposable MySQL run can establish MySQL transaction behavior.
