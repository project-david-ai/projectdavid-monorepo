# Contract: a storage backend, its keys, its errors and its settings

What every backend of `projectdavid_services.storage` promises, and what a process reads from its
environment. The code is `base.py` (contract, errors, keys) and `config.py` (settings).

## Operations

| Operation | Promise |
|---|---|
| `put_file(path, key, content_type, sha256_hex, expected_size)` | stores the file whole or raises; a size or digest that differs from what the caller states stores nothing under the key; answers the size and SHA-256 that were stored |
| `put_bytes(data, key, content_type)` | the same for bytes in memory |
| `get_bytes(key)` | the whole object in memory; for objects whose size is known to be small |
| `get_bytes_bounded(key, max_bytes)` | the object, or an error when it is larger; never reads more than one byte past the bound |
| `download_to_path(key, path)` | stages the object beside `path` and renames it into place; a cut-off or altered object leaves no file |
| `open_stream(key, chunk_size)` | the object in chunks; a missing object raises before the first chunk |
| `head(key)`, `exists(key)` | the object's metadata, or nothing; a store that cannot be asked raises, so silence never reads as absence |
| `list_keys(prefix)` | the keys below a prefix; files that a write is still staging are not among them |
| `delete(key, missing_ok)` | removes the object; a missing one raises unless `missing_ok`; on S3 also every version, where the settings or the caller ask for it |
| `health_check()` | whether the backend answers; changes nothing |
| `close()` | gives back a connection; may be called twice |

| | `local` | `s3` | `samba` (rows from before) |
|---|---|---|---|
| Whole or absent | temporary file in the same directory, `fsync`, rename, `fsync` of the directory | one `PutObject`; above 64 MiB an upload in parts, then its size is compared | as the share does it |
| Digest at the write | computed while writing and compared | sent as `ChecksumSHA256` and kept as `pd-sha256` | computed before sending |
| Digest at a download to a file | computed and answered | compared with `pd-sha256` | computed and answered |
| Who can read the bytes | mode 0640: the writer and its group (INV-KNW-18) | the bucket's policy and the process's role | the share's user |
| Versions | none | removed at an account's erasure, or at every deletion ([spec.md](../spec.md), FR-007) | none |
| Streamed download | yes | yes | read whole, then sent in chunks |

## Keys

A key is relative, with `/` between its parts. Refused before a store is asked: an empty key or part,
`.` and `..`, a leading or trailing `/`, a backslash, `* ? : < > "`, and control characters. The local
backend also refuses a key whose path leaves its root through a symbolic link.

The file service makes the key of a new file: `pd-up-<day>-<file id>_<end of the name>`, where the day
is UTC and the end of the name holds at most 100 characters of `A-Z a-z 0-9 . _ -` (INV-KNW-10). The
day lets the purge program find what an upload left that stopped before its commit (INV-KNW-17). Keys
of earlier files are kept as they are.

## Errors

| Error | Meaning |
|---|---|
| `StorageConfigurationError` | a setting is missing or wrong; at the start it stops the process |
| `StorageInvalidKeyError` | the key breaks the rules above |
| `StorageNotFoundError` | the store answered that the object is not there |
| `StorageUnavailableError` | the store could not be asked, or refused |
| `StorageSizeLimitError` | the object is larger than the caller's bound |
| `StorageIntegrityError` | size or digest differ |

Their texts name no path, bucket or key. The adapter for the share also lets its client's own errors
through, so a caller treats any exception as "not confirmed" and never passes a text on: a route
answers with its own fixed words (INV-ARC-03).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `STORAGE_BACKEND` | `local`; the shipped Compose file asks for it | `local`, `s3` or `samba`; anything else stops the start |
| `STORAGE_LOCAL_ROOT` | `SHARED_PATH`, then `./shared_data` | the directory of the `local` backend; in the shipped stack `/app/shared_data` |
| `STORAGE_S3_BUCKET`, `STORAGE_S3_REGION` | none | required for `s3` |
| `STORAGE_S3_PREFIX` | none | a namespace below which all keys lie |
| `STORAGE_S3_ENDPOINT_URL` | none | an S3-compatible store; HTTPS |
| `STORAGE_S3_ALLOW_INSECURE_ENDPOINT` | false | allows HTTP, for a local test |
| `STORAGE_S3_KMS_KEY_ID` | none | encrypts with this key; without it the store's own AES-256 |
| `STORAGE_S3_HARD_DELETE_VERSIONS` | unset | unset: an account's erasure removes every version, another deletion does not; `true`: every deletion does; `false`: none does |
| `STORAGE_S3_MAX_ATTEMPTS`, `STORAGE_S3_CONNECT_TIMEOUT`, `STORAGE_S3_READ_TIMEOUT` | 4, 5 s, 30 s | attempts and waits of one request |
| `SMBCLIENT_SERVER`, `_SHARE`, `_USERNAME`, `_PASSWORD`, `_PORT` | none; port 445 | the share: required for `samba`, and read by any deployment that still has rows there |
| `STORAGE_PURGE_SOCKET` | none | the purge service of a deployment with workload identities ([019](../../019-workload-identity/contracts/broker-protocol.md)) |

No setting takes a credential of the object store. The limits on what an owner stores
(`FILE_MAX_UPLOAD_BYTES`, `FILE_MAX_COUNT_PER_OWNER`, `FILE_MAX_BYTES_PER_OWNER`,
`FILE_BASE64_MAX_BYTES`) belong to [008](../../008-knowledge/spec.md).

The API, the ingestion worker, the purge programs and, where training runs, its services read the
same settings. The launcher compares the first two in the rendered Compose model
(`runtime_storage.py`), and the deployment tool does the same before a release.
