# Restoring a backup

A backup of the database holds what people deleted after it was made: conversations, memories,
files' records, API keys, whole accounts. Restoring it brings all of that back. This page is for
operators: how to restore a backup so that what was deleted stays deleted. The rule is INV-ARC-14
in `specs/001-platform-baseline`.

## What Core notes

Each deletion leaves an entry in the file storage (`STORAGE_BACKEND`), beside the files and outside
the database: `pd-del-<time>-<number>.json`. It holds the time, a hash of the account and the
request's path, which names what was deleted. It holds neither the account's id nor the content.
Deletions that an agent makes for its user (a memory) and the erasure of an account are noted too.

| Setting | Default | Meaning |
|---|---|---|
| `DELETION_JOURNAL_DAYS` | `35` | How long an entry is kept. Keep it a few days longer than your oldest routine backup. |

An entry that cannot be written refuses no deletion. The API's log then says
`A deletion was not noted for a restored backup`: look at the file storage.

With `STORAGE_BACKEND=local` the entries stand on this machine. Copy them wherever you copy the
files and the backups, or they are lost with the disk that you restore the database for.

## Restoring

1. Write down when the backup was **begun**, with its time zone. A dump made with
   `mysqldump --single-transaction` holds the database of that moment.
2. Keep everybody out: stop the reverse proxy, then the `api` and `ingestion-worker` services.
3. Load the dump into the `db` service.
4. Start `api`. It brings an older schema up to date by itself. Leave the proxy stopped.
5. See what was deleted since, then repeat it:

   ```text
   docker compose exec api python -m src.api.entities_api.daemons.replay_deletions \
       --since 2026-12-30T03:00:00Z --dry-run
   docker compose exec api python -m src.api.entities_api.daemons.replay_deletions \
       --since 2026-12-30T03:00:00Z
   ```

   It erases the accounts first, then sends every other deletion again as the account that asked
   for it. `waiting` means that something is not ready, a Run that has not ended or a service that
   does not answer: repeat the command until it ends with status 0. Repeating it does no harm.
6. Start the proxy and `ingestion-worker`.

## What this does not cover

- **What went by itself.** Retention periods are repeated by the services that keep them, within
  the hour.
- **What was changed.** Everything else that happened since the backup is lost, as with any
  restore: new conversations, new keys, a tool that was taken from an assistant by an update.
- **A backup older than the journal.** The command says so and ends with status 1. Do not open the
  service on such a backup without another way to know what was deleted.
- **A copy of a whole disk** that also holds the file storage brings back an older journal. Take the
  entries from the newer copy of the files first.
