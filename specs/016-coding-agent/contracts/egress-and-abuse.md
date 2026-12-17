# Contract: network for coding sessions, and how abuse is prevented (phase 2b)

Proposed; nothing here exists yet. Decided on 2026-12-17 in the review of this design (research D17,
M4): a coding session has no network unless its Run's snapshot turns on an allow-list, and then it
reaches allow-listed host names over HTTPS, read-only, through the platform's egress proxy and
nothing else. The model is Claude Code's cloud environments (research O13), made narrower where a
service that any owner with credit can use needs it. Rules: INV-COD-14 to INV-COD-17
([proposed-invariants.md](proposed-invariants.md)). Sessions: [workspace-session.md](workspace-session.md).
Tools: [coding-tools.md](coding-tools.md).

## 1. Levels and the declaration

| Level | What a session can reach | When it applies |
|---|---|---|
| `none` (default) | nothing | the declaration asks for nothing, the operator's switch is off, or the owner is not permitted |
| `allowlist` | HTTPS downloads from the operator's default list and the owner's additions, through the proxy | the declaration asks for it, the operator's switch is on and the owner is permitted (section 4) |

There is no level with unrestricted network. Claude Code offers one (Full) for an organisation's own
environments; on a shared service it is what mining pools, scans and floods need (research D17).

```json
{"type": "coding", "mode": "build", "network": "allowlist"}
{"type": "coding", "mode": "build", "network": "allowlist", "allowed_hosts": ["pkgs.example.org"]}
```

| Field | Rule |
|---|---|
| `network` | optional: `none` (default) or `allowlist` |
| `allowed_hosts` | only with `allowlist`; at most `CODING_EGRESS_MAX_OWNER_HOSTS` (20) exact host names: lower case, at least one dot, no wildcard, no IP literal, no port, no user information, none on the operator's deny list |

Refused with 422 and a fixed text when the Assistant is created or updated (coding-tools.md,
section 1). A Run snapshots the declaration with its tools (research E10). Nothing during a Run
changes it: not the model, a tool call, a file in the workspace or a request.

## 2. The only path out (INV-COD-14)

```text
gVisor guest (--network=none: loopback only, no resolver)
  pip, git, npm, curl ──HTTPS_PROXY=127.0.0.1:3128──> relay of the guest helper
     ──the session's own socket, mounted alone at /run/egress (runsc --host-uds=open)──┐
                                                                                       ▼
egress proxy (a container of its own: outbound internet only, no route to the platform's networks)
  list check ──> resolve ──> principle VI on every address ──> pin ──> verified TLS to the host
```

- The guest keeps gVisor's `--network=none` (research E11): no network interface but loopback, so
  no raw socket, no UDP, no ICMP and no DNS of its own. The only way out is one host socket that the
  sandbox service makes for that session and mounts, alone, at a fixed guest path; gVisor lets a
  guest connect to a mounted host socket only when it is started with `--host-uds=open` (research
  O14), which only sessions with network get. A connection on that socket is that session's,
  whatever the guest sends: the proxy never trusts a session name from the guest.
- The guest helper runs a relay on the guest's loopback and sets `HTTPS_PROXY`, `HTTP_PROXY` and
  their lower-case forms, and points `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `PIP_CERT`,
  `NODE_EXTRA_CA_CERTS`, `GIT_SSL_CAINFO` and `CARGO_HTTP_CAINFO` at the deployment's egress CA
  certificate (section 3). A tool that ignores these variables gets no connection at all, never a
  direct one. Killing the relay only loses the network; `reset` starts it again.
- A session without network has no socket, no `--host-uds` and none of these variables, and its
  instruction block says that there is no network.
- The proxy is built from Core's code and reuses Core's outbound policy module
  (`services/outbound_network_policy.py`: `origin`, `public_address`, `resolve_public_destination`)
  and the per-origin address pinning of the web reader's egress (`services/web_egress.py`, PI-06),
  research E22. It runs in a container of its own because the sandbox image holds only the
  sandbox's code (research E23), and so that a fault in it still reaches nothing of the platform:
  its network reaches the internet and no database, cache, Core API or sandbox API, and the host
  refuses private, link-local and metadata ranges for it as a second wall. It holds no credential of
  the platform except its CA key.
- The proxy listens only on the sessions' sockets: nothing outside the platform can use it as a
  proxy. A socket exists while its session lives. When the proxy stops, every session's network
  stops with it; nothing is ever sent directly.

## 3. What the proxy forwards (INV-COD-15, INV-COD-16)

Each request is checked in this order; the first failure refuses it with a fixed text (section 7),
and nothing after that step is done.

1. **The host.** The tunnel's target is `<host>:443`, where `<host>` is a name, not an IP literal,
   on the session's list: the operator's default list less the operator's deny list, plus the
   owner's additions from the Run's snapshot. Entries are exact names; only the operator may write a
   `*.` entry. The list is checked before the name is resolved, so a name off the list costs no DNS
   query and cannot carry data out through DNS. Plain HTTP is refused.
2. **TLS from the guest.** The proxy ends the guest's TLS with a certificate for that name, signed by
   the deployment's egress CA (`CODING_EGRESS_CA_CERT_FILE`, `CODING_EGRESS_CA_KEY_FILE`; only the
   certificate reaches a guest, and nothing else trusts it). The request's `Host` must be the
   tunnel's name (no domain fronting), and a request that asks for a protocol upgrade (WebSocket or
   a tunnel inside the tunnel) is refused.
3. **Downloads only.** `GET` and `HEAD`; `POST` only for a git fetch negotiation (a path that ends in
   `/git-upload-pack`, at most 1 MiB of body). Every other method, git's push service
   (`/git-receive-pack`) and every other request body are refused. Git over SSH is not offered.
4. **No credential.** A request that carries `Authorization` or `Proxy-Authorization` is refused; a
   `Cookie` header is removed, and so is `Set-Cookie` from responses. The proxy adds no credential,
   and the guest holds none, so a token pasted into a prompt or planted in a file cannot authorise
   an upload or a push.
5. **The address.** The proxy resolves the name itself; every answer must pass principle VI's policy
   (`resolve_public_destination`): public only, never loopback, private, link-local (cloud metadata
   included), shared or reserved, and one bad answer refuses the name. The checked address is pinned
   for the session, so DNS rebinding cannot move a later request. A private address is reached only
   for an origin that the operator lists with its networks, as principle VI already allows for MCP
   servers; an owner can never add one.
6. **Upstream.** The proxy verifies the host's certificate against public roots for the allowed name.
   It hands redirects to the client, whose next request is checked from step 1, so a redirect to a
   host off the list is refused.
7. **Bounds.** The bounds of section 4 are checked before and during each request.

## 4. Bounds, record and switches (INV-COD-17)

| Bound (per session) | Default | Setting | When it is passed |
|---|---|---|---|
| requests per minute | 600 | `CODING_EGRESS_REQUESTS_PER_MINUTE` | 429 with a fixed text; the client may retry later |
| connections open at once | 16 | `CODING_EGRESS_MAX_CONNECTIONS` | the new connection is refused |
| bytes received | 2 GiB | `CODING_EGRESS_BYTES_IN` | every later request is refused |
| bytes sent | 64 MiB | `CODING_EGRESS_BYTES_OUT` | every later request is refused |
| time per request | 300 s | `CODING_EGRESS_REQUEST_SECONDS` | the connection is closed |
| CPU (every session, network or not) | 2 CPUs | `CODING_SESSION_CPUS` | the session is throttled where the deployment runs gVisor with cgroups |
| CPU time (every session) | 7,200 s | `CODING_SESSION_CPU_SECONDS` | the session closes with `limit` |

The other bounds of a session (idle time, lifetime, memory, processes, disk, sessions per owner) are
those of [workspace-session.md](workspace-session.md), section 6. CPU time is measured on the
sandbox's processes on the host, so it holds with or without cgroups (research E24); a session gets
no GPU. As everywhere in this design, `0` does not mean unlimited.

**Record.** Each proxied request is one log line: the session, the owner as the SHA-256 of the
owner's id, the host, the method, the status, the outcome (forwarded, or the refusal's code), the
bytes each way and the duration; never a path, a query, a header value or a body. The session's
`coding_session_closed` event gains `network`, `egress_requests`, `egress_refused`,
`egress_bytes_in`, `egress_bytes_out` and `cpu_seconds` (data-model.md). A session whose CPU time is
high while its Run makes few calls is visible there.

**Switches.**

| Setting | Default | Effect |
|---|---|---|
| `CODING_EGRESS_ENABLED` | `false` | off: no session gets a socket, and a declaration that asks for network is refused; stopping the proxy cuts every live session's network at once and changes nothing else |
| `CODING_EGRESS_OWNERS` | empty (nobody) | the owners who may turn network on; `*` means every owner. Rollout (accepted, M4): listed owners first, then every owner |
| `CODING_EGRESS_DENIED_OWNERS` | empty | owners refused even when listed; applies to sessions that start after the change |
| `CODING_EGRESS_DEFAULT_HOSTS`, `CODING_EGRESS_DENIED_HOSTS` | section 5, empty | the operator's lists |
| `CODING_EGRESS_MAX_OWNER_HOSTS` | 20 | the owner's additions per declaration |

An owner's permission is checked when the session opens, from the admission answer
(workspace-session.md, section 4); a single-owner setting of this kind already exists in Core
(research E25).

## 5. The default list (accepted on 2026-12-17, M4; the operator owns it)

Exact names, no wildcard:

| Purpose | Hosts |
|---|---|
| Python | `pypi.org`, `files.pythonhosted.org` |
| JavaScript | `registry.npmjs.org`, `registry.yarnpkg.com` |
| Rust | `crates.io`, `index.crates.io`, `static.crates.io` |
| Go | `proxy.golang.org`, `sum.golang.org` |
| Java | `repo.maven.apache.org`, `repo1.maven.org` |
| Ruby | `rubygems.org`, `index.rubygems.org` |
| Git hosts | `github.com`, `codeload.github.com`, `raw.githubusercontent.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `gitlab.com`, `bitbucket.org` |

Left out on purpose: hosts and wildcards on which anyone can create a site or a bucket and read its
access logs (cloud storage such as `*.amazonaws.com` and `*.googleapis.com`, which Claude Code's
default list has, research O13; site-hosting platforms), because there a download's URL becomes a
channel out (research R8); container registries, because a session runs no containers; and API
hosts that are only useful with a credential. An operator who adds a `*.` entry sends DNS queries
for any name under it, so only domains the operator trusts belong there.

## 6. Threats and what stops them

| Threat | What stops it | What remains |
|---|---|---|
| **Crypto mining** | Pools are out of reach: no raw TCP or UDP, port 443 to listed names only, no protocol upgrade, downloads only, each request cut at 300 s. Compute is bounded for every session, network or not: 2 CPUs, 7,200 CPU seconds, 4 hours of life, 10 minutes idle, 2 sessions per owner, no GPU. A session exists only inside an Agent Mode Run whose every model call is admitted through Core (and billed, for a managed model). CPU seconds are recorded per session (and billable, M14). | An owner can spend a session's CPU budget on anything, with or without network, and could hand results to a host they added through download requests. The budgets bound it; charging for compute (M14) makes it a loss. |
| **Attacks on other hosts** (floods, scans, brute force, spam, exploits) | No raw sockets, UDP or ICMP (no floods or amplification), no port but 443 (no mail, no SSH), names from the list only (no scanning of address ranges), downloads only (no form posts, so no credential stuffing), 600 requests a minute and 16 connections per session, 2 sessions per owner, byte and time bounds. Every request is logged with its owner, so an abuse report can be traced, and the operator can deny the owner or stop the proxy. | An owner who adds a host can send it download requests within those bounds; they are attributable to that owner. |
| **Reaching the platform** (metadata service, databases, Core, other sessions) | The guest has no interface; the proxy applies principle VI to every address, refuses IP literals and pins what it checked; the proxy's own network has no route to the platform's services; a session's socket is its own, and its mounts hold no other socket. | A sandbox escape, which spec 013 already names; network adds no path to it. |
| **Theft of the platform's or another tenant's data** | No credential of the platform in the guest; only the owner's workspace is mounted; nothing internal is reachable (row above). | Nothing of the platform's is reachable to take. |
| **Exfiltration of the owner's own code** by injected instructions (a README, a package, a page) | Network is off by default; the list comes from the Run's snapshot, so the model cannot add a host; names off the list are refused before any DNS query; downloads only, with no request body but a git fetch negotiation; credentials refused, so an attacker's token cannot authorise an upload; git push refused; `Host` must be the tunnel's name; the default list leaves out hosts whose access logs anyone can read; request and byte bounds. | Data placed in a download's URL to a listed host whose request records an attacker can read (research R8): low bandwidth, and only through hosts that the operator or the owner chose to list. |
| **Malicious downloads** (typosquatted or compromised packages) | They run inside gVisor with no credential, beside the owner's workspace only; changes reach the owner as a diff to review; nothing is pushed. | The owner's review of the diff (research R5). |
| **Cost** (bandwidth and compute paid by the operator) | Byte bounds, the CPU budget, sessions per owner, the record, and billing (M14). | Until compute is billed, the budgets are the bound (M14). |
| **The proxy as a target** | Its own container and network, the CA key only there, per-session sockets, no content logged or stored, fail closed (research R9). | A compromise of the CA key lets an attacker impersonate hosts to the platform's own guests only; the key is rotated. |

## 7. Fixed texts

What the guest receives from the proxy (as the body of the answer to the tunnel or to the request;
the model sees what its tool prints):

| Case | Status | Text |
|---|---|---|
| host not on the list, an IP literal or plain HTTP | 403 | `This host is not on the coding session's allow-list.` |
| an address that principle VI refuses | 403 | `This destination is not permitted.` |
| a method, a push or a body that is not a download | 403 | `Only downloads are allowed from a coding session.` |
| a credential header | 403 | `Credentials cannot be sent from a coding session.` |
| a `Host` that differs from the tunnel's name, or an upgrade | 403 | `This request is not allowed from a coding session.` |
| too many requests or connections | 429 | `Too many requests from this coding session; wait and retry.` |
| bytes or time spent | 403 | `The coding session's network budget is spent.` |

The sandbox service adds a fact line to a `terminal` result when the proxy refused requests during
the call (coding-tools.md, section 3), so the model does not retry blindly. Refusals of the
declaration are listed in coding-tools.md, section 1.

## 8. What phase 2b proves (planned)

- Offline: the proxy's decision for a table of requests, one row for every check of section 3 and
  every fixed text of section 7, with a scripted resolver (public, private, mixed and changing
  answers) and a counting resolver that shows that a name off the list is never looked up.
- In a real session with network on (the real-runtime suite, CI job `image`): `pip install` from
  PyPI and `git clone` of a public repository succeed; a raw socket, a UDP datagram, a DNS query, a
  connection to an IP literal, to the metadata address and to an internal service name, a host off
  the list, a `POST`, a push, a credential header and a mismatched `Host` all fail; a session
  without network has no socket.
- Bounds: a burst over the request bound gets 429, the byte bound stops later requests, and the CPU
  budget closes the session with `limit`; the log lines hold no path, query or body (a canary test).
- Measured: installs of common Python and JavaScript projects and clones of large repositories
  against the bounds, to confirm or change the defaults (M4, M6).
