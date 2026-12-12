# Execution ledger anchors

Every event of an execution epoch carries the digest of the event before it, so an edited event
breaks its chain. That proves nothing by itself: whoever can write the `execution_events` table
can rewrite a whole chain consistently, or cut off its newest events. A chain is evidence only
against a copy of its head that the database cannot reach. This page is for operators: what the
product publishes, where to keep it, how to check the ledger against it and what it does not
cover. The rule is INV-LED-05 in `specs/006-execution-ledger`.

## What the product publishes

The `anchor_execution_ledger` program starts with the API image (supervisord). Every five
minutes it writes one line for each epoch that was active recently:

```text
LEDGER_ANCHOR {"anchored_at":1800000000,"epoch_id":"…","event_count":12,"head_digest":"…","v":1}
```

An anchor says that the epoch's chain held `event_count` events and that the last one had
`head_digest`. It holds no owner, run, assistant or payload.

| Setting | Default | Meaning |
|---|---|---|
| `LEDGER_ANCHOR_SINK` | `log` | `log` writes the lines to the output of the process (the container log); `file:<path>` appends them to a file and syncs it. Anything else stops the daemon. |
| `LEDGER_ANCHOR_INTERVAL_SECONDS` | `300` | Seconds between cycles. |
| `LEDGER_ANCHOR_OVERLAP_SECONDS` | `600` | A cycle also reads the epochs that were active this long before the previous cycle began, so an event whose transaction commits late is still anchored. |
| `LEDGER_ANCHOR_LOOKBACK_SECONDS` | `86400` | How far back the first cycle of a process reaches. |

A cycle that fails (the file cannot be written) leaves its window open: the next one covers it.

On a database that already holds events, anchor all of them once:

```text
python /app/src/api/entities_api/daemons/anchor_execution_ledger.py --once --all
```

## Keeping the anchors

The anchors only help if the people who can change the database cannot change them. Ship the
container log to a log store with a retention lock, or write the file to a volume that is
copied to write-once storage, and keep it as long as the evidence (up to 365 days for the
structured class). An operator who stores the lines in the same database gains nothing.

## Verifying

The command is read-only and runs where the database credentials are:

```text
python -m src.api.entities_api.daemons.verify_execution_ledger --anchors anchors.log
```

`--anchors` takes any file that contains `LEDGER_ANCHOR` lines (other lines are skipped, so an
exported log works; `-` reads standard input) and can be repeated. `--epoch <id>` checks one
epoch. Without `--anchors` it recomputes every chain and finds an event that was edited or
removed from the middle. With anchors it also finds a chain that was rewritten consistently
(`anchor_mismatch`), one that lost its newest events (`anchor_ahead`) and an anchored epoch that
is gone (`epoch_missing`). Exit status: `0` when every chain verifies, `1` when it found a
problem, `2` when an anchor file cannot be read or holds a damaged anchor.

A chain that kept growing after its anchor was published still verifies.

## What it does not cover

- An alteration made before the next anchor is published, and an event whose transaction stays
  open for longer than the overlap, are not covered until the epoch is anchored again.
- An erased account removes its epochs, so their anchors report `epoch_missing`. The command
  cannot tell erasure from deletion: read its report next to the erasure receipts.
- The product does not protect the anchors; see "Keeping the anchors".
- The text that is hashed (`event_record_digest`) is part of the format. A release must not
  change it, because old anchors would stop matching; a known-answer test pins it.
- The stream grows with activity (about 200 bytes per active epoch per cycle). Raise the
  interval to lower it.
