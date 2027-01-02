# Restoring a backup

A backup of the database holds what people deleted after it was made: conversations, memories,
files' records, API keys, whole accounts. Restoring it brings all of that back. This page is for
operators: how to restore a backup so that what was deleted stays deleted. The rule is INV-ARC-14
in `specs/001-platform-baseline`.

The copy that a deployment makes before a migration is restored by the deployment's own script, which
takes the steps below by itself (`RELEASING.md`, "When a deployment needs a person").

## What Core notes

Each deletion that a restore would undo leaves an entry in the file storage (`STORAGE_BACKEND`), beside
the files and outside the database: `pd-del-<time>-<number>.json`. It holds the time, a hash of the
account that asked and of the one that the path names, and the request itself, its method, path, query
and body, which name what was deleted. It holds no account's id and no content. Deletions that an
agent makes for its user (a memory) and the erasure of an account are noted too.

What stands outside the database is not deleted again, since a restore does not bring it back: the files
of a workspace and the notes of a scratchpad. Of a deleted workspace the command below forgets the
repository that it was cloned from, which the database held.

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

   It erases the accounts first, then sends every other deletion again, each one once, as the account
   that asked for it. Where the backup does not know that account or its rights, an administrator of
   after the backup, it asks as the owner of what is deleted. A key that a portal replaced is ended again
   whether or not the backup knows the administrator who ended it, also where the backup has it as an
   ordinary key, from before the portal took it. `waiting` means that something is not ready, a Run that
   has not ended or a service that does not answer: repeat the command until it ends with status 0. `cannot be read` names a damaged entry. Something was deleted at the time in its name,
   and nobody can say what, so the status stays 1 and whether to open the service is your decision.
6. Start the proxy and `ingestion-worker`. Do not run the command again after that: "delete all my
   memories" would take those that were made since.

## What this does not cover

- **What went by itself.** Retention periods are repeated by the services that keep them, within
  the hour.
- **What was changed.** Everything else that happened since the backup is lost, as with any
  restore: new conversations, new keys, a tool that was taken from an assistant by an update.
- **An access that was closed or opened since.** The keys of such an account work, or do not, as they
  did when the backup was made. Close or open the access once more before you start the proxy. Opening it
  needs the keys that closing it answered, which Core does not keep.
- **The training service.** Its API is a program of its own and notes nothing. Delete the datasets,
  models and deployments again that were deleted since.
- **A backup older than the journal.** The command says so and ends with status 1. Do not open the
  service on such a backup without another way to know what was deleted.
- **A copy of a whole disk** that also holds the file storage brings back an older journal. Take the
  entries from the newer copy of the files first.
