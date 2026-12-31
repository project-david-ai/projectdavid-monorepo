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
LEDGER_ANCHOR {"anchored_at":1800000000,"epoch_id":"…","event_count":12,"head_digest":"…","last_seen_at":1799999990,"v":2}
```

An anchor says that at `anchored_at` the epoch's chain held `event_count` events, that the last one had
`head_digest` and that the epoch was last alive at `last_seen_at`. It holds no owner, run, assistant or
payload. Earlier releases wrote `"v":1`, without `last_seen_at`. The verifier reads both, but the one of an
earlier release refuses a file that holds a line of version 2: check it with this release.

| Setting | Default | Meaning |
|---|---|---|
| `LEDGER_ANCHOR_SINK` | the directory `/app/ledger_anchors` where it is there, else `log` | `dir:<path>` keeps a file a month in a directory (`ledger-anchors-2027-01.log`); `file:<path>` appends the lines to a file and syncs it; `log` writes them to the output of the process (the container log). Anything else stops the daemon. The platform's compose file mounts a volume of its own at `/app/ledger_anchors`. |
| `LEDGER_ANCHOR_INTERVAL_SECONDS` | `300` | Seconds between cycles. |
| `LEDGER_ANCHOR_OVERLAP_SECONDS` | `600` | A cycle also reads the epochs that were active this long before the previous cycle began, so an event whose transaction commits late is still anchored. |
| `LEDGER_ANCHOR_LOOKBACK_SECONDS` | `86400` | How far back the first cycle of a process reaches. |

A cycle that fails (the file cannot be written) leaves its window open: the next one covers it.

On a database that already holds events, anchor all of them once:

```text
python /app/src/api/entities_api/daemons/anchor_execution_ledger.py --once --all
```

## Keeping the anchors

Keep the anchors as long as the evidence: 365 days (see [What goes after a year](#what-goes-after-a-year)).
A container's log rarely lasts that long, which is why the platform keeps them in a volume. A month's
file goes once every ledger that it could still prove is gone, and never within the period.

The anchors only help if the people who can change the database cannot change them. Copy the volume
to write-once storage, or ship the container log to a log store with a retention lock. An operator
who stores the lines in the same database gains nothing.

## Verifying

The command is read-only and runs where the database credentials are:

```text
python -m src.api.entities_api.daemons.verify_execution_ledger --anchors anchors.log
```

`--anchors` takes any file that contains `LEDGER_ANCHOR` lines (other lines are skipped, so an
exported log works; `-` reads standard input) or the directory of the monthly files, and can be
repeated. `--epoch <id>` checks one epoch. Without `--anchors` it recomputes every chain and finds an event that was edited or
removed from the middle. With anchors it also finds a chain that was rewritten consistently
(`anchor_mismatch`), one that lost its newest events (`anchor_ahead`) and an anchored epoch that
is gone (`epoch_missing`). An epoch that is gone and that was last alive longer ago than the period, as
its anchors say, is not a problem: `EPOCHS EXPIRED` counts it. Exit status: `0` when every chain verifies, `1` when it found a
problem, `2` when an anchor file cannot be read or holds a damaged anchor.

A chain that kept growing after its anchor was published still verifies.

## What goes after a year

The `purge_expired_evidence` program starts with the API image as well. Once an hour it deletes what
is older than 365 days: the ledger of a Run together with that of everything it delegated, the Runs
whose conversation is gone, and the audit records. It judges by age alone, so a Run that never told
its end loses its ledger too. The ledger of a Run whose conversation still exists goes; the Run stays with
its conversation. Billing evidence (usage attempts and settlements) has a period of its own and is not
touched. `DRY_RUN=true … --once` says what would go:

```text
DRY_RUN=true python /app/src/api/entities_api/daemons/purge_expired_evidence.py --once
```

**Keeping the evidence of one Run for longer.** An investigation or a legal duty may need it. A hold
stops the deletion of the Run's ledger and records, keeps what a deleted conversation left in them,
and keeps the account from being erased:

```text
python -m src.api.entities_api.daemons.evidence_holds place <run id> --case <reference> --reason investigation --by <who>
python -m src.api.entities_api.daemons.evidence_holds list
python -m src.api.entities_api.daemons.evidence_holds release <hold id>
```

A hold keeps what is there when it is placed. It has no end of its own. Review the open ones and release each as soon as its reason is gone:
the next pass then deletes what is due.

## What it does not cover

- An alteration made before the next anchor is published, and an event whose transaction stays
  open for longer than the overlap, are not covered until the epoch is anchored again.
- An erased account removes its epochs, so their anchors report `epoch_missing`. The command
  cannot tell erasure from deletion: read its report next to the erasure receipts.
- An anchor of version 1 says only when it was published. Where `--once --all` anchored old epochs with
  an earlier release, each of them is reported as `epoch_missing` once its evidence has gone, for a year
  after that command. To avoid that, set `DRY_RUN=true` in `.env` before the update, because the first pass
  begins as soon as the API starts. Run `--once --all` again with the new release, whose anchors count, then
  take the setting out and start the stack again.
- An epoch that a hold should have kept past its period counts as expired when somebody deletes it
  after all. Compare the open holds with what is there.
- The product does not protect the anchors; see "Keeping the anchors".
- The text that is hashed (`event_record_digest`) is part of the format. A release must not
  change it, because old anchors would stop matching; a known-answer test pins it.
- The stream grows with activity (about 200 bytes per active epoch per cycle). Raise the
  interval to lower it.
