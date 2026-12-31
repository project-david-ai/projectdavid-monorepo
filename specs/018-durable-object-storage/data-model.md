# Data Model: Durable object storage

No table, column or migration belongs to this spec. It gives a meaning to one record that existed and
adds types to `projectdavid-services`.

## `file_storage` (record; ORM package)

Where the bytes of one file are. It is deleted with the file's row, never before the bytes are
confirmed gone (INV-KNW-07).

| Field | Meaning |
|---|---|
| `file_id` | the file; deleted with it |
| `storage_system` | `local`, `s3` or `samba`: the backend that wrote the bytes. Every read and deletion asks this backend, whatever the deployment writes to now |
| `storage_path` | the key ([contracts/storage-backend.md](contracts/storage-backend.md)) |
| `is_primary` | the copy that ingestion reads; the platform writes one copy |
| `created_at` | when the row was written |

States of a file's bytes: **staged** (written beside the key, or an upload in parts; no reader sees
them), **stored** (complete under the key, the row not yet committed), **recorded** (the row is
committed), **gone** (confirmed absent; only then does the row go). An upload that stops between
stored and recorded leaves bytes without a row, which the purge program finds by their key
(INV-KNW-17).

## StorageBackend (type)

A name (`backend_name`) and the operations of [the contract](contracts/storage-backend.md). It knows
no user, file or tenant. One is made for a piece of work and closed after it.

## StorageObjectMetadata (value)

`key`, `size`, `content_type`, `sha256_hex`, `version_id` (S3), `storage_system`. What a write or a
download confirmed, or what a store says about an object.

## StorageConfig (value)

The validated settings of a process ([the contract](contracts/storage-backend.md), Settings). Made at
the start of the API, which stops on an invalid one, and again where a backend is needed.

## Migration manifest (file)

One JSON object per file: `file_storage_id`, `file_id`, `owner_id`, `key`, both backends' names,
`expected_bytes`, the size and SHA-256 read from the source and from the target, and `status`:

| Status | Meaning |
|---|---|
| `dry_run` | the source was read; nothing was written |
| `copied_verified` | copied and read back; the record is unchanged |
| `migrated` | copied, read back, and the record now names the target |
| `verified` | both sides were read and are the same |
| `missing_source`, `missing_target` | the object is not there |
| `mismatch`, `checksum_mismatch`, `staging_size_mismatch` | the bytes differ; the record is unchanged |
| `error` | the class of the failure; the record is unchanged |

It names owners' ids and keys: keep it as long as the way back is wanted, and as private as the
database.
