# Applying Platform Updates

The Project David platform has two independently versioned components.
Understanding which has changed determines what action is required.

---

## Component 1 — Docker Images

**Owned by:** `entities_api` repository
**Published to:** Docker Hub (`thanosprime/entities-api-api`, `thanosprime/entities-api-sandbox`)
**Updated when:** Bug fixes, new features, or model changes are shipped in the API source code.

**Action required from architect:**

```bash
pdavid --mode up --force-recreate
```

No pip upgrade needed. Docker pulls the latest images and restarts the
affected containers. Volumes and data are untouched.

---

## Component 2 — Platform Orchestrator

**Owned by:** `platform-docker` repository
**Published to:** PyPI (`projectdavid-platform`)
**Updated when:** The compose configuration changes — new services, new environment
variables, port mapping changes, CLI improvements, or security fixes in secret generation.

**Action required from architect:**

```bash
pip install --upgrade projectdavid-platform
pdavid --mode up --force-recreate
```

The pip upgrade delivers updated compose files and orchestration logic.
The `--force-recreate` applies them to the running stack.

---

## Which update do I need?

| What changed | Pip upgrade needed? | Force recreate needed? |
|---|---|---|
| API bug fix or new feature | No | Yes |
| New service added to stack | Yes | Yes |
| New environment variable required | Yes | Yes |
| New `pdavid` CLI command | Yes | Yes |
| Port or network configuration changed | Yes | Yes |

When in doubt, check the release notes for both repositories before updating.

---

## Important

Always upgrade the pip package **before** running `--force-recreate` when a
platform orchestrator release has been issued. Running new images against an
outdated compose configuration may cause containers to crash if new required
environment variables are missing.

A `pdavid --check-update` command is on the roadmap to detect and warn about
this mismatch automatically before any action is taken.

---

## Upgrading to this release

Read these before `pdavid --mode up --force-recreate`.

**Ports.** MySQL (3307, 3308), Redis (6379), Ray Serve (8002), the Ray dashboard (8265), the Ray
client port (10001) and Ollama (11434) are published on 127.0.0.1 only, and the shipped proxy no
longer serves Ray or Jaeger. From another machine, use an SSH tunnel
(`ssh -L 8265:127.0.0.1:8265 <host>`). Before a GPU node joins the Ray cluster, set
`RAY_BIND_ADDRESS` in `.env` to the head's private address. Redis now asks for a password and
Qdrant for a key; `pdavid` writes both into `.env`.

**Limits.** These are new. Set the variable in `.env` to change one.

| Limit | Variable | Default | Beyond it |
|---|---|---|---|
| One upload | `FILE_MAX_UPLOAD_BYTES` | 500 MiB | 413 |
| Files of one user | `FILE_MAX_COUNT_PER_OWNER` | 10,000 | 409 |
| Bytes of one user's files | `FILE_MAX_BYTES_PER_OWNER` | 10 GiB | 409 |
| A file sent as base64 | `FILE_BASE64_MAX_BYTES` | 100 MiB | 413: use a download link |
| Vector stores of one user | `VECTOR_STORE_MAX_PER_OWNER` | 100 | 409 |
| Stores one file search names | `FILE_SEARCH_MAX_STORES` | 10 | 422; an existing Assistant with more gets no file search |
| Messages in one page | (fixed) | 1,000 | 422 |
| A training dataset file | `TRAINING_MAX_DATASET_BYTES`, `TRAINING_MAX_DATASET_RECORDS` | 100 MiB, 500,000 records | refused |
| One user's unfinished training jobs, preparations | `TRAINING_MAX_UNFINISHED_JOBS`, `TRAINING_MAX_PREPARATIONS` | 10, 2 | 429 |

A user who is already over the file limits can upload nothing until they are under them. A deleted
file counts until it is destroyed, 48 hours later by default (`SOFT_DELETE_GRACE_HOURS`).

**Requests a minute.** The proxy now counts the 300 requests a minute, 50 at once, for each API key.
Before, it counted them for each address, so everybody behind one proxy or one application shared them.
One key that several machines use has the 300 for all of them together. Requests without a key are
counted for each visitor, and a visitor gets no further than 3,000 a minute with all its keys. Ten more
than the 50 wait for their turn, two seconds at most, so that a program that asks for one thing after
the other is slowed down and never refused. Beyond that the answer is 429 with `Retry-After`, where it
was 503. To change a number, edit `nginx.conf`.

- A proxy of yours in front, for example one that ends TLS, has to add the visitor's address to
  `X-Forwarded-For`, as most do by themselves. The shipped file believes callers from private networks
  only. Where visitors reach nginx from a private network without a proxy, take that network out of the
  `geo` block, or they choose their own address.
- `pdavid` brings this to an installation whose `nginx.conf` is still one that a release shipped. One
  that you changed stays as it is and keeps counting by address: take the lines from the new file.

**Runs.**
- A Run's `temperature`, `top_p`, `max_completion_tokens` and vector stores are now applied. A
  `tool_choice`, `response_format`, `truncation_strategy` or `max_prompt_tokens` that Core cannot
  apply is refused with 422. What older SDKs send by themselves (`temperature` 1.0, `top_p` 1.0,
  `tool_choice` `none`, `max_completion_tokens` 1000, `max_prompt_tokens` 500) is read as not set.
- A Run takes at most 200 turns over all the requests that continue it.
- Deep research fails with a message on vLLM, NVIDIA and ServiceNow models.

**Accounts and data.**
- Provisioning an administrator's account (`POST /v1/admin/users/provision`) is refused with 409.
- A thread or Assistant from before owners were recorded gets one only where it has a single user
  and no account was ever erased. The others can be managed by nobody until you assign an owner,
  after checking who it belongs to:

  ```sql
  SELECT id FROM threads WHERE owner_id IS NULL;
  SELECT id FROM assistants WHERE owner_id IS NULL;
  UPDATE threads SET owner_id = '<user id>' WHERE id = '<thread id>';
  ```
- An account erasure now removes every version of the account's files on a versioned S3 bucket.
  The storage role needs `s3:ListBucketVersions` and `s3:DeleteObjectVersion` for that, or the
  erasure answers 503 (the storage guide's policy has both). To keep versions, set
  `STORAGE_S3_HARD_DELETE_VERSIONS=false`.

**Sandbox.** The `sandbox` service has caps for all its runs together: 8,192 processes (a run uses
about 50, so about 160 runs at once), memory and CPUs. `pdavid` works the last two out at each start,
half of this machine's memory and three quarters of its CPUs, and prints them; `docker stats
sandbox_api` shows what your runs use. The service also has half the CPU weight of the others and is
first in line when the host runs out of memory. At its memory cap the kernel ends runs, those first
that hold the most of their own limit, and the service goes on. An existing install gets all of this
at the next `pdavid --mode up`. To change it, set `SANDBOX_SERVICE_MEMORY_LIMIT`,
`SANDBOX_SERVICE_CPUS` (no more than the machine has) or `SANDBOX_SERVICE_PIDS_LIMIT` in `.env`, `0`
for no memory or CPU cap; values of your own for `cpu_shares` and `oom_score_adj` in your
`docker-compose.yml` are kept. A stack that you start with `docker compose` alone has the numbers of
that file: 8 GB and 2 CPUs, or no cap in one that version 1.63 of the platform package wrote.

An install from before 18 December 2026 gave the sandbox's container `SYS_ADMIN` and `/dev/fuse`, for a
tool that is gone. Where your `docker-compose.yml` still says it as it was shipped, `pdavid` replaces it
with the four capabilities that the container needs, and drops all others. Since 27 December an upgrade
had only dropped them, and the sandbox did not start. Where you changed `cap_add`, `devices` or
`security_opt`, or Docker Compose is older than 2.24.4, the service keeps what it has and `pdavid` says
so: take the three keys and `cap_drop` from the release's file.

**Logs and memory of the containers.** Docker kept the log of a container for good. Each service now keeps
three files of 50 MB (`CONTAINER_LOG_MAX_SIZE`, `CONTAINER_LOG_MAX_FILES`), and the collector of traces no
longer writes every trace into its log. Each service whose need doesn't follow your data or your models has
a limit of memory: 4 GB for the API, 8 GB for the ingestion worker, 3 GB for the browser, less for the
others. At its limit the kernel ends a service, and Docker starts it again, where before one service could
take the memory of all. Look at `docker stats` first if your API or your worker needs more. To change a
limit, set `<SERVICE>_MEMORY_LIMIT` in `.env`, such as `API_MEMORY_LIMIT` or `QDRANT_MEMORY_LIMIT`; `0` is
none, as for the databases. `logging` and limits of your own in your `docker-compose.yml` are kept. The next
`pdavid --mode up` recreates every container once for this, the databases too: their data stays, and the
platform is away for about a minute.

**HTTPS only.** A browser that reaches Core over HTTPS is now told to use HTTPS alone for that host
for the next five minutes (HSTS). Over plain HTTP browsers ignore this, so a stack without HTTPS works
as before. Where the same host name also serves something else over plain HTTP, set `HSTS_MAX_AGE=`,
with no value, in `.env`; where everything uses HTTPS, raise it in stages (see `.env.example`).

**AWS accounts.** Users who register AWS's MCP server can open their own AWS account to it, to read, with a role
that they make there. This is off until you name the AWS role or user that the API runs with in
`MCP_AWS_PRINCIPAL_ARN` (see `.env.example`, and section 30 of Core's `MCP.md` for what a user does).

**Signing in to MCP servers.** Users can sign in, in their browser, to MCP servers that act for a person. Nothing is
needed for services that register a client by themselves. Google's servers for Gmail, Drive and Calendar need a client
that you make at Google: name its file in `MCP_SIGN_IN_CLIENTS_FILE` (see `.env.example`, and Core's
`docs/mcp-sign-in-clients.md`, which also says what Google asks of you before everybody can use it). Looking up the
tools of a server that wants a sign-in now answers 409 with a code, where it answered 502.

**Log.** Every line of the API's log now has its time, its level and the name of the part that wrote
it. `LOG_LEVEL` in `.env` takes `INFO`, `WARNING`, `ERROR` or `CRITICAL`; it changed nothing before. A
lower level counts as `INFO`, since below it libraries write the requests and answers that they carry.

**What goes by itself.** Core now deletes the records of what agents did (the execution ledger, audit
records and the Runs of deleted conversations) 365 days after they were made. Nothing did before, so the first
pass after the update deletes all that is older. To see it first, set `DRY_RUN=true` in `.env` for the update: every
purge then only says in the API's log what it would delete (`docker logs fastapi_cosmic_catalyst | grep DRY_RUN`).
Keep a Run that you need for longer with a hold ("What goes after a year" in Core's
`docs/execution-ledger-anchors.md`), then take the line out and start the stack again. If you anchored the whole
ledger before (`anchor_execution_ledger.py --once --all`), do it once more before you take the line out, or the
command that checks the ledger reports as missing what went by itself. What proves that nobody
changed these records is kept in a volume of its own, `ledger_anchors`, which an existing install gets at the next
`pdavid --mode up`; an API image of an earlier release that you pin leaves it empty and writes these lines to its
log. Jaeger forgets a trace after three days.

**Deleted conversations.** Deleting a thread now also empties its Runs of what was said: instructions, metadata, tool
definitions, and what each tool was asked and answered. The Runs stay, with their times and counts. Those of threads
that were deleted before are emptied within the first hour, and a write to such a Run answers 409.

**Restoring a backup.** Each deletion is noted beside the files, and one command repeats them after you restore a
backup of the database. Read Core's `docs/restoring-a-backup.md` before you need it.

**GPU nodes.** Inference images before 1.93 let one fixed key log in as root over SSH; later ones run
no SSH server. Upgrade every node: on the head as above, and on each other node with the new package
and `pdavid worker --join` again. Where others could reach port 22 of such a container (another
container of the stack, your tailnet or a port that you published), change what it held: the database
password, `HF_TOKEN` and the Tailscale keys.

**Training.** Let running jobs and dataset preparations finish first. The new release marks a job
failed when its worker reports nothing for five minutes, and an earlier worker reports nothing.

---

## Data Safety

Neither update path touches your data volumes. The only action that affects
data is `pdavid --nuke`, which requires explicit interactive confirmation,
removes this stack's containers, volumes and images and nothing else on the
host, and should never be part of a routine update.

Uploads that an earlier release stored on the shared path (`STORAGE_BACKEND=local`) are readable
by the API alone, so their indexing fails. Make them readable by the API's group once, then add
the files to their vector stores again:

```bash
sudo chmod -R g+rX <runtime directory>/shared_data
```
