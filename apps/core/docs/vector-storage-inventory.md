# Vector inventory and storage billing

Both are off by default, and no owner is enrolled automatically. `pdavid provision-billing` turns
both on for a local stack that has a billing service. Their tests are
`tests/invariants/test_mysql_vector_*.py` (MySQL and an in-memory Qdrant), and the rules they prove
are INV-KNW-19 to INV-KNW-22.

## Settings

| Setting | What it does |
|---|---|
| `VECTOR_INVENTORY_SHADOW=1` | Records every publication, detach, suspension, resumption and expiry of vector content, with its byte change |
| `VECTOR_STORAGE_BILLING_TRANSPORT=1` | Asks the billing service before an enrolled owner's content grows. Needs the inventory, `VECTOR_STORAGE_BRIDGE_URL` and an absolute `VECTOR_STORAGE_BRIDGE_SECRET_FILE` |
| `VECTOR_STORAGE_BILLING_AUTOMATION=1` | Lets the supervised reconciler work (with the transport and the inventory on) |
| `VECTOR_STORAGE_ALLOW_DEV_HTTP=1` | Plain HTTP to the billing service, for an isolated development stack only |

## Uploading raw vectors

Send one nonblank `Idempotency-Key` of at most 255 characters with a metered upload and with every
retry of it, and a new key for a new upload. A matching retry gets the first answer back without
writing again, even if the inventory was turned off or the points were detached meanwhile. The same
key with other content, or for a store whose collection was replaced, is answered 409.

## What a search and an upload read

Neither reads everything that a store holds. A search checks each raw hit against its row and asks
the vector database again past a hidden one, and reads one row for each processed file of the store.
An upload takes the store's byte total from the ledger's last entry.

## What a deletion does

Deleting a path detaches the raw points at exactly that path, then removes their ids from Qdrant; a
removal that fails leaves them hidden and can be repeated. A soft-deleted store or file is suspended,
not detached. A permanent store deletion detaches every raw point before the collection is removed.
Receipts and events survive all of it.

## Physical cleanup

Points that neither the inventory nor a live generation names are removed by an operator command. It
is a dry run unless `--apply` is given, scans one page at a time, and stops on anything it cannot
attribute (an unknown owner, a published point that is missing):

    python -m src.api.entities_api.daemons.reconcile_vector_inventory --owner-id OWNER --store-id STORE [--apply] [--offset NEXT_OFFSET]
    python -m src.api.entities_api.daemons.reconcile_vector_inventory --scan-unowned

## Enrolling an owner

    python -m src.api.entities_api.daemons.reconcile_vector_storage_billing OWNER --enroll-empty
    python -m src.api.entities_api.daemons.reconcile_vector_storage_billing OWNER --enroll-existing

`--enroll-empty` is for an owner who has never stored anything, `--enroll-existing` for one with
stored content (needs `QDRANT_URL`; unmarked points stop it). Without a flag the command does one
reconciliation step (`--no-renew` drains what is owed without starting another hour); `--serve` is
what the supervisor runs. An owner whose renewal was refused is answered 402 and keeps their data.

## Erasing an account

The quarantine takes a billing cut-off and detaches everything at that time, expiries first. The
account's rows are removed only once the inventory is empty and, for an enrolled owner, the billing
service has closed their storage account. A cut-off that could not be applied because the records
disagree is kept, and a retry uses the same time.

## Migrations

Revisions `9c71e4b8d205`, `b6f3ac421d90`, `d7e4a1c92f60`, `e2b9a7d40c15` and `c5e3a9138b72` add the
tables. No downgrade drops a table that still holds records, and `d7e4a1c92f60` refuses to upgrade
inventory published before it, which cannot be reconstructed: stop publication and check that the
inventory is empty, do not delete records to get past the check. MySQL's DDL is not transactional:
after a partial failure, look at the schema and the Alembic head before retrying.
