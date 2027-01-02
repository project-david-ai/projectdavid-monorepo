# Contract: workspaces and sessions (phase 2)

Built for phase 2a on 2026-12-19 (tasks T017 to T029), and what is marked phase 2b in phase 2b
on the same day (tasks T031 to T038). A workspace holds a thread's coding files; a session is the
gVisor sandbox with a persistent shell that works on them for one attempt of one Run. Rules:
INV-COD-02 to INV-COD-05 and PI-16 ([proposed-invariants.md](proposed-invariants.md)). The tools that
run in a session: [coding-tools.md](coding-tools.md). The aggregates: [data-model.md](../data-model.md).
A session's network (phase 2b): [egress-and-abuse.md](egress-and-abuse.md). A workspace created from
a repository and a session's git socket (phase 2c, built on 2026-12-19):
[git-push.md](git-push.md). The SDK's methods for the workspace routes:
[clients-and-self-hosting.md](clients-and-self-hosting.md), section 2.

## 1. Where things run

| Step | Runs in | Never runs in |
|---|---|---|
| archive extraction (import) | a one-off sandbox execution: archive read-only, tree and baseline writable | the host |
| clone of a repository (phase 2c) | a one-off sandbox execution whose only way out is a git socket that Core opened for it: tree and baseline writable | the host |
| `terminal`, `file_editor`, search | the session sandbox: environment root read-only, tree writable (build) or read-only (plan), private `/tmp` | the host |
| the look at the changes before a coding Run ends (tasks T118, T233) | a program of the service's own in the session sandbox, which reads the workspace and the starting state and writes only to a folder of its own under `/tmp` | the host |
| diff or archive (export) | a one-off sandbox execution: tree and baseline read-only, output writable | the host |
| undo history, metadata, retention, deletion | the sandbox service on the host, on paths it made itself | the guest |
| network requests (phase 2b, network on) | the egress proxy container, reached only through the session's own socket | the guest's own network, the sandbox service, the host's network |
| git fetches and pushes of the workspace's repository (phase 2c, git on) | the git proxy container, reached only through the session's own git socket; the credential is added there | the guest, the sandbox service, the host's network, the egress proxy |

The host never opens, lists or follows a path inside the tree (INV-COD-03): the bytes it stores for
undo come back from the guest helper as data, and the files it deletes are whole directories that
it created.

**Storage (as built).** The workspaces live under `CODING_WORKSPACE_ROOT` (`/app/coding_workspaces`),
which every compose file that the platform ships, and the generated one, keeps on the named volume
`coding_workspaces` of the sandbox service and of no other service (research D42, INV-COD-04). A
recreated sandbox container, as every upgrade makes, finds them again, and they end only in the ways
of section 7. The image makes that directory, owned by the service user with mode 0700, and a new
volume takes that owner and mode; without the directory a new volume is root's and the service
cannot write to it (measured on Docker Engine 29.9.3). A deployment with a compose file of its own
mounts a volume there in the same way; one that moves `CODING_WORKSPACE_ROOT` mounts it at the new
path and gives that directory to the service user.

**The record.** `meta.json` holds the workspace's times, sizes and source and the index of its undo
history, which is bounded over all files (coding-tools.md, section 4), so the service can always
read back what it wrote (it reads up to 1 MiB; tasks T098). A record that is there and cannot be
read is a fault, never an absent workspace: a coding call is refused with `The coding session is
not available.`, nothing is made in its place, and the workspace is kept until its retention has
passed since its directory last changed. Its owner may delete it or import over it.

Beside it `run.json` holds in which state each Run that can change the workspace found it (tasks T118):
for each file that differed from the starting state a digest of its path and one of what it held, so that
the look at the changes knows what that Run changed itself, and what the Runs before it left without having
completed ([work-check.md](work-check.md)). A Run's entry is written before its first call runs, and stays
when the Run opens another session. The first Run of a workspace finds the starting state, and its entry is
empty of digests. When the file would grow past 1 MiB, the entries of the oldest Runs go; a state that is not
known counts as the starting state, so that more is to be proved and never less.

What those files held stands beside it, in one `held-<digest of the Run>.json` for each of the eight newest Runs:
for a path the file's type and rights, and its bytes or where the link points, in base64. The guest reads the
files, small ones first and up to 2 MiB, and gets them back for the look of a later Run of the same thread. The
service opens no path of the tree for it (INV-COD-03), bounds what the guest says (3 MiB with the paths) and
shows it to nobody. A file that was not kept makes a comparison less exact and never leaves one out. Both records
go with the workspace.

## 2. Workspace routes (Core API, owner-scoped)

Every route answers a thread that is not the caller's like a missing one (404, `Thread not
found`), and refuses import, export and delete with 409 (`The workspace is in use.`) while a session
is live or is being opened on the workspace, or while another of them works on it. As built (`routers/workspaces_router.py`, `services/coding_workspaces.py`): a workspace
that does not exist is 404 `Workspace not found`, a workspace or an archive over the limit is 413
`The workspace would be larger than this deployment allows.`, and a sandbox that cannot be reached
is 503 `Coding workspaces are not available.` An owner who has `CODING_WORKSPACES_PER_OWNER` (10)
workspaces already is refused a workspace for another thread, by an empty workspace, an import or a
clone, with 429 `You have the most coding workspaces that this deployment allows.`: the sandbox
answers 429 and Core gives its own words on every route (tasks T087, INV-COD-33).

| Route | Body | Answer |
|---|---|---|
| `PUT /v1/threads/{thread_id}/workspace` | `{"source_file_id": "<id>"}` to import an archive, `{}` for an empty workspace, or (phase 2c) `{"repository": "github.com/<owner>/<name>", "branch": "<name>", "base": "<branch>"}` to clone a repository (git-push.md, section 2) | the status below; replaces an existing workspace |
| `GET /v1/threads/{thread_id}/workspace` | none | the status below, or 404 when there is none |
| `POST /v1/threads/{thread_id}/workspace/export` | `{"format": "diff"}` or `{"format": "archive"}` | 201 `{"file_id": "<id>"}`: a file of the owner in the Files service |
| `DELETE /v1/threads/{thread_id}/workspace` | none | 204 |

Status: `{"thread_id", "state", "bytes", "files", "created_at", "last_used_at", "expires_at",
"session_live", "source_sha256"}`, and in phase 2c `"repository"`, `"branch"` and `"base_commit"`
(`null` unless the workspace was cloned from a repository). No path or content.

Import rules: the source must be a file of the caller (checked by the Files service), a `.tar`,
`.tar.gz`, `.tgz` or `.zip` of at most `CODING_WORKSPACE_BYTES` unpacked; an archive with an
absolute member, a member that climbs out with `..`, a device or a link that leads outside the tree
is refused as a whole with 422 and a fixed text (`The file is not a tar or zip archive.`,
`The archive has a member that lies outside the workspace.`,
`The archive has a device or another special file.` or
`The archive has a link that leads outside the workspace.`). An archive that cannot be unpacked for
another reason (a member that would be written under a file that an earlier member made, a name or
a mode that the system refuses) is refused the same way, as `not_an_archive`, and an archive that
the tree has no room for (the system answers that the disk, the quota or the file size limit is
reached) as `too_large` (413); the guest never ends with an error of its own, which the service
would have to take for a fault of the sandbox (INV-COD-03). The baseline is a copy of the imported
tree made in the same execution. Core answers an import of any file but the owner's own live one
like a missing file (404 `File not found`) and checks the archive's recorded size against the
limit before it reads anything; it then reads the archive, from the storage that the file's own
record names, into a temporary file on its own disk, checks its size again and streams the file to
the sandbox, so it never holds the archive in memory (research E43 and D75, tasks T056 and T113).

An import, a clone and an export are held to the memory of a session (section 6), which the service looks at every
half second. One that needs more is ended and refused as `too_large` (413); nothing of it is left, and the workspace
is as it was (INV-SBX-06, INV-COD-03; tasks T162, research D129).

Export rules: a diff is `git diff --no-index --binary` between the baseline and the tree, with
paths relative to the workspace root and every `.git` directory left out. A new file that the tree's
`.gitignore` files leave out of a repository is no part of it; a file that the workspace began with
is always compared, and a `.gitignore` in a folder that it began with is always shown (tasks T167,
research D135). An archive is a `.tar.gz` of the whole tree. Both are stored through the Files service as files of the owner, by Core, which
receives the bytes from the export execution, as `workspace-<thread id>.diff.txt` (the Files
service knows no `.diff`, research E40) and `workspace-<thread id>.tar.gz`; an export larger than
the Files service accepts is refused with 413. For a workspace cloned from a repository (phase 2c)
the baseline is the checkout without `.git`, so the diff holds every change since the clone,
committed or not; the archive holds the tree with its `.git`, which carries no credential.

## 3. Sessions

### Opening

A session is opened by the first coding call of an attempt, after that call is admitted (section 4):

- if a live session of the workspace belongs to an older attempt of the same Run, it is closed first
  (`attempt_superseded`);
- if a live session of the workspace belongs to another Run, the call is refused with
  `The workspace is in use by another run.`;
- if the owner already has `CODING_SESSIONS_PER_OWNER` (2) Runs that hold a session (a Run's
  explorers count under it, and a session that is being opened counts as a live one, so that no
  number of calls at once passes the limit), or the Run already has its eight explorers (counted the
  same way), the call is refused with `Too many coding sessions are open for this account.`
  (INV-COD-05);
- if the service already holds `CODING_SESSIONS_TOTAL` (8) sessions, those that are being opened
  counted too and explorers' included, the call is refused with
  `The coding sandbox has no room for another session now.` and opens nothing (INV-COD-33);
- if the call is for a thread that has no workspace yet and the owner already has
  `CODING_WORKSPACES_PER_OWNER` (10) workspaces, the call is refused with
  `This account has the most coding workspaces that this deployment allows.` and makes nothing
  (INV-COD-33);
- if the sandbox cannot start under gVisor, the call is refused with
  `The coding session is not available.` and no other runtime is tried (INV-COD-02);
- with network on (phase 2b), Core opens the attempt's socket on the egress proxy's control socket
  for Core after the admission's transaction has ended, for the hosts of the session's
  EgressPolicy, and gives the sandbox service the socket's name in the admission answer (tasks
  T059); the sandbox service mounts that socket's directory alone at `/run/egress` (read-only) and
  starts the session with gVisor's `--host-uds=open`; it asks the proxy, on its own control socket,
  to close the socket when the session closes, which ends its tunnels at once, and can never ask it
  to open one. When the Run names hosts for the owner's credentials (tasks T047), Core's open
  request also carries the owner's credentials for those that are still on the list, which only the
  proxy receives; the admission's answer names no credential and no host that has one
  (network-credentials.md, section 4). If the deployment has no proxy, Core cannot reach its control socket, the
  environment has no `/run/egress`, or the named socket is gone, the session opens without
  network, and the fact line of each `terminal` result says `[network: not available]`; nothing is
  sent another way. The session's opening event says which (`network`: `none`, `allowlist` or
  `unavailable`).
- with git (phase 2c), Core opens the session's git socket on the git proxy's control socket after
  the admission's transaction has ended, with the session's grant and token, and gives the sandbox
  service the socket's name in the admission answer; the sandbox service mounts that session's git
  directory alone at `/run/git` (read-only) and starts the session with `--host-uds=open`. If the
  workspace has no repository, the owner no link, the access check fails, a token cannot be minted
  or the deployment has no git proxy, the session opens without git and the fact line of each
  `terminal` result says `[git: not available]`. The opening event says which (`git`: `none`,
  `fetch`, `push` or `unavailable`);
- before the session's first call (and not in an explorer's session) the guest's helper reads the
  repository's `AGENTS.md`, else its `CLAUDE.md`, at most 64 KiB of it, and the service returns it with
  that call (tasks T128; coding-tools.md, section 12). A tree without one, or one that cannot be read,
  opens as before;
- when the thread has worked before, the first answer says that this is a new session, whose `/tmp` is
  empty and in which nothing of the last one runs (tasks T126; coding-tools.md, section 3).

### Living

The session keeps one bash process for the terminal and, since T126, one more for each command that runs
in the background, at most four (section 3 of coding-tools.md), and nothing
else of its own. All of
them share the session's memory, processes, CPU time and `/tmp`, and a command that runs on keeps no
session open: idle time counts from the last call. A session that can change the tree also sees the state
that the thread began with (the baseline), read-only, in an empty folder of its environment (`/mnt`; section
5): the look at the changes compares with it (tasks T118, [work-check.md](work-check.md)). The session
lives through a hand-over of the Run to its client, because the attempt stays open then (spec 014:
a released attempt is continued, not ended), subject to the idle limit.

### Closing

The session closes, and every process in it is killed, at the first of:

| Reason code | When |
|---|---|
| `run_ended` | the Run reaches a terminal status |
| `attempt_superseded` | a newer attempt takes over the Run (its first call, or the takeover itself) |
| `cancelled` | the Run is cancelled, from any process |
| `erasure` | an admission check finds the owner under erasure |
| `idle` | no call for `CODING_SESSION_IDLE_SECONDS` (600); a call that waits for its owner's yes is none yet (coding-tools.md, section 7) |
| `lifetime` | open for `CODING_SESSION_LIFETIME_SECONDS` (14,400) |
| `limit` | memory, processes, disk or CPU time over the session's limits |
| `network_changed` | (phase 2b) the EgressPolicy of a call's admission differs from the one the session opened with (a switch, a permission or a list changed); it closes before the call runs, and the call opens a new session with the new policy (research D48) |
| `git_changed` | (phase 2c) the GitPolicy of a call's admission differs from the one the session opened with (a switch, a permission, the link or the workspace's repository changed); as for `network_changed` (research D59) |
| `sandbox_error` | the sandbox failed |

Core asks the sandbox service to close a session when the attempt ends, once the ending has
committed (as built, the Run's status change asks after its commit, and the engine asks for the
older attempt's session once a takeover has committed);
that request is best effort, so the sandbox service also refuses and closes on the next admission
that fails, and sweeps idle and over-age sessions on its own. The erasure drain closes the owner's
sessions first (`erasure`, research D41). The Code Interpreter's sweeps of its own run workspaces
run beside live sessions, whose sandboxes mount only coding workspaces, and still wait for any
other process (research D73, tasks T053). In phase 2c Core also closes a session's git socket, which
revokes its token, when the attempt ends and when the sandbox service reports the session's closing,
whatever its reason; the token's hour bounds a socket whose closing was never reported. Where the
owner's access itself ends (the link replaced or deleted, the erasure), the closing is on record until
the git proxy confirms it (INV-COD-59; [git-push.md](git-push.md), section 6).

## 4. Admission of every call

Core mints a short-lived token for each coding call (as it does for the Code Interpreter today, at
most 60 seconds) naming the Run, its attempt, the Action and the scope `coding`. Calls of one reply that
run at the same time (tasks T122; [coding-tools.md](coding-tools.md), section 11) come in one request of two
to eight calls with one token that names the Action of each (`action_ids`): rules 3 and 5 hold for every
one of them, each is a view or a command, and the admission takes all of them or none (INV-COD-44). The
sandbox service presents the token to Core's admission endpoint, which answers yes only if, under the Run's
row lock:

1. the Run is `in_progress` and its owner is not under erasure (the fence of principle II); a
   worker ends a turn with tool calls by leaving the Run `action_required`, so the attempt puts its
   Run back in progress before each call, through the status writer that refuses a superseded
   attempt and a cancelled Run, before the call has its Action (GAP-56, research D84);
2. the attempt named is the Run's newest attempt and its lease is held (INV-HRN-08);
3. the Action named belongs to the Run and is open;
4. the Run's snapshot declares the coding tool, and the Run's owner owns the thread;
5. in approve mode (task T045), the call is a view or its Action says that its owner approved it
   (coding-tools.md, section 7; INV-COD-27). While a call waits, the Run is `action_required`, so
   rule 1 refuses it too; after a decline or an expiry the Run is back in progress, and this rule
   refuses the call until its Action ends, then rule 3. The rule does not rest on the engine: a
   call is admitted only with the decision that Core holds. The platform's look at what was changed
   (tasks T119, T233) reads files only, as a view does, and needs no yes.

The answer carries the owner, the workspace, the mode and the environment taken from the Run's
snapshot (for an approve-mode Run the mode is `build`: the sandbox knows plan and build only),
and, in phase 2b, the session's EgressPolicy: `{"network": "none"}`, or `allowlist` with the
session's hosts (the operator's default list less the deny list, plus the owner's
additions less the deny list) and the name of the socket that Core opened for them, or
`{"network": "unavailable"}` when Core could not open one, after the operator's switch and owner
gates as they are at that admission (egress-and-abuse.md, sections 2 and 4), and, in phase 2c, the
session's GitPolicy:
`{"git": "none"}`, or `fetch` or `push` with the repository's full name, the session's branch and
the git socket's name, never the token. Core mints, checks and hands the token to the git proxy
after the admission's transaction has ended, never under the Run's row lock (git-push.md, section
6). None of it comes from the token or the request. A refused admission executes nothing, and closes the session
of that attempt if one is live (INV-COD-05, PI-16).

## 5. Environments

An environment is a prepared, read-only root filesystem that the operator lists in
`CODING_ENVIRONMENTS`, with the guest path where the workspace is mounted:

```json
{"standard": {"root": "<prepared root directory>", "workspace_path": "/workspace"}}
```

- `standard` is the coding toolset built into the sandbox image: bash, core utilities, `grep`,
  `find`, `ripgrep` (added: the image has none today, research E16), `git`, `diff`, `patch`, Python
  3.11, build tools, and since tasks T120 Node.js 24 with npm, and pytest, so that the tests of a Python
  or a JavaScript project can run without a download. It leaves out the network utilities that the image installs for other uses.
  As built, a stage of the sandbox image makes it from the Python base image and copies it, owned
  by root, to `/opt/coding-environments/standard`; the build fails when a tool is missing or the
  root holds a socket file, and the doctor reports whether sessions can start in each environment.
- An operator may list more roots (for phase 4, the SWE-bench instance images exported to roots, with
  `workspace_path` `/testbed`). Nothing is pulled when a session starts; a root that is missing or
  writable by the service is refused when the service starts.
- A session makes nothing in its root, which may itself be mounted read-only: all that it mounts goes to
  a folder that the root has. So a root without `/proc`, `/dev`, `/tmp` or the workspace's path is refused
  when the service starts, and since T118 also one in which none of `/mnt`, `/srv` and `/media` is an empty
  folder. The first that is takes the state that the thread began with.
- A session has no resolver, so only `/etc/hosts` can give `localhost` an address, and without one no program
  can serve or ask its own machine by that name (T151, research E100). `standard` holds a file that names
  127.0.0.1 `localhost` and `sandbox`, the session's own name. Where another root's file names no `localhost`,
  as in a root that was exported from an image, a session mounts the same file over that one, alone and
  read-only; a file that does name it is left as it is. A root without the file has no place for the mount:
  its sessions open as before, and the service's log names it when the service starts.
- An empty object (`{}`) names none and keeps the coding tool off: Core refuses every declaration
  (coding-tools.md, section 1), and the sandbox every session, import, clone and export. What is kept
  from before is still deleted in each of the ways of section 7. Unset, the tool is offered to every
  owner of a deployment whose sandbox runs gVisor, within the limits of section 6.
- An environment adds no network (a session's network is its declaration's, phase 2b), no
  credential and no host path. The guest sees its root read-only, the workspace, a private `/tmp`
  (which holds `HOME`), its own `/proc`, with network on, its egress socket and the CA
  certificate at `/run/egress`, and, with git (phase 2c), its git socket at `/run/git`. A root that
  holds a socket file is refused when the service starts, so the only host sockets a session can
  reach are its own.

## 6. Limits (the defaults as built; measured in phase 2a, research section 10)

| Limit | Default | Setting |
|---|---|---|
| idle time | 600 s | `CODING_SESSION_IDLE_SECONDS` |
| lifetime (and never beyond the attempt) | 14,400 s | `CODING_SESSION_LIFETIME_SECONDS` |
| memory, of a session and of each import, clone and export, looked at every half second (tasks T162) | 2 GiB | `CODING_SESSION_MEMORY_BYTES` |
| CPU | 2 CPUs, where the deployment runs gVisor with cgroups | `CODING_SESSION_CPUS` |
| CPU time, measured on the host (research E24) | 7,200 s | `CODING_SESSION_CPU_SECONDS` |
| processes | 256 | `CODING_SESSION_PROCESSES` |
| open files | 1,024 | from the hardened limits |
| private `/tmp` | 512 MiB | `CODING_SESSION_TMP_BYTES` |
| the kept long outputs (tasks T125) | an eighth of `/tmp` in all (64 MiB), and one of them an eighth of that (8 MiB) | fixed shares of `/tmp` |
| commands in the background (tasks T126) | 4 | fixed |
| the repository's file for agents, as the guest reads it (tasks T128) | 64 KiB | fixed; how much of it the model is given is `CODING_GUIDE_CHARS` |
| workspace, measured every five seconds while a session is open | 1 GiB | `CODING_WORKSPACE_BYTES` |
| live sessions per owner | 2 | `CODING_SESSIONS_PER_OWNER` |
| live sessions in all (the sessions being opened, and explorers', included) | 8 | `CODING_SESSIONS_TOTAL` |
| workspaces per owner (one for each thread; a workspace that its thread replaces is not another) | 10 | `CODING_WORKSPACES_PER_OWNER` |
| call timeout | 120 s default, 600 s at most | `CODING_CALL_TIMEOUT_SECONDS` |
| the look at the changes before a coding Run ends (tasks T233) | 120 s | fixed |
| retention after the last session closes | 72 hours | `CODING_WORKSPACE_RETENTION_SECONDS` |

Every limit starts from a bounded default, as the hardened limits of spec 013 do; `0` does not mean
unlimited here, and a value that is not a positive integer is a configuration error. The bounds of a
session's network (phase 2b) are in [egress-and-abuse.md](egress-and-abuse.md), section 4.

## 7. Deletion and erasure

A workspace is deleted when it expires (never while a session is live or is being opened on it, or
while an import, a clone or an export works on it), when its owner deletes it, when its thread is deleted (at
once if the sandbox service is reachable, otherwise when it expires; one that was still being
made then is deleted as soon as it is made, and its request is answered like a missing thread's)
and by the erasure of its
owner: the sandbox's account drain (`services/account_drain.py`), which removes an account's
sandbox directories from fixed roots and refuses while the sandbox is busy, gains the coding
workspace root, so the deletion stays a later, retryable step as principle II requires. From the
erasure's quarantine on, no session is admitted. A session's network ends with it (phase 2b):
closing a session closes its socket of the egress proxy and its tunnels at once, so no request of
the proxy outlives the erasure's wait. In phase 2c a workspace's repository binding is deleted with
the workspace, in each of these ways; the owner's erasure also deletes the owner's link, and closing
a session closes its git socket and revokes its token, so no request of the git proxy outlives the
erasure's wait either (a push cut in the middle may or may not have reached the host, whose branch
tells which). The erasure deletes nothing before both proxies have confirmed that they dropped the
owner's credentials and closed the owner's git sockets (INV-COD-59).

Each of these holds while the coding tool is switched off (section 5), and while the list of
environments or the run directory of a proxy is not valid. A limit that is not valid (section 6)
stops more: the service then does not know how long to keep a workspace, so it removes none for its
age and answers an owner's deletion with a 503, until the operator corrects it. The erasure finds the
workspaces even then, because their directory is read apart from the limits; if the directory itself
is not valid, the drain answers that it is pending. An account is never reported as drained while a
workspace of it may be left (tasks T105).

## 8. Record

Every call is an Action of the Run, recorded by the harness; the coding events of the data model
(`coding_session_opened`, `coding_session_closed`, `coding_call_finished`) add the session's facts,
its CPU seconds included. No event or log line holds a command, a path, file content, output or an
error text (INV-COD-10). With network on, the proxy logs one line per request and the closing event
holds the session's totals (egress-and-abuse.md, section 4). With git (phase 2c), the git proxy logs
one line per request, Core records each push as a `coding_push_finished` event of the call's
attempt, and the closing event holds the session's git totals (git-push.md, section 6).

## 9. What is asked of the service (T260, INV-COD-62)

`GET /v1/internal/capacity` of the sandbox answers the API alone, which presents the sandbox's own key; anybody else gets a
403 and nothing of it. Core's `GET /v1/admin/capacity` passes the answer on to an administrator, beside the machine
(001 FR-038).

| Field | Meaning |
|---|---|
| `executions`, `shells` | the runs of the Code Interpreter and the computer shells that are at work now |
| `coding.state` | `ready`, or `unavailable` where no session can start; `coding` is null where the coding tool is not installed |
| `coding.started_at` | when the counts began; another value than before means that they began again |
| `coding.limits` | the limits of section 6 that hold now; null where a setting is not valid |
| `coding.sessions.live` | the sessions that are open or being opened |
| `coding.sessions.seconds_at` | for each number of sessions, for how many seconds there were that many |
| `coding.sessions.opened`, `closed` | how many became ready, and how many ended, by the reason of section 3 |
| `coding.sessions.start_seconds` | the last 200 start-up times, the oldest first |
| `coding.refused` | Runs that were refused, by what refused them: `owner` and `total` (sessions), `workspaces`, `failed` (it could not be started) |
| `coding.workspaces` | `count`, `owners`, `most_per_owner`, `bytes` of what is kept, and `removed` since the start |

Counts only grow while the service runs, so several readers never disturb each other. No value names an account, a thread, a
Run or a path.
