# Contract: pushes from coding sessions, through the platform's git proxy (phase 2c)

Decided on 2026-12-19 (research D49, which supersedes D18): a coding session may fetch from and push
to the one repository that its workspace was created from, through a git proxy of the platform that
holds the credential outside the session. The model is Claude Code's cloud sessions, whose GitHub
proxy keeps the real credential outside the session's VM and refuses branch deletions and pushes of
anything but a branch (research O13, O24), made narrower where a service that any owner with credit
can use needs it: one repository that its owner bound, one branch that the platform names, created
or fast-forwarded only, and a credential minted for each session that can write that repository's
contents and nothing else. Built by the phase 2c pull request (2026-12-19): its rules are INV-COD-19
to INV-COD-24 of the context `coding` ([invariants.md](invariants.md)), and the constitution change
that it needed, step 3 of the amendment in [plan.md](../plan.md), is version 4.0.0. The egress proxy
of phase 2b is unchanged: it still refuses every push and every credential
([egress-and-abuse.md](egress-and-abuse.md)). Pull requests from the session's branch, which Core
opens at the owner's request and the session never does, were added on 2026-12-19 (section 10,
INV-COD-25, research D80), and the operator's choice of git host among GitHub's kinds (github.com,
a GHE.com subdomain or a GitHub Enterprise Server) the same day (section 11, INV-COD-26, research
D81). Since 2027-01-01 an owner chooses the repository and the branch from lists (section 12, INV-COD-61, research D155).
Sessions: [workspace-session.md](workspace-session.md). Tools: [coding-tools.md](coding-tools.md).

## 1. What changes

| | Phases 2a and 2b | Phase 2c |
|---|---|---|
| The result | a diff or an archive that the owner exports and pushes from their side | the same, and, when the Run asks for it, commits that the session pushes to its own branch of the workspace's repository |
| A credential | none, anywhere in a session's path | an installation token of the operator's GitHub App, minted by Core for one session, narrowed to one repository and its contents, held by the git proxy alone |
| Where the files come from | an archive that the owner uploads; public clones through the egress proxy | also a workspace created from a repository that the owner names and that their linked account can read |
| A push | refused by the egress proxy | through the git proxy only: it creates or fast-forwards the session's own branch; never a deletion, a tag, another branch or a forced update |

Nothing changes for a Run that does not ask for git, for a workspace imported from an archive, or
for a deployment that leaves the switch off (the default).

## 2. The operator's app, the owner's link and the workspace's repository (INV-COD-22)

### The operator's app

The operator registers a GitHub App for the deployment: the hosted platform's own, or a self-hosted
operator's own (contracts/clients-and-self-hosting.md, section 4). Its repository permissions are
Contents (read and write) and Metadata (read, which GitHub always grants), and, for an operator who
lets owners open pull requests from their sessions' branches (section 10), Pull requests (read and
write); nothing else. It has no webhook and no device flow. Its private key and its client secret are files that only Core's API
reads (`CODING_GIT_GITHUB_PRIVATE_KEY_FILE`, `CODING_GIT_GITHUB_CLIENT_SECRET_FILE`): the API signs
the app's short-lived JSON Web Tokens with the key, and the key never reaches the git proxy, the
sandbox service or a guest. A key that is missing or cannot be read turns git off for every session
and the log names the setting, never its value.

The app is installed on a repository by someone who administers it (the repository's owner, or an
organisation's administrator, who chooses all repositories or a list). The installation is the
first consent: nothing that the platform does reaches a repository on which the app is not
installed.

### Linking an account (once per owner)

| Route (Core API, owner-scoped) | Body | Answer |
|---|---|---|
| `POST /v1/git/links/github` | none | 201 `{"authorize_url": "...", "expires_at": "..."}` |
| `POST /v1/git/links/github/complete` | `{"code": "...", "state": "..."}` | 200 the link |
| `GET /v1/git/links/github` | none | the link, or 404 `Git account link not found` |
| `DELETE /v1/git/links/github` | none | 204 |

The link: `{"host": "github.com", "account_id": 123, "login": "...", "linked_at": "..."}`. No token.

- `POST` makes a state of 32 random bytes and a PKCE code verifier (RFC 7636), kept under the
  state's SHA-256 with the owner and an expiry of `CODING_GIT_LINK_SECONDS` (600) in Redis, usable
  once, and answers GitHub's sign-in address for the app
  (`https://github.com/login/oauth/authorize`, or the same path on the deployment's git host,
  section 11, with the app's client id, the state and the verifier's `S256` challenge).
  GitHub sends the browser back to the client's own page, the callback address that the operator
  registered for the app, and the client sends the code and the state to `complete` with the owner's
  own key.
- `complete` refuses a state that was not issued to this owner, has been used or has expired, with
  one fixed text for all three; it exchanges the code for a user access token with the app's client
  id and secret and the state's verifier, reads the account's id and login (`GET /user`), revokes
  that user token at once (`DELETE /applications/{client_id}/token`) and stores the link. Core keeps
  no token of the user.
- Why the owner's own request: a sign-in address that one person started and another person opened
  would otherwise attach the second person's GitHub account to the first person's account on the
  platform (research R21). The second person's client completes it with their own key, and the state
  is not theirs, so nothing is linked. The verifier does the same for a code that leaked from
  another person's sign-in (a log, a referrer, a shared address): GitHub issued it for that
  sign-in's challenge, so an exchange with this state's verifier fails and nothing is linked.
- One link per owner and host; a new link replaces the old one. The link proves who the owner is
  on GitHub and gives the platform nothing to act with: every action uses the app's installation
  token, checked against this account's access (section 6).
- Deleting the link, replacing it by a new one, or the owner's erasure makes Core close the git
  sockets of the owner's sessions at once, which revokes their tokens; a closing that the git proxy
  did not confirm stays on record and is repeated until it does (INV-COD-59, section 6). The bindings
  stay, unusable until a link's account can use them.

### Creating a workspace from a repository

`PUT /v1/threads/{thread_id}/workspace` (workspace-session.md, section 2) gains a third body:

```json
{"repository": "github.com/acme/app", "branch": "fix-parser", "base": "main"}
```

| Field | Rule |
|---|---|
| `repository` | required: `github.com/<owner>/<name>` (the deployment's git host in place of `github.com`, section 11), as GitHub spells names (letters, digits, `-`, `_`, `.`), with no `.git`, path, query or user information |
| `branch` | optional: the session's branch, written after the operator's prefix (`CODING_GIT_BRANCH_PREFIX`, `projectdavid/` by default): letters, digits, `.`, `_`, `-` and `/`, at most 100 characters, no `..`, `//` or `@{`, not starting with `-`, `.` or `/`, not ending with `/`, `.` or `.lock`; default `thread-<thread id>` |
| `base` | optional: the branch the work starts from when the session's branch does not exist yet; default the repository's default branch |

Core checks, in this order, each with a fixed text (section 8): git for coding sessions is on and
the owner is permitted; the owner has a link; the app is installed on the repository
(`GET /repos/{owner}/{repo}/installation`) and the linked account can read it (its permission from
`GET /repos/{owner}/{repo}/collaborators/{login}/permission` is `read`, `write` or `admin`, or the
repository is public). The permission counts only when the answer's `user.id` is the `account_id`
that was linked: a login can pass to another account (a rename frees the old one), so an answer for
another account, or one that names none, is `none`, at the clone, at each push's token and at a pull
request. The answers for a repository that does not exist, one without the app and
one that the account cannot read are the same, so the route tells an owner nothing about
repositories they cannot read. Last, Core reads the repository (`GET /repos/{owner}/{repo}`) for
the id and full name that the binding keeps, and refuses a session's branch that is the
repository's default branch.

Then the workspace is cloned, in a one-off sandbox execution like an archive's import: Core mints a
token that can read the repository (section 6), opens a git socket for that execution only, and
asks the sandbox service to clone; the execution's only way out is that socket, it runs `git clone`
of the whole history (no shallow or partial clone in phase 2c), checks out the session's branch
when it exists on the host and otherwise makes it from `base`, and sets the branch's upstream so
that a plain `git push` pushes it. The tree is the clone, `.git` included; the baseline is a copy of
the checkout without `.git`, made in the same execution. Core then closes the socket, which revokes
the token, and stores the binding: the repository's id and full name, the branch and the commit it
started from. A clone over the workspace limit or longer than `CODING_GIT_CLONE_SECONDS` (300) is
refused and nothing is kept.

- The workspace's status gains `repository`, `branch` and `base_commit` (`null` for a workspace
  imported from an archive).
- The binding belongs to the workspace: it is replaced with it, refused while a session is live
  (409), and deleted with it, with its thread, by its owner and by the owner's erasure (INV-COD-04).
- The model never names a repository: nothing in a Run, a tool call, a file or a request to the
  git proxy binds, rebinds or widens a binding.

## 3. The declaration (INV-COD-01, INV-COD-19)

```json
{"type": "coding", "mode": "build", "git": "push"}
{"type": "coding", "mode": "build", "git": "fetch", "network": "allowlist"}
```

| Field | Rule |
|---|---|
| `git` | optional, phase 2c: `none` (default), `fetch` or `push`; any value but `none` needs `build` or `approve` mode (a plan-mode session's workspace is read-only, so it could not fetch either; in approve mode, task T045, `git push` is a command that waits for the owner's yes like any other) |

Refused with 422 and a fixed text when the Assistant is created or updated, after the refusals of
coding-tools.md, section 1: a value other than the three, or `fetch` or `push` while the operator's
switch is off or the owner is not permitted (`Git for coding sessions is not enabled.`); `fetch` or
`push` with `plan` (`The coding tool's git access needs build or approve mode.`). As for network, an Assistant
that declares git while its owner is not permitted can be updated only with `git` removed.

**GitPolicy.** At each admission Core computes, from the Run's snapshot, the operator's settings,
the workspace's binding and the owner's link as they are then: `{"git": "none"}`, or
`{"git": "fetch"}` or `{"git": "push"}` with the repository's full name and the session's branch. A
session whose GitPolicy differs from the one it opened with closes with `git_changed` before the
call runs, and the call opens a new session with the new policy (as `network_changed` does, research
D48). A Run that asks for git on a workspace without a binding gets `none`, and its instruction
block says that the workspace has no repository.

## 4. The only path to the repository (INV-COD-19)

```text
gVisor guest (--network=none: loopback only, no resolver)
  git fetch, git push ──url.<relay>.insteadOf──> http://127.0.0.1:3129/github.com/acme/app
    ──the guest helper's relay──> the session's own git socket, alone at /run/git (--host-uds=open)
                                                                              ▼
git proxy (Core's code in a container of its own, on a network that reaches the internet only)
  repository, service and push checks ──> token added ──> principle VI, pin ──> TLS to github.com
```

- The session's environment points git at the relay for the bound repository only, through
  `GIT_CONFIG_COUNT` entries: `url.http://127.0.0.1:3129/github.com/<owner>/<name>.insteadOf` set to
  `https://github.com/<owner>/<name>`, `git@github.com:<owner>/<name>` and
  `ssh://git@github.com/<owner>/<name>`, so the remote `origin` that the clone wrote goes through
  the proxy and an SSH address of the same repository is served the same way. The author and
  committer of the session's commits are the operator's agent identity (`CODING_GIT_AUTHOR_NAME`,
  `CODING_GIT_AUTHOR_EMAIL`); the model may change them, and nothing depends on them, since GitHub
  attributes the push to the app.
- The guest holds no credential. As with the egress proxy, a connection on the session's socket is
  that session's, whatever the guest sends; the proxy serves the grant that Core gave for that
  socket and nothing else. The relay is plain HTTP on the guest's loopback, passes bytes and decides
  nothing; only the session's socket carries it, and the proxy speaks verified HTTPS to the host.
- **Core opens the sockets** (research D53). The git proxy listens on a control socket in a volume
  (`coding_git_control`) that only Core's API and the proxy mount. Core opens a session's socket
  there with the session's grant (the repository's id and full name, the branch, `fetch` or `push`,
  the token and its expiry), replaces the token, reads the session's pushes and closes the socket.
  The per-session sockets live in a second volume (`coding_git`) that the proxy writes and the
  sandbox service mounts read-only; the sandbox service mounts one session's directory alone at
  `/run/git` and starts the session with gVisor's `--host-uds=open`, as for the egress socket. The
  admission answer gives the sandbox service the socket's name, the repository's name and the branch
  (for the guest's configuration and the instruction block), never the token. Unlike the egress
  proxy's sessions (research R16), a process that escaped into the sandbox's container can neither
  open a git socket nor choose its repository.
- **The proxy** is `src/api/entities_api/gitproxy`, started from Core's API image as
  `python -m src.api.entities_api.gitproxy` by a service of its own (`coding-git`): its own network
  (`coding_git_network`), joined by no other service and reaching the internet only; the egress
  proxy's wall in its own network namespace (research D46) and its public resolvers; root given up
  before it serves, with no capability and no way back, on a read-only root file system; its own
  settings only, never the deployment's configuration file. It keeps the live tokens of the sessions
  it serves in memory only, and holds nothing else of the platform.
- The git socket is independent of the egress socket: a session may have git with network `none`,
  and then the bound repository is all it can reach.
- When the git proxy stops, or Core closes a session's socket, the session cannot fetch with a
  credential or push at all; nothing is ever sent another way, since the egress proxy refuses every
  push and every credential whatever happens (INV-COD-16).

## 5. What the git proxy forwards (INV-COD-20, INV-COD-21)

Each request is checked in this order; the first failure refuses it (section 8), and nothing after
that step is done. The request bound of section 6 is counted first, refused requests included.

1. **The repository.** The path is `/github.com/<owner>/<name>` (with or without `.git`) followed by
   a service path, for the session's bound repository: compared, with case ignored, with the full
   name that the binding keeps, which the guest's configuration uses. Any other repository, path or
   host is refused. The upstream address is built from the grant, never from the request: from the
   current full name that the token's answer gives, which differs after a rename or a transfer.
2. **The service.** Only git's smart HTTP protocol: `GET .../info/refs?service=git-upload-pack` and
   `POST .../git-upload-pack` (a fetch, in protocol version 0, 1 or 2), and, for a grant of `push`,
   `GET .../info/refs?service=git-receive-pack` and `POST .../git-receive-pack`. Everything else is
   refused: git's dumb protocol, Git LFS (`.../info/lfs/...`), archives, the host's API, other
   methods and other paths.
3. **No credential from the guest.** A request that carries `Authorization` or
   `Proxy-Authorization` is refused, and a `Cookie` header is removed, as by the egress proxy.
4. **The push advertisement.** In the answer to `info/refs?service=git-receive-pack` the proxy
   removes the capabilities `delete-refs`, `push-options` and `push-cert` and adds `no-thin`, so
   that git asks for nothing that would be refused and sends a pack whose deltas all have their
   bases in the pack (research O26).
5. **The push.** The proxy reads the whole request, at most `CODING_GIT_PUSH_BYTES`, before any of
   it reaches the host, and forwards it only when: it holds exactly one command; the command's ref
   is `refs/heads/<prefix><branch>` of the grant; its new id is not zero (no deletion); there is no
   `shallow` line, no push option and no certificate; the pack is version 2 with SHA-1 ids; and the
   update is a creation (an old id of zero, which the host refuses when the branch exists, research
   O26) or a fast-forward. The proof walks the parents of the new commit through the commits that
   the pack holds: the update is a fast-forward when the walk reaches the old commit, or when the
   old commit is, or is an ancestor of, a commit where the walk leaves the pack (a commit that the
   host already holds, such as the tip of a branch that the model merged). The proxy asks the host
   about such a commit with the session's token
   (`GET /repos/{owner}/{repo}/compare/{old}...{commit}` answers `identical` or `ahead`), at most 8
   times a push; this is the proxy's only use of the host's API. An update that is not proved is
   refused as not a fast-forward, and the model is told to fetch and merge rather than rewrite. The
   pack reader resolves deltas inside the pack only, each once and in whatever order the pack holds
   them, and bounds the objects it reads, the bytes it inflates and the bytes it keeps: the size
   that a delta states is asked of the last bound before a byte of it is built, and a pack whose
   delta makes more than it states is refused at that step. So the reader's work grows with the
   pack and no faster, and it and the walk of the commits run beside the proxy's other connections
   (tasks T099, GAP-68; research M19 for the alternative that needs no reader).
6. **Upstream.** The proxy adds `Authorization` with `x-access-token` and the session's token (the
   form GitHub documents for installation tokens over HTTPS, research O25), resolves `github.com`
   (and `api.github.com` for step 5's question) through public resolvers, applies principle VI's
   policy to every address and pins the checked one for the session, verifies the host's certificate
   against public roots (`certifi`) with TLS 1.2 or later, and streams the host's answer back. It
   follows no redirect: a redirect is answered as an unreachable host.
7. **Bounds** (section 6).

A push refused at step 5 is answered as git's own status report, in the form the client asked for
(`unpack ok`, then `ng <ref> <reason>`), so that git prints ` ! [remote rejected] <ref> (<reason>)`
and the model reads why. Every other refusal is a 403 or 429 with a fixed text.

A push that passes the checks reaches the host once (tasks T082, research D87): the proxy sends it
on a connection opened for it, closing the one kept from git's discovery, and never sends it again,
since a connection that drops before the answer may have carried a push that the host took. When
no whole answer comes back (the connection drops, or the request's time or a bound runs out), git
is answered at once, while nothing of an answer has gone to it, with its own report, `ng <ref> the
host's answer was lost, so the push may have landed: fetch before pushing again`; git prints it
beside the branch, and its HTTP client, which sends a request again on a kept connection that
closes without an answer, does not send the push again. git's next push reads the branch from what
the host advertises, so a push that landed shows as up to date.

What the host refuses on its own reaches git as the host's own report: a push that adds or changes a
file under `.github/workflows/`, since the token never has the `workflows` permission (research
O25, D55); a push that the repository's branch rules or rulesets refuse; a file over the host's size
limit; and a secret that the host's push protection finds, where the repository has it.

## 6. The credential, bounds, record and switches (INV-COD-23, INV-COD-24)

### The credential

- **Minted by Core** (the API), for one session or one clone at a time, after the admission's
  transaction has ended, never under the Run's row lock:
  `POST /app/installations/{installation_id}/access_tokens` with `repository_ids` holding the bound
  repository's id alone and `permissions` of `{"contents": "read"}` (`fetch`, and the clone) or
  `{"contents": "write"}` (`push`). GitHub adds read access to the repository's metadata; the token
  can do nothing else: no workflow file, pull request, issue, release, setting or other repository.
  It is valid for at most one hour, GitHub's limit (research O25).
- **Checked before each mint**: the installation still covers the repository, and the linked
  account's permission is `write` or `admin` for `push`, at least `read` (or a public repository)
  for `fetch`. A failed check mints nothing: the session's git is unavailable until an admission
  whose check passes.
- **Replaced** at an admission once it is `CODING_GIT_TOKEN_REFRESH_SECONDS` (1,800) old, after a
  new check, and the old token is revoked (`DELETE /installation/token`). An access that the owner
  loses on GitHub therefore reaches a live session within 30 minutes and its next call, and the
  hour's expiry bounds a token that nothing replaced.
- **Handed to the git proxy only**, over its control socket. It is never stored (no table, file,
  ledger event or log line), never in the admission answer, the sandbox service, the guest, a stream
  frame or an error text.
- **Revoked** when Core closes the session's socket: when the sandbox service reports the session's
  closing, when the attempt ends, when the link is replaced or deleted, when the owner enters erasure
  and when the switch is turned off. The proxy also drops a token at its expiry, uses none for more
  than an hour after it received it, whatever expiry Core gave (research D60), and Core revokes a
  clone's token as soon as the clone ends. The host is asked to revoke a token three times at most;
  what it did not answer expires on its own within the hour.
- **A closing that the proxy missed is repeated** (INV-COD-59). A link that is replaced or deleted and an
  erasure that begins put the closing of the owner's sockets on record in the transaction of the
  change. Core tells the proxy at once, three times at most, and what the proxy did not confirm is
  repeated by a program in the API's container, 15 seconds later at first and then after twice as long
  each time, at most 15 minutes, until it does. While git is on, a proxy whose control socket is
  missing has confirmed nothing. The erasure deletes nothing of the account before that. The record is
  the one of the network credentials ([network-credentials.md](network-credentials.md), section 6;
  [data-model.md](../data-model.md), CredentialRevocation).

### Bounds (per session; as everywhere in this design, `0` does not mean unlimited)

| Bound | Default | Setting | When it is passed |
|---|---|---|---|
| requests per minute | 120 | `CODING_GIT_REQUESTS_PER_MINUTE` | 429 with a fixed text |
| connections open at once | 4 | `CODING_GIT_MAX_CONNECTIONS` | the new connection gets the same 429 |
| bytes received | 2 GiB | `CODING_GIT_BYTES_IN` | the fetch that passes it is cut, and every later request is refused |
| bytes of one push | 64 MiB | `CODING_GIT_PUSH_BYTES` | refused before any of it is forwarded |
| pushes | 60 | `CODING_GIT_PUSHES_PER_SESSION` | every later push is refused |
| time per request | 300 s | `CODING_GIT_REQUEST_SECONDS` | the connection is closed |
| a clone when the workspace is created | 300 s and the workspace limit | `CODING_GIT_CLONE_SECONDS`, `CODING_WORKSPACE_BYTES` | the workspace is not created |

A bound that is not a positive integer stops the proxy with a message that names the setting. The
sessions per owner and the other bounds of a session are those of workspace-session.md, section 6.

### Record

- **The proxy's log**: one line per request (`coding_git_request`, JSON) with the session, the owner
  as the SHA-256 of the owner's id, the repository's id, the service, the method, the status, the
  outcome (`forwarded`, or the refusal's code), the bytes each way and the duration; for a push, its
  old and new commit ids and the host's result (`ok`, `rejected`, or `unknown` when its answer was
  unreadable or lost). Never a token, a header value,
  a body, a path, a repository's or branch's name, a commit message or the host's reason text. Over
  the request bound the log keeps one line a second with a count (research D47).
- **The ledger**: after each coding call, Core reads from the proxy the pushes that the session made
  during the call and writes one `coding_push_finished` event for each, with the call's Action, in
  the transaction that records the call's end: `outcome` (`pushed`, `refused`, `rejected` by the
  host, or `failed`: the host's answer was unreadable or, since T082, lost after the push left
  whole, so its result is unknown), `refusal_code`, `old_commit`, `new_commit`, `pack_bytes` and
  `duration_ms` (data-model.md). No event holds a repository's or branch's name: the thread's binding names them
  for its owner. `coding_session_opened` gains `git` (`none`, `fetch`, `push` or `unavailable`) and
  `coding_session_closed` gains `git_requests`, `git_refused`, `git_pushes`, `git_bytes_in` and
  `git_bytes_out`.
- **The client**: the call's `coding_result` frame gains `pushes`, one entry per push with the
  branch, the outcome and the old and new commit ids (clients-and-self-hosting.md, section 3); it is
  never stored or logged, as for every coding frame (INV-COD-18).
- **The host**: GitHub records each push as the app's, in the branch's history and the repository's
  own audit records.

### Switches

| Setting | Default | Effect |
|---|---|---|
| `CODING_GIT_ENABLED` | `false` | off: no link or binding can be made, a declaration that asks for git is refused, Core closes every git socket (which revokes every token) and the proxy serves nothing |
| `CODING_GIT_OWNERS` | empty (nobody) | the owners who may use git; `*` means every owner; rollout as for network: listed owners first, then every owner |
| `CODING_GIT_DENIED_OWNERS` | empty | owners refused even when listed |
| `CODING_GIT_BRANCH_PREFIX` | `projectdavid/` | the prefix of every session's branch; it must be a non-empty path that ends with `/`, so that a session's branch never has the name of a branch that people use (`main`, `release/2.1`); a binding whose branch is the repository's default branch is refused as well (section 2) |
| `CODING_GIT_GITHUB_APP_ID`, `CODING_GIT_GITHUB_APP_SLUG`, `CODING_GIT_GITHUB_CLIENT_ID` | none | the operator's app (the slug gives owners the installation address); read by the API only |
| `CODING_GIT_GITHUB_PRIVATE_KEY_FILE`, `CODING_GIT_GITHUB_CLIENT_SECRET_FILE` | none | files that only the API mounts |
| `CODING_GIT_AUTHOR_NAME`, `CODING_GIT_AUTHOR_EMAIL` | none (needed when the switch is on) | the agent identity of the session's commits |
| `CODING_GIT_CONTROL_DIR`, `CODING_GIT_RUN_DIR` | `/run/coding-git-control`, `/run/coding-git` | the two volumes, as the API, the proxy and the sandbox service mount them |
| `CODING_GIT_LINK_SECONDS`, `CODING_GIT_TOKEN_REFRESH_SECONDS` | 600, 1,800 | how long a sign-in may take; when a token is replaced |

Core reads the switches, the app's settings and the prefix; the proxy reads the switch, its two
directories and the bounds; the sandbox service reads only the run directory. A setting of Core
that is not valid turns git off for every session and the log names the setting, never its value.

## 7. Threats and what stops them

| Threat | What stops it | What remains |
|---|---|---|
| **Theft of the credential** by code in the session | The guest never holds it: the session's socket is its identity. The proxy refuses credentials from the guest. The token lives in the proxy's memory only, narrowed to one repository and its contents, for at most an hour, replaced within 30 minutes and revoked at close, and a closing that the proxy missed is repeated (section 6); the app's key stays in the API. | A compromise of the git proxy exposes the live tokens of the sessions it serves: each for one repository's contents, for less than an hour. |
| **Exfiltration of the owner's code to another repository** by injected instructions (a README, a package, a page) | The proxy serves the one repository that the owner bound, and the token is valid for that repository only. The egress proxy still refuses every push and every credential, so a token pasted into a prompt or planted in a file cannot push through it. | Nothing leaves for another repository. What the agent pushes lands on its own branch of the owner's repository, public if the repository is. |
| **Destroying work** (deleting or rewriting branches, the default branch, tags, releases) | One branch, named by the platform under the operator's prefix; created or fast-forwarded only, proved from the pack and the host's own answer; deletions, tags, other refs, unproved updates, `shallow` lines, push options and signed pushes are refused before anything is forwarded. | The session's own branch holds whatever the agent commits; the owner reviews it before merging it. |
| **Pushed code runs in the repository's automation** with its secrets (a changed test or build script that a workflow runs on every push) | The token never has the `workflows` permission, so GitHub refuses a push that adds or changes a workflow file (research O25, D55). The session's branch always starts with the operator's prefix, which an owner can leave out of workflows that hold secrets or protect with rulesets. | A workflow that runs on a push to any branch runs the agent's code with the secrets it is given. The owner treats the session's branch like an outside contributor's: such workflows leave out `<prefix>**`, or secrets go only to protected environments (quickstart.md; research R17). |
| **Reaching a repository that the owner cannot reach** | A binding needs the owner's linked account to read the repository, proved by GitHub's own sign-in that the same owner completed; every token needs the app's installation on the repository and that account's `write` (push) or `read` (fetch) access, checked again at each token; links and bindings answer another owner like missing ones. | A person who may write to a repository can let the agent push to it: that is the access GitHub gives them, through the app that the repository's administrators installed. |
| **Link confusion** (a sign-in that one person started, completed in another person's browser), or **a stolen code** completed in another owner's sign-in | The state belongs to the owner who started it, is used once, expires after 10 minutes, and `complete` must come with that owner's own key; the code is exchanged with that state's PKCE verifier, which a code from another sign-in does not match (research R21). | None in the platform; GitHub's sign-in page names the app, and the link names the account. |
| **A sandbox escape into the sandbox service's container** | The container holds no token, cannot reach the proxy's control socket and cannot open a git socket; the git sockets it can reach are those of live sessions, each serving one repository and one branch, fast-forward only, within bounds, each request logged. | Such an escape could push fast-forward commits to the branches of the sessions alive at that moment, as it could already read every workspace (spec 013's escape; research R20). |
| **Abuse of the host** (floods, many pushes, huge packs) | The bounds of section 6, sessions per owner, the owner gates, the log with the owner's hash, the switch, and the host's own limits. | Pushes appear on GitHub as the operator's app's, so an owner's abuse touches the app's standing; the bounds and the record limit it (research R19). |
| **The proxy as a target** (hostile requests and packs) | Its own container and network, no route to the platform, no privilege once it serves, the wall in its namespace, a pack reader with bounds on objects, inflated bytes and kept bytes, whose work grows with the pack and no faster and never holds up another session's connection, no content logged or stored, fail closed. | A flaw in the pack reader runs in an unprivileged container that holds live tokens (research R18). |
| **Pull requests, comments and other calls to GitHub's API from the session** (injected text that opens, comments on or closes pull requests and issues) | The session reaches no API: the git proxy forwards git's smart HTTP protocol of one repository only, and its token has the contents permission alone. A pull request is opened only by Core, at the owner's request through Core's API, from the session's branch, with a token minted for that request, narrowed to the repository and to pull requests, and revoked before the answer (section 10). | The pull request's commits are what the session pushed; the owner reviews them before merging, as any pull request. An MCP server that the owner gave the Assistant is not the session: one that can write to the host does so with its own credential, past this proxy. In approve and plan mode each call of its tools waits for the owner; in build mode none does ([coding-tools.md](coding-tools.md), section 13). |
| **A hostile repository** (hooks, links, filters, a huge history) | The clone and every git command run in the guest under gVisor, never on the host; a clone installs no hooks and runs no filter that the session did not configure; the host never opens a path of the tree; the clone is bounded by the workspace limit and its time. | What any code can do inside a session (contracts above). |

## 8. Fixed texts

From the git proxy, as the body of a 403, 429 or 502 (the model sees what git prints):

| Case | Status | Text |
|---|---|---|
| another repository, host or path | 403 | `This repository is not the coding session's repository.` |
| not git's smart HTTP protocol, or Git LFS | 403 | `Only git fetches and pushes of the session's repository are allowed.` |
| a push from a session that may only fetch | 403 | `This coding session cannot push.` |
| a credential header | 403 | `Credentials cannot be sent from a coding session.` |
| too many requests or connections | 429 | `Too many git requests from this coding session; wait and retry.` |
| bytes or pushes spent | 403 | `The coding session's git budget is spent.` |
| the host cannot be reached, or answers with a redirect | 502 | `The repository's host could not be reached from the coding session.` |

In a refused push, the `ng` reason (git prints ` ! [remote rejected] <ref> (<reason>)`):

| Case | Reason |
|---|---|
| a ref other than the session's branch (a tag, another branch, the default branch) | `pushes go only to the branch <prefix><branch>` |
| a deletion | `deleting a branch is not allowed` |
| an update that is not proved a fast-forward | `not a fast-forward: fetch and merge instead of rewriting the branch` |
| more than one command | `push one branch at a time` |
| `shallow` lines, push options or a signed push | `this kind of push is not allowed` |
| a push over `CODING_GIT_PUSH_BYTES` | `the push is larger than this session allows` |

The `terminal` result's fact line says `[git: not available]` after each call of a session whose Run
asks for git and that has none (no binding, no link, the app not installed, the account's access
lacking, no proxy, or a token that could not be minted), so that the model does not retry blindly.

From Core's routes:

| Case | Status | Text |
|---|---|---|
| git is off, or the owner is not permitted | 403 | `Git for coding sessions is not enabled.` |
| a state that is unknown to this owner, used or expired, or a code that GitHub refuses | 400 | `The sign-in could not be completed; start it again.` |
| a binding without a link | 409 | `Link a GitHub account first.` |
| a repository or branch that is not well formed | 422 | `The repository or branch name is not valid.` |
| a repository on another host than the deployment's git host (section 11) | 422 | `The repository is not on this deployment's git host.` |
| the session's branch is the repository's default branch | 422 | `The session's branch cannot be the repository's default branch.` |
| no such repository, the app not installed, or the account cannot read it | 422 | `The repository is not available: install the app on it and check that your linked account can read it.` |
| the clone fails | 502 | `The repository could not be cloned.` |
| the clone is over the workspace limit | 413 | `The workspace would be larger than this deployment allows.` |
| the clone takes longer than its bound | 504 | `The repository took too long to clone.` |
| GitHub cannot be reached | 503 | `Git for coding sessions is not available.` |
| an owner's lists of repositories and branches came too fast (section 12) | 429 | `Too many lists were asked for. Wait a minute.` |

The texts of the pull request route are in section 10.

## 9. What phase 2c proves (as built)

- Offline (`tests/invariants/test_coding_git.py`, INV-COD-19 to 24, with INV-COD-01, 02, 04 and 14
  restated): the real git proxy on real Unix sockets with a local stand-in host over TLS (git's own
  `git http-backend` behind a test CA, and a scripted compare route), deciding a table of requests:
  one row for each check of section 5 and each fixed text of section 8; packs made by real git for a
  creation, a fast-forward, a merge, a fast-forward past a branch that the host already holds
  (proved by the stand-in's compare answer, at most eight questions a push), a forced update, a
  creation over an existing branch, a deletion, a tag, two commands, `shallow` lines, push options
  (with options sent, and asked for with none sent), a signed push, a SHA-256 push, a pack that is
  not one, a pack of another version and a thin pack, each forwarded or refused as written, the
  refused ones leaving the stand-in's refs unchanged; a canary token that reaches the stand-in host
  and never the guest's environment or files, the admission answer, the sandbox service, a log
  line, a ledger event or a frame; the token's narrowing, refresh, hour and revocation over a
  scripted GitHub; the link's state rules (another owner's state, a used one, an expired one, a code
  from another sign-in that fails the verifier); a binding that another owner cannot read, use or
  delete, and that goes with the workspace, the thread and the owner; the clone, run in-process
  through a fetch-only socket of the real proxy; the session's runsc flags and mounts; every compose
  file that starts the sandbox runs the proxy alone on its own network and no other service mounts
  its volumes; the proxy imports nothing of Core that could read the app's key, and puts its rules in
  place and gives up root before it serves. 50 test functions (67 cases) and 66 required mutants,
  with 6 more for the restated rules. Since T082: a push whose answer is lost, to a dropped
  connection or to the request's time, reaching the host once, git told that it may have landed
  and the push recorded as failed (1 test function, 2 cases, and 4 required mutants).
- In a real gVisor session (`apps/core/tests/sandbox_isolation/test_coding_sessions.py`, with `git
  http-backend` behind the session's socket in place of the proxy and the host): the workspace is
  cloned through the socket in a one-off sandbox, on the session's branch made from `base`; the
  session sees its git socket alone, read-only; git's own push sends the session's commit, with the
  operator's agent identity, through the relay and nothing else; another repository's address has
  no way out; the guest still has no interface but loopback and no resolver; a session without git
  has neither the socket nor the variables; a session whose workspace is not the repository's clone
  has no git and says `[git: not available]`.
- On a real engine and the real GitHub (CI job `image`,
  `apps/core/tests/sandbox_isolation/coding_git_network.py`): the compose file's git proxy, started
  as the compose file starts it with git on, opens a fetch-only socket for GitHub's public sample
  repository with a grant whose token is a value that is not a credential; the sandbox service in its
  own container clones through that socket (where GitHub refuses the value, the clone's requests
  still reach it), a session asks GitHub through the socket, another repository's address has no way
  out and a push is refused before any byte of it reaches GitHub; the proxy runs as an unprivileged
  user with no capability on its own network behind its rules, its control socket is in a volume
  that the sandbox container does not mount, and its log holds no token, path or repository name.
  No stand-in host is used there: the proxy trusts only the public roots, and a setting that made
  it trust another authority would be a way around INV-COD-20 (research D62).
- Not provable in CI: a push to GitHub itself (it needs a registered app and its key, which CI does
  not hold). Before the switch is offered, the operator runs one push to a test repository through
  a test app, which also checks the token's narrowing and the refusal of a workflow file (SC-013),
  and measures a clone and a push against the bounds (tasks T071).

## 10. Pull requests from the session's branch (tasks T074, INV-COD-25)

Built on 2026-12-19, after phase 2c (research D80). The owner asks Core to open a pull request from
the session's branch; the session itself still reaches no API of GitHub's (section 7).

| Route (Core API, owner-scoped) | Body | Answer |
|---|---|---|
| `POST /v1/threads/{thread_id}/workspace/pull-request` | `{"title": "<1 to 256 characters>", "body": "<at most 65,536 characters>", "base": "<branch>", "draft": false}`; only `title` is needed, and any other field is refused (422), so a request cannot name the head | 201 and `{"number": 7, "url": "https://github.com/<owner>/<name>/pull/7", "head": "<prefix><branch>", "base": "main", "draft": false, "created": true}` when it is opened; 200 and the same fields with `"created": false` when a pull request from that branch into that base is open already |

Core checks, in this order, each with its fixed text: git on and the owner permitted; the title
(not blank) and the base (a valid branch name); the thread the caller's own (else answered like a
missing thread); the workspace bound to a repository; the owner's link; the app's installation on
the repository and the linked account's `write` or `admin` access to it; a base other than the
session's branch. The base, when it is left out, is the repository's default branch as GitHub's
answer about the repository gives it. Only then does Core mint an installation token for this
request alone, with `repository_ids` of the binding's repository and `permissions` of
`{"contents": "read", "pull_requests": "write"}` (a token wider than asked is revoked and never used,
as in section 6). GitHub opens a pull request only for a token that can read its two branches: in a
private repository, one that carries `pull_requests` alone is refused for every branch and base
(GAP-79, research O40). The app has the Contents permission in any case (section 2), and this token
cannot write them. With it Core:

1. asks GitHub for an open pull request from the session's branch into the base:
   `GET /repos/{owner}/{repo}/pulls?state=open&head=<owner>:<branch>&base=<base>&per_page=1` (the
   repository's own owner with the branch, so a fork's branch of the same name never matches);
2. when there is none, opens one: `POST /repos/{owner}/{repo}/pulls` with `title`, `head` (the
   binding's branch), `base`, `draft` and, when given, `body`.

When GitHub refuses the opening because a pull request from the branch into the base is open
(another request opened it after step 1), or its answer to the opening is lost (an error, a
dropped connection, GitHub gone), Core asks step 1's question again and answers the open pull
request with `created` false (tasks T082, research D87): a request repeated after a crash or a
retry never opens a second pull request and never fails for the one that is open. When the second
look finds none, the refusal or the failure stands. `created` is true only when GitHub answered
this request's opening.

The token is revoked before the answer, whatever GitHub answered. It is never stored, logged,
answered, or handed to the git proxy or a session. GitHub's answer is used only when it is the pull
request asked for: a positive `number`, `head.ref` the session's branch, `base.ref` the base,
`draft` a boolean and `html_url` exactly `https://github.com/<owner>/<repo>/pull/<number>` of that
repository; any other answer is treated as GitHub not being reachable. The pull request is the
app's on GitHub, as the session's pushes are (research R19). Nothing is recorded in the ledger (no
Run makes the request); Core's log names the thread and whether a pull request was opened or found
open, never the repository, the branch or the token.

The app's Pull requests permission is optional. Without it, or on an installation whose owner has
not approved it after the operator added it (GitHub keeps an installation's old permissions until
then, research O34), each request is refused with its text and nothing else changes.

| Case | Status | Text |
|---|---|---|
| git is off, or the owner is not permitted | 403 | `Git for coding sessions is not enabled.` |
| a blank title, or a title or text over its bound | 422 | `A pull request needs a title.` |
| a base that is not a valid branch name | 422 | `The repository or branch name is not valid.` |
| the thread's workspace was not cloned from a repository | 409 | `The thread's workspace was not cloned from a repository.` |
| no link | 409 | `Link a GitHub account first.` |
| no such repository, the app not installed, or the account cannot write to it | 422 | `The repository is not available: install the app on it and check that your linked account can write to it.` |
| the base is the session's branch | 422 | `A pull request goes into another branch of the repository.` |
| the app or the installation lacks the Pull requests permission | 409 | `The deployment's GitHub App cannot open pull requests on this repository.` |
| GitHub: the head is not valid (the session has not pushed its branch) | 409 | `The session's branch is not on GitHub yet.` |
| GitHub: the base is not valid (no such branch) | 422 | `The base branch does not exist.` |
| GitHub: no commits between the base and the branch | 409 | `The session's branch has no commits that the base lacks.` |
| GitHub: a pull request for those branches already exists (one that neither look found) | 409 | `A pull request from the session's branch into the base is already open.` |
| any other refusal of GitHub's (a draft where the repository's plan offers none, or GitHub's answer to too many pull requests too quickly) | 422 | `GitHub refused the pull request.` |
| GitHub cannot be reached (after an opening whose answer was lost, only when a second look finds none open), or its answer is not the pull request asked for | 503 | `Git for coding sessions is not available.` |

Clients: the SDK's `workspaces.open_pull_request(thread_id, title, body=None, base=None,
draft=False)`, and the CLI's `--pull-request`, which goes with `--push`: once the Run completes,
it asks for a pull request into the default branch, titled with the request's first line, with the
request as its text, and prints its number and address, or Core's text
([clients-and-self-hosting.md](clients-and-self-hosting.md), section 5).

Proved offline (`tests/invariants/test_coding_git.py`, INV-COD-25 with INV-COD-22, over the
scripted GitHub of section 9): each check in its order with its text, every one before any token
for pull requests is minted; the token's narrowing to the repository's id, to writing pull requests
and to reading the contents, its use for the two calls alone and its revocation before the answer,
on success and on GitHub's refusals; no proxy session, answer or log line with it; a second request
answered with 200 and
the open pull request, never a second one, and GitHub not asked to open another; a draft into
another base; GitHub's refusals told apart by their fields; the search naming the repository's
owner with the branch; an answer about another repository, branch or base, or with another
address, refused; a request that names a head refused; since T082, a request that another one beat
to the opening, and one whose opening's answer was lost to an error, a dropped connection or GitHub
going away, answered with the open pull request (`created` false) and a failure that a second look
cannot settle kept; since T107, a pull request opened in a private repository as in a public one,
where the scripted GitHub refuses, as GitHub does, a token that cannot read the contents. 4 test
functions and 22 required mutants. Not proved in CI: a pull request on GitHub itself, which needs a
registered app as a push does (section 9). The operator's test push of tasks T071 can open one, and
should do it in a private repository, where GitHub asks more of a token: the scripted GitHub refuses
only what is known of the real one, and did not know this until a request reached it (GAP-79).

## 11. The operator's git host (tasks T072, INV-COD-26)

Built on 2026-12-19 (research D81). A deployment has one git host, which only the operator names,
and every kind that it may name serves the same GitHub App model (research O35), so sections 2 to
10 hold on each, at the host's own addresses:

| `CODING_GIT_GITHUB_URL` (read by Core's API and the git proxy) | Git, the sign-in, pull requests' pages | REST API |
|---|---|---|
| left out, or `https://github.com` | `github.com` | `https://api.github.com` |
| `https://<name>.ghe.com` (GitHub Enterprise Cloud with data residency) | `<name>.ghe.com` | `https://api.<name>.ghe.com` |
| `https://<host>`, any other exact host name (GitHub Enterprise Server) | `<host>` | `https://<host>/api/v3` |

The value is an exact HTTPS origin: no port but 443, no path, query or user information, no IP
literal, and a host name of at most 64 characters (the host columns of a link and a binding). A
name under `github.com` (such as `api.github.com`) is not a host of its own, nor is `ghe.com` or a
name under a subdomain of it (such as `api.<name>.ghe.com`). A server may stand on the operator's
network, as one of principle VI's operator allow-lists for an exact origin:

- `CODING_GIT_GITHUB_NETWORKS`: a JSON list of at most 16 networks inside the private and shared
  ranges (`10.0.0.0/8`, `100.64.0.0/10`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), checked as
  the egress proxy's private origins are (egress-and-abuse.md). The git proxy then resolves the
  server's name with the policy for such an origin (every address inside those networks, one
  pinned), and its own rules make an exception for exactly those networks, before the rules that
  refuse private addresses. Without it, every address of the server must be public.
- `CODING_GIT_GITHUB_CA_FILE`: the absolute path of a PEM file of the operator's CA certificates
  (at most 1 MiB), which the git proxy reads as root before it gives root up and Core's API reads
  at its start; both trust it for the server alone, beside the public roots, and still verify the
  server's name.

Both are refused for github.com and GHE.com, whose certificates are public. A setting that is not
valid, or a CA file that cannot be read, turns git off in Core's API and stops the git proxy, and
the log names the setting, never its value. The server is not one of the egress proxy's private
origins: a session's downloads never reach it. Its name must resolve in the git proxy's container:
the compose files give the proxy public resolvers, so an operator whose server has a name on a
private DNS adds its address in their own override file, beside the CA file's mount for the `api`
and `coding-git` services (clients-and-self-hosting.md, section 4).

What follows from the host:

- A link and a binding record the host they were made on, and count only while that host is the
  deployment's: on another host, or while the setting is not valid, none admits a session, binds a
  workspace, opens a pull request or is answered (`GET /v1/git/links/github` answers 404). After the
  operator changes the host, an owner links their account there and creates their workspaces again.
  `DELETE /v1/git/links/github` deletes the owner's links on every host, since those of an earlier
  host can no longer be read; the owner's erasure deletes them all as before.
- Repositories are named `<host>/<owner>/<name>` with the deployment's host; a repository on
  another host is refused (`The repository is not on this deployment's git host.`) before the
  owner's link is read.
- The admission answer names the host beside the repository; a session's git configuration sends
  the repository's addresses on that host to the relay (`https://<host>/...`, `git@<host>:...`,
  `ssh://git@<host>/...`, and for GHE.com `<name>@<name>.ghe.com:...`, its own SSH user), the
  workspace's clone sets its origin to `https://<host>/<owner>/<name>`, and a session whose host
  changed is closed before its next call (`git_changed`).
- The git proxy accepts only requests that name the deployment's host and the session's repository
  (section 5), forwards them to the host's own name and asks the host's REST API about a commit's
  ancestry (`/api/v3/repos/...` on a server).
- PKCE: GitHub documents the sign-in's challenge for github.com and GHE.com, not for GitHub
  Enterprise Server (research O35). Core sends it to every host; a server that ignores it still
  exchanges the code only with the app's client secret, for the state that Core issued to the
  owner, so a sign-in that one person started still cannot link another person's account.
- The CLI's `--push` names the repository of the checkout's remote on whichever host the remote
  names (`https://`, `ssh://` or the `user@host:` form). A remote on github.com goes to Core as
  before; a remote on any other host goes only when Core answers that the owner's link is on that
  host, and the CLI refuses it otherwise before it makes a thread. On a deployment whose host is
  not github.com, Core refuses a github.com remote when it makes the workspace (the fixed text
  above).

GitLab and Bitbucket are not served: neither mints a credential that principle IX allows for a
session (one repository's contents, at most an hour, minted for that session), so they wait for the
maintainer's decision M20 (tasks T075).

Proved offline (`tests/invariants/test_coding_git.py`, INV-COD-26 with INV-COD-19 to 23): the
setting's kinds and refusals, the networks' and the CA file's checks; Core's calls to a GHE.com
subdomain and to a server at their own addresses only, with a redirect out of the REST API refused;
the operator's CA trusted for the server's own name and not instead of the name's check; the
server's name resolved inside its networks only, and as a public host without them; the real git
proxy cloning, pushing and proving a fast-forward against a stand-in server whose certificate only
the operator's CA vouches for, its compare under `/api/v3`, a guest that names github.com refused;
the git proxy's rules made with exactly the server's networks, its CA read before its rules and a
CA that cannot be read stopping it; the host carried from Core's clone call through the sandbox to
the clone; the links and bindings of github.com counting for nothing on a server, a link made on
the server, a binding and a session there, and the owner's links deleted on every host. 10 test
functions (7 of its own, and the restated tests of INV-COD-19, INV-COD-23 and INV-COD-24 that check
the host too) and 45 required mutants. Not proved in CI: a real GitHub Enterprise Server or GHE.com
enterprise, which needs a registered app there.

## 12. Lists to choose from (tasks T256, INV-COD-61)

Two routes let a client offer what a workspace can be made from. Both answer the owner of the key, for the account that they
linked, and take nothing else as proof of a right.

`GET /v1/git/repositories`, with `?account=<login>` for one organisation or person:

```json
{
  "host": "github.com",
  "accounts": ["octocat", "acme"],
  "repositories": [
    {
      "repository": "github.com/acme/app",
      "private": true,
      "default_branch": "main",
      "can_push": true,
      "pushed_at": "2026-12-31T18:20:00Z"
    }
  ],
  "complete": true
}
```

- `repositories` holds the last pushed to first, each with the name that `PUT .../workspace` takes as `repository`.
  Archived ones are left out, since nothing can be pushed there. `can_push` is false where the linked account may only read:
  a session can work there and cannot push.
- `accounts` are those whose repositories are in the list. `complete` is false where there are more than the list holds or a
  part of it could not be read. It is false too where an `account` was named, other than the linked one, and nothing of it is
  listed: Core does not say whether the app is there. Of an organisation that is looked at without being named, that there is
  more is said only beside a repository of it that is listed.
- Without `account`, Core looks at the linked account and at the organisations that it shows in public (at most 10), also
  where the app is on one of them and not on the account itself. With it, at that one account alone. A membership that the
  account hides is in no list and no reason to call it incomplete: a client lets its user type a name as well.

Of whose installation of the operator's app an owner sees what:

| The installation is on | Listed |
|---|---|
| the linked account, which the host's answer names by its id | every repository that it covers |
| an organisation or another person | one that the linked account can write to, and a private one that it can read |
| an account of which nothing may be listed | the same answer as for an account without the app and for one that does not exist: an empty list that is not whole |

A public repository of somebody else's that the linked account can only read is not listed: everybody can read it, and that
the app is installed there is its owner's affair. It can still be named when the workspace is made.

`GET /v1/git/repositories/{owner}/{name}/branches`:

```json
{
  "repository": "github.com/acme/app",
  "default_branch": "main",
  "branches": ["main", "next", "release/2"],
  "branch_prefix": "projectdavid/",
  "complete": true
}
```

The repository passes the checks of a clone first (section 2). `branches` begins with the default branch, then by name; each
can be the `base` of a workspace. `branch_prefix` is what every session's own branch begins with here. A repository that does
not exist, one that the app or the linked account cannot reach, and one that cannot be read for the moment have one answer
(422): only a host that does not even say whether the app is there gives 503.

- **Tokens.** The list of an installation is asked for with a token that reads the metadata of its repositories and nothing
  else, which is the only token that is not narrowed to one repository; branches with one that is, and that reads its contents.
  Each is minted for the request and revoked before the answer, also when the request fails; one that is wider than asked is
  revoked unused (INV-COD-23). Where there is no installation to mint one from, the organisations are asked for without one:
  everybody may read them. GitHub takes 60 of such requests in an hour from one address, so each process keeps its answer
  for an account for ten minutes. A GitHub Enterprise Server that answers nobody without a sign-in names none, and the list
  says that it is not whole.
- **Bounds.** 300 repositories of one installation (6 pages of 50), the linked account's access to the 100 that were pushed to
  last of another account's, 500 branches (5 pages of 100), and 20 seconds after which a list ends with what it has. Every
  request is one to the operator's one app, so an owner may ask for 30 lists in a minute (429); one that cannot be counted is not
  made (503).
- **The host's hour.** The host counts the app's own requests, and those with the tokens of one installation, by the hour, and
  the clones, pushes and pull requests of its account count there too (research E135). Lists use one half of it. Each process
  reads in the host's answers to these two what is left, and not in those to the token of somebody who links an account or of
  a session, which have an hour of their own or one that it does not know. Once half of one of the two is gone, a list that
  has begun ends with what it has, and no other begins until the host counts anew: the linked account's own gets 503, any
  other the answer for nothing to show. One owner who asks again and again can bring that about for an account with the app;
  its clones, pushes and pull requests go on, and repositories and branches can still be typed. An answer that refuses
  because too much was asked, which the host also gives as 403, is read as a host that does not answer, here and at a clone,
  a push and a session's check, and never as one about a right.
- **Record.** Nothing of a list is stored, and no repository, branch or account of it is logged. No connection of the database
  is held while the host answers.

The refusals are those of section 8: 403 where git is off for the owner, 409 without a link, 422 for a name that is not valid and
for a repository that is not available, 429, and 503 where the host does not answer. Where one of several organisations does
not, the list comes without it and says that it is not whole.
