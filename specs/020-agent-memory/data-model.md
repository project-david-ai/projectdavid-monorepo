# Data Model: Memory across sessions

## MemoryPartition (aggregate)

The notes of one account about one of its end users, or about the account itself. Its identity is
(`user_id`, `partition_key`): the SHA-256 of `end-user:<name>`, so that the database's collation
never makes two names one, or `account`.

| Table `user_memories` | Meaning |
|---|---|
| id | `mem_...` |
| user_id | the owner's account; references `users.id` (ON DELETE CASCADE) |
| partition_key | the partition |
| end_user | the name, or null for the account's own |
| content | the note, at most 500 characters |
| assistant_id, thread_id, run_id | where it was saved (no reference: the note outlives them) |
| created_at_us | microseconds since the epoch; the order of the notes |

Rules: INV-MEM-01, INV-MEM-02, INV-MEM-04, INV-MEM-05.

## Declaration

An entry `{"type": "memory", "scope": "end_user" | "account"}` of the Assistant's `tools`, once; it
is never passed to a model as it stands. Rule: INV-MEM-03.

## RunMemory (value, one execution)

| Field | Meaning |
|---|---|
| owner, Run, Thread, Assistant | from the stored rows |
| end_user | from the Thread's metadata; none for the account's own |
| writable | false for a coding Run |
| notes | id, the day it was saved, text; the oldest first |
| off | why there is no memory: `no_end_user`, `invalid_end_user`, `shared`, `role` |

## Frames

`memory_status`: `run_id`, `state` (`saved`, `deleted`, `off`) and `memory_id`, `content` or
`reason`. Rule: INV-MEM-03 (the notes are data to the model; the client reads them as sent).
