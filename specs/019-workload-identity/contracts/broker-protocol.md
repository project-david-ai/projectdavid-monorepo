# Contract: the broker's sockets

Both are Unix stream sockets in the workload's own directory, mounted at
`/run/workload-credentials/` in its container. The caller is identified by its process and
container; nothing it sends identifies it.

## `credentials.sock` (every workload)

The caller sends nothing and reads one JSON document until the end of the stream.

Success, the AWS `credential_process` format:

```json
{"Version": 1, "AccessKeyId": "...", "SecretAccessKey": "...", "SessionToken": "...",
 "Expiration": "2030-01-01T00:00:00Z"}
```

Refusal: `{"error": "<code>"}`, a code of the list in [data-model.md](../data-model.md).

The client is `src.api.entities_api.workload_identity.credential_process`, run by the SDK through
`AWS_CONFIG_FILE`. It passes on only the five fields, and writes only a refusal's code to stderr.

## `purge.sock` (the purge workload alone, the API)

Request: one line, `{"bucket": "<bucket>", "key": "<whole object key>"}`.

Reply: one line, `{"ok": true, "removed": <entries>}` once no version and no delete marker of exactly
that key remains (also when there was none), or `{"ok": false, "error": "<code>"}`: `bad-request`,
`another-bucket`, `bad-key`, `outside-the-prefix`, `object-is-live`, `versions-remain`,
`storage-unavailable`, or an identity code. Any reply other than `"ok": true` means the erasure is
not complete.
