# Step 36D.3b — raw publication proof

18 December 2026. **All 22 isolated MySQL tests passed** in the supplied
vector worktree run (MySQL 8.0.45, in-memory Qdrant client 1.20.1, 5.68 s,
two warnings). The lost-acknowledgement retry and concurrent stale-snapshot
retry each left one physical point, one visible point, one event and 13 bytes.
The mixed inventory test reached 4,128 bytes and verified both point digests.
The unconfirmed Qdrant write logged the expected error and passed.
This proof does not exercise the Portal wallet or authorise live charging.

The local diagnostic passed 21 cases with Qdrant clients 1.13.3 and 1.20.0.
The concurrent retry requires MySQL and was skipped in both diagnostics.
Eight existing vector and ingestion modules passed 123 tests with shadow
publication disabled.

## MySQL baseline at `e1456d65` before the fixes

Both supplied runs had 14 passes and two failures. They passed the three-table revision and guarded downgrade, publication,
rollback, file conflict, replay by known SQL identity, metadata protection,
visibility across flag changes, unconfirmed write, native lifecycle, raw SQL
detach and 384-dimensional byte checks. The unconfirmed write intentionally
logged a storage error. The two failures were reproducible.

- **D retry** counted 26 bytes instead of 13, with two visible points and two
  events. The request used the same key on both attempts.
- **H mixed inventory** reached the expected 4,128-byte total and both raw
  rows. Search returned one of the two points. Digest assertions after that
  failure did not run. The original query scored the second point exactly
  zero. Local Qdrant client 1.13.3 included that point and 1.20.0 excluded it.
  The supplied runs did not print the client version.

The corrected query uses `[1, 1]`, scoring both unit vectors about 0.707.
The same ID, digest, event and byte assertions remain.

## Running the proof

From the vector worktree root, run the MySQL proof with Docker Desktop.

```powershell
python -B .\tools\vector_billing\run_proof.py
```

The launcher checks local image IDs, creates an isolated MySQL 8.0.45 server
on tmpfs with no published ports, and runs the Core 1.74.4 dependency image
in the same network namespace. Core and ORM sources are mounted read-only.
The launcher removes its disposable server on exit. The proof covers isolated
DDL, transactions and a same-key race under repeatable read. It does not
certify released ORM packaging or deployment migrations.

For the diagnostic only, use a Python environment with Core test dependencies.

```powershell
python -B .\tools\vector_billing\run_proof.py --sqlite-smoke
```

This mode uses a temporary SQLite file, removes MySQL locking clauses and
substitutes the host clock. Both modes use FastAPI TestClient with a fixture
principal, a real SQL session per request and in-memory Qdrant. Native source
download and encoding use fixed data. No wallet or running application is used.

## Observations from the SQLite diagnostic

Paths below are relative to `apps/core/src/api/entities_api/`. Upload and
search use `routers/vectors_router.py` (`upsert_vectors` and `search_vectors`).
The remaining paths in the table are relative to `services/`.

| Case | Source | Expected | Observed | Result |
|---|---|---|---|---|
| A | `vector_runtime/vector_store_manager.py`, `vectors_service.py` | Publish one point and its file atomically | One physical and visible point, one file, one event, 13 bytes | Pass |
| B | `ingestion/inventory.py`, upload commit | No partial SQL state or search result on pre-commit failure | Independent connection saw zero rows during the interrupted write. Zero visible after rollback | Pass |
| C | `vectors_service.py` | File conflict preserves earlier publication | Duplicate primary key left two physical points, one visible, one file and one event | Pass |
| D | `ingestion/inventory.py` | Lost acknowledgement preserves committed data. Replaying the known point ID adds no event | File, point and 13 bytes survived. One event after SQL replay | Pass |
| D retry | Upload route and `ingestion/inventory.py` | One point, one event and 13 bytes after keyed retry | One physical and visible point, one event and 13 bytes | Pass |
| E | `ingestion/payload_contract.py`, vector manager | Reject reserved markers and text override before write | HTTP 422, no physical or SQL writes | Pass |
| F–G | `ingestion/visibility.py` | Show legacy and published points only, with shadow on and off | Both visible, marked orphan hidden even with explicit ID filter | Pass |
| H | `ingestion/inventory.py`, upload route | UTF-8 plus four bytes per dimension, correct digests and shared sequences | Two raw points added 11 and 12 bytes to 4,105, yielding 4,128. A separate 384-dimensional point used 1,541 bytes | Pass |

The mixed-store case seeds prior native evidence with the real SQL writer
under the tenant lock. Core rejects raw uploads to a native store. A separate
native test runs `ingestion/execution.py` and `ingestion/lifecycle.py` through
publication, rollback of detach, repeated detach and reattachment. The 1,024-
dimensional fixture measured 4,105 bytes. The three-table migration rejected
downgrade with each table independently populated. The unconfirmed Qdrant
write returned HTTP 503 and stayed hidden.

## Retry contract

Send one nonblank `Idempotency-Key` of at most 255 characters on the initial
metered upload and every retry. Use a fresh key for a distinct operation.
Without a key, each call is an independent upload. First writes with shadow
publication disabled continue through the legacy path and create no receipt.

Revision `b6f3ac421d90` follows `9c71e4b8d205`. It adds `pd_raw_receipts`
and refuses to drop a populated table. The batch ID hashes the owner, store
and key. A second digest binds the physical collection and validated body.
Only these hashes and the optional server-assigned file processing time
are stored. Receipts commit alongside inventory, events and file metadata.

After authorisation and locking, a matching retry returns the original result
without calling Qdrant, even after the flag is disabled or points are detached.
The result acknowledges the prior upload and does not restore removed points.
Changing the request or replacing its collection returns HTTP 409.
Rolling back the original SQL transaction leaves the key available for retry.
The concurrent test starts two independent HTTP sessions with empty snapshots
and requires one committed event, one physical point and identical responses.
