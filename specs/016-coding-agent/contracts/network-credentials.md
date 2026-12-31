# Contract: network credentials that the egress proxy adds (task T047)

Built on 2026-12-20 (tasks T047; research D90, E61, O38, R22, M21). A coding session reaches
allow-listed hosts anonymously ([egress-and-abuse.md](egress-and-abuse.md)), so it cannot use a
private package registry, a private repository other than its workspace's own, or any API that
wants a token. The owner may now store a secret for one exact host. A Run that names the host in
its declaration has the egress proxy add that secret to the requests that its session makes to that
host, after each request has left the session, so that the session, the sandbox service and the
model never hold it. The model is Claude Code's network secrets, which the platform stores outside
the session and adds to requests for the hosts listed (research O13), made narrower where a service
that any owner with credit can use needs it: one header for one exact host, downloads only, an
operator's switch that is off by default and a secret that is write-only. Its rules are INV-COD-29
and INV-COD-30 of the context `coding` ([invariants.md](invariants.md)); INV-COD-01, INV-COD-14 and
INV-COD-16 are restated. Since 2026-12-29 a credential that is taken away is also on record until the
proxy has dropped it (INV-COD-59, section 6). The constitution change that it needed, step 5 of the
amendment in [plan.md](../plan.md), is version 6.0.0: principle IX said that the egress proxy forwards
downloads "with no credential", and it now adds the owner's own credential for the request's own host.
Sessions: [workspace-session.md](workspace-session.md). Tools: [coding-tools.md](coding-tools.md).
Clients: [clients-and-self-hosting.md](clients-and-self-hosting.md), sections 2 (the SDK), 4 (the stack's
setting) and 5 (the CLI).

## 1. What changes

| | Phases 2b and 2c | Task T047 |
|---|---|---|
| A request's credential | none: the proxy refuses a credential from the guest ([egress-and-abuse.md](egress-and-abuse.md), section 3, step 4) and adds nothing | the same refusal, and the proxy adds one header with the owner's credential to a request for the host that the owner stored it for |
| Where the secret lives | nowhere | in Core's credentials table, encrypted (kind `network`), and in the proxy's memory for the life of a session that names the host; never in a file, a log, an answer, the sandbox or the model |
| What a session can reach | the listed hosts, anonymously | also what the owner's credential opens at those hosts, by downloads only |
| A push | through the git proxy only, to the session's own branch | unchanged: a request with a credential is as read-only as any other, so a push or any body but a git fetch negotiation is still refused |
| Who can write one | nobody | the owner, with their own key, and only where the operator allows it (`CODING_EGRESS_CREDENTIALS`, default 0) |

Nothing changes for a deployment that leaves the setting at 0, for a Run whose declaration names no
credential, or for a host that the owner stored nothing for.

## 2. The owner's credentials (INV-COD-29)

| Route (Core API, owner-scoped, the owner's own key) | Body | Answer |
|---|---|---|
| `PUT /v1/coding/network-credentials/{host}` | `{"kind": "...", "value": "...", "username": "...", "header": "..."}` (the fields that the kind uses) | 201 for a new credential, 200 for a replacement: the credential as it is shown |
| `GET /v1/coding/network-credentials` | none | the owner's credentials, oldest first |
| `GET /v1/coding/network-credentials/{host}` | none | the credential as it is shown, or 404 |
| `DELETE /v1/coding/network-credentials/{host}` | none | 204, or 404 |

A credential is shown as `{"host", "kind", "username"?, "header"?, "created_at", "updated_at"}`: never
its value, and no route returns it. A read-only key is refused for `PUT` and `DELETE`, like every
owner write (INV-AUT-11).

| Kind | Fields | The one header that the proxy adds |
|---|---|---|
| `bearer` | `value` | `Authorization: Bearer <value>` |
| `basic` | `username`, `value` | `Authorization: Basic <base64 of username:value>` |
| `header` | `header`, `value` | `<header>: <value>` |

A token that a tool sends as a basic user name with no password (pip's own form for a single-part
token, research O38) is stored as kind `header`, `header` `Authorization`, `value` `Basic ` and the
base64 of the token followed by a colon.

What is accepted:

- **The host**: an exact name, by the rule of `allowed_hosts` (lower case, at least one dot, no
  wildcard, no IP literal, no port, no user information), and none that the operator denies. Core
  does not check that the host is on a list: the declaration does, per Run (section 3).
- **The value**: 1 to 4,096 visible ASCII characters, single spaces between parts allowed; no
  control character, so no header can end inside it.
- **The user name** (kind `basic`): 1 to 256 such characters, none a colon.
- **The header name** (kind `header`): at most 64 letters, digits and hyphens, starting with a
  letter, and not one that frames, routes, tunnels or conditions a request: `Host`, `Connection`,
  `Keep-Alive`, `TE`, `Trailer`, `Transfer-Encoding`, `Upgrade`, `Content-Length`, `Expect`,
  `Cookie`, `Set-Cookie`, `Range`, `Accept-Encoding`, `Via`, `Forwarded`, and any name that begins
  `Proxy-`, `If-` or `Sec-`, whatever its case. `Authorization` is allowed.
- **The body**: a JSON object of at most 16 KiB (counted from the declared length and again after
  it is read) with no field but the four above. Core reads it itself and answers with fixed
  texts, whatever JSON it holds and however deep that nests, so no validation error repeats a
  field's value.
- **How many**: at most `CODING_EGRESS_CREDENTIALS` per owner (0 to 50, default 0, which is off),
  counting only this kind; a replacement never counts again.

| Case | Status | Text |
|---|---|---|
| the setting is 0, or the owner may not use network (`CODING_EGRESS_OWNERS`) | 403 | `Network credentials for coding sessions are not enabled.` |
| the host is not an exact name, or the operator denies it | 422 | `The host is not a valid host name or is not allowed.` |
| the body is too long, is not a JSON object, holds another field, or a field or a pair of fields is not valid for the kind | 422 | `The network credential is not valid.` |
| a new host, and the owner holds the maximum | 409 | `Too many network credentials.` |
| the account is being erased | 409 | the erasure's own text |
| no credential for that host, or another owner's | 404 | `Network credential not found` |
| the platform's credential key is missing or malformed | 503 | `Network credentials are not available.` |

`GET` and `DELETE` work whatever the setting says, so an owner can always see and take back what
they stored. A credential that cannot be read (the operator replaced the platform's credential key and
did not keep the old one as a retired key, INV-INF-31) answers 404 and is left out of the list; it is
never used.

**Storage.** One row of the credentials table (the platform's own, which holds provider keys and git
links), kind `network`, whose id is derived from the owner and the host (`ncr_` and 40 hexadecimal
characters of the SHA-256 of both), so there is at most one for the pair and no schema changes. Its
payload (the host, the kind, the fields and the value) is encrypted with the platform's credential
key like any other credential, and `PUT` locks the row and the owner's account, so that the count,
the write and an erasure are one step. The row is the owner's: a read by another owner finds no row.

## 3. The declaration (INV-COD-01, INV-COD-29)

```json
{"type": "coding", "mode": "build", "network": "allowlist",
 "allowed_hosts": ["pkgs.example.org"], "credentials": ["pkgs.example.org"]}
```

| Field | Rule |
|---|---|
| `credentials` | optional: at most 8 distinct exact host names, only with `network` `allowlist`, each on the session's list (the operator's default list and private origins and the owner's `allowed_hosts`, less the deny list) and none denied |

| Case | Text (422 when the Assistant is created or updated) |
|---|---|
| `credentials` while the setting is 0 | `Network credentials for coding sessions are not enabled.` |
| a name that is not an exact host name, not a list, a host that is not on the session's list or one that is denied | `A host in credentials is not a valid host name, is not allowed or is not on the session's allow-list.` |
| more than 8 | `Too many hosts in credentials.` |
| any `credentials` with `network` `none` or without it | `Network for coding sessions is not enabled.` |

A Run snapshots the field with its tools, sorted and without repeats, and only when it names a host,
so a Run that names none carries no new key (research E10). The declaration names hosts, never
secrets: whether the owner stored a credential for a name is not part of it, so an Assistant can be
written before the credential is stored and a credential can change during a Run.

A Run's session policy lists the hosts whose requests carry the owner's credential only while the
setting is above 0, each is still on the list that the policy gives and none is denied: a host that
the operator withdrew, or an owner whose permission went, has no credential from the next call on
(workspace-session.md, section 4).

## 4. What Core hands the proxy, and what it hands nobody else (INV-COD-29, INV-COD-30)

Core's admission of a coding call computes the session's policy as before (workspace-session.md,
section 4). After its transaction and before it asks the proxy for the session's socket, it reads the
owner's rows for the policy's `credentials` (at most 8), decrypts them and builds each header: the
kind's name and its whole value. A row that cannot be read, whose payload names another host or
whose fields are not valid is left out (an unreadable or an invalid one with a fixed warning in the log),
and the requests to that host go without a credential. The entries (`{"host", "header", "value"}`) go in the `open` request on
Core's control socket, the only place where a session's socket is made, and nowhere else:

- **The answer to the sandbox service** is what it was: the network level, the list and the socket's
  name. It names no credential and no host that has one, so the service, which runs the session's
  container, never learns that one exists.
- **The proxy checks each entry again** and refuses the whole `open` (`credentials`) if the list is
  not a list of at most 8, an entry has any key but the three, a host is not an exact name of the
  session's list or is repeated, a header name is not valid, or a value is not valid or longer than
  the longest header that Core builds. A value that HTTP/1.1 cannot carry would make a client library
  print it in an error, so no entry is added to a request before this check (research E61).
- **A socket that is kept** (the same attempt, the same list and the same marks) takes the credentials
  of the call: a replaced one is in effect from the next call, and one that the owner deleted is gone.
- **The sandbox service's own control socket** cannot make or change any of this: it still only
  reads refusals and closes sockets.

## 5. What the proxy does (INV-COD-30)

Section 3 of [egress-and-abuse.md](egress-and-abuse.md) is unchanged: a request is forwarded only
if it passes the host, the TLS and `Host`, the downloads-only, the no-credential-from-the-guest and
the address checks, in that order. Only then, for the host of the tunnel that the request arrived
in, and only if the session holds a credential for that exact host:

1. a header of the guest's with the credential's name is removed, whatever it held, and the one
   header of the credential is added to the request that goes to the host; no other header changes
   and no second one is added;
2. the host is the tunnel's own, never the `Host` header of a request, which must equal it; so a
   credential goes to no other host, and a name that shares an address with the host gets none;
3. the request is as read-only as before: a push, a body other than a git fetch negotiation, an
   upgrade and a credential of the guest's are refused before this step, so nothing that the
   credential opens by upload is reachable;
4. a response is handed back as before, and a redirect is the guest's to follow: its next request is
   checked from the first step and gets the credential of the host that it names, if the session has
   one, never the previous host's.

A request that the proxy refuses never has a credential added. The log line of a request that was
written to the host with the credential has `"credential": true` beside its other fields; the line
never holds the value, the header's name or the kind, and the counts of the session are as before.

## 6. When a credential changes (INV-COD-29, INV-COD-59)

- **Replaced or deleted.** The route writes the change and a record of the withdrawal in one
  transaction, and then tells the proxy to forget the host for the owner (`forget` on Core's control
  socket, whose request is `{"op": "forget", "owner": <the owner's SHA-256>, "host": <the host>}`; the
  proxy answers how many it dropped). A try that gets no answer (the proxy is restarting or busy) is
  made again, three tries in all within about ten seconds; an answer that refuses the request ends
  these tries. The route answers 201, 200 or 204 whatever the proxy said. Every live session of the
  owner stops using the old value at once; the next call of a Run that still names the host hands the
  proxy the new credential, or none.
- **The proxy did not confirm it.** One fixed warning in Core's log says so, without an owner or a host,
  and the record stays. A program in the API's container
  (`daemons/reconcile_coding_revocations.py`, a pass every 15 seconds) asks the proxy again, 15 seconds
  later at first and then after twice as long each time, at most 15 minutes, until it confirms, also
  after Core or the proxy has restarted. While the network of coding sessions is on, a proxy whose
  socket is missing counts as away, not as told. The record and its life are in
  [data-model.md](../data-model.md) (CredentialRevocation).
- **A repeat can meet a newer credential.** A record names the owner and the host, not one value. A
  repeat that comes after the owner stored a new credential for the host drops that one from the
  running sessions too, and the next call of the Run hands it to the proxy again (section 4).
- **The window.** An admission that read the old row just before the commit can hand the proxy the old
  value after the `forget` has run. It lasts until that Run's next call, which carries the new state,
  and the value in it is one that the owner had stored a moment before.
- **The account is erased.** The quarantine records, in its own transaction, that the proxy has to
  forget every credential of the owner. The step that deletes the account tells the proxy, and deletes
  nothing (409) before the proxy has confirmed this and every other record of the owner; it then
  deletes the rows with the owner's other credentials, and the records themselves. A `PUT` is refused
  from the quarantine on (409). The same `forget`, which names no host, also drops the owner's answers
  from the proxy's cache of anonymous downloads when one is on, and the owner's open sessions keep none
  from then on (egress-and-abuse.md, section 9; a `forget` for a host changes neither).
- **The operator turns the setting to 0, withdraws the owner's permission or denies the host.** Nothing
  is deleted. Admission hands the proxy no credential from the next call on, and a new declaration is
  refused, so nothing is added; the rows can be read and deleted.

## 7. What the model is told

The instruction block (coding-tools.md, section 3) says of a session with network that "no credential
can be sent". For each host of the Run's `credentials` that the owner has a stored credential for
(read from the rows, never decrypted), it adds: "The proxy adds the owner's own credential to requests
for `<hosts>`, so do not look for one, ask for one or put one in a URL." It names no value, kind or
header. A host named in the declaration with no stored credential is not named.

## 8. Limits, and what remains (research R22)

- **A credential is the owner's, for the host that the owner chose.** The proxy adds it to every
  allowed download from that host, so whatever that host does with an authenticated request, the
  session can cause: a read of private data (the point), a download that costs the owner's quota, and
  a `GET` that the host treats as a change. The owner stores a token that opens what the session needs
  and no more; the platform cannot know a host's scopes.
- **A host can reflect it.** A host that echoes the request's headers in a response shows the
  credential to the session, and so to the model. The guest still cannot send it anywhere but as a
  download request to a listed host (it cannot set `Authorization`), but a name in a URL is a channel
  to a listed host (research R8). The owner names only hosts they trust with it.
- **The proxy's memory.** A compromise of the proxy exposes the credentials of the sessions that are
  live in it, and only those: they exist in memory for the session's life (at most four hours), never
  on disk or in a log, and the proxy has no way to Core's database or to its key.
- **The window of section 6**, and a stored credential that cannot be read (its key was replaced and not
  kept as a retired one, INV-INF-31), which the instruction block may still name.
- **A proxy that is up and does not answer** keeps a withdrawn credential for the sessions that hold it
  until it answers a repeat, or the session ends. One that restarted has none left.

## 9. What it proves

Offline (`tests/invariants/test_coding_credentials.py`, INV-COD-29 and INV-COD-30, with INV-COD-01,
INV-COD-14 and INV-COD-16 restated): the routes against Core's real service and ORM with the real
cipher (the answers and the rows never hold the value, a reader of another owner sees nothing, the
cap counts this kind only, a replacement is 200, a delete or a replacement makes the proxy forget, a
body that is too long or chunked is cut at the same limit, a credential that cannot be read is
missing, a read-only key is refused); the table of what is accepted for each kind, at its limits,
with the wire form of each; the declaration's refusals and the snapshot (sorted, deduplicated, only
when it names a host, a denied name under an operator's wildcard refused); the session policy from
the setting; the admission (the entries go to the proxy and the answer to the sandbox service names
none, a bad row is left out); the real proxy on real Unix sockets and a local TLS upstream (exactly
one header for the tunnel's own host, the guest's header of that name dropped, none for a refused
request, none for a redirect's next host, none to another name, every refusal of section 5 of the
egress contract intact, the log's flag and a canary that no line holds the value, a kept socket taking
the call's credentials, `forget`, the checks of the open request, the sandbox's control socket
unable to open or forget); erasure; and the instruction block.

Offline (`tests/invariants/test_coding_revocations.py`, INV-COD-59): a replacement and a deletion are on
record from their own transaction and are repeated until the proxy confirms; the pauses double from 15
seconds to 15 minutes, and a missing socket confirms nothing while the network is on; the program is
started with the API and outlives a pass that fails; a confirmed record goes after a day and a waiting
one never; an erasure waits for its records and deletes them, and those of another owner stay; no
record and no log line holds an owner's id, a token or a value.
