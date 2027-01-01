# Contract: network for coding sessions, and how abuse is prevented (phase 2b)

Built in phase 2b on 2026-12-19 (tasks T031 to T038). Decided on 2026-12-17 in the review of this
design (research D17, M4): a coding session has no network unless its Run's snapshot turns on an
allow-list, and then it reaches allow-listed host names over HTTPS, read-only, through the
platform's egress proxy and nothing else. The model is Claude Code's cloud environments (research
O13), made narrower where a service that any owner with credit can use needs it. Where the build
differs from the design, this text says what was built and research D44 to D48 say why. Rules:
INV-COD-14 to INV-COD-17, catalogued in the context `coding` ([invariants.md](invariants.md)).
Sessions: [workspace-session.md](workspace-session.md). Tools: [coding-tools.md](coding-tools.md).
Pushes do not pass this proxy, in phase 2c either (built on 2026-12-19): a session
pushes only its own branch of its workspace's repository, through a separate git proxy that holds
the credential ([git-push.md](git-push.md)), and this proxy still refuses every push and every
credential of the guest's; since task T047 it also adds the owner's own credential to a download
from the exact host that the owner stored it for, and to nothing else
([network-credentials.md](network-credentials.md)), and, where the operator sets a size, it keeps
the anonymous downloads of an owner's sessions in memory for that owner's later sessions (section 9).

## 1. Levels and the declaration

| Level | What a session can reach | When it applies |
|---|---|---|
| `none` (default) | nothing | the declaration asks for nothing, the operator's switch is off, or the owner is not permitted |
| `allowlist` | HTTPS downloads from the operator's default list and the owner's additions, through the proxy | the declaration asks for it, the operator's switch is on and the owner is permitted (section 4) |

The levels are the session's. The platform's web tools and the tools of MCP servers, where an owner gave
them to the Assistant, work outside the session at every level, `none` too: they pass Core's own outbound
policy and not this proxy, and what stands before and behind them is in
[coding-tools.md](coding-tools.md), section 13 (tasks T141).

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
egress proxy (Core's code in a container of its own, on a network that reaches the internet only)
  list check ──> TLS ended, request checked ──> principle VI on every address ──> pin ──> verified TLS
```

- The guest keeps gVisor's `--network=none` (research E11): no network interface but loopback, so
  no raw socket, no UDP, no ICMP and no DNS of its own. The only way out is one host socket that the
  sandbox service makes for that session and mounts, alone, at a fixed guest path; gVisor lets a
  guest connect to a mounted host socket only when it is started with `--host-uds=open` (research
  O14), which only sessions with network get. A connection on that socket is that session's,
  whatever the guest sends: the proxy never trusts a session name from the guest.
- The guest helper runs a relay on the guest's loopback (port 3128) that passes each connection to
  the session's socket and decides nothing. The session's environment sets `HTTPS_PROXY`,
  `HTTP_PROXY` and their lower-case forms to it, `NO_PROXY` to the loopback names, and points
  `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `PIP_CERT`, `NODE_EXTRA_CA_CERTS`, `GIT_SSL_CAINFO`,
  `CARGO_HTTP_CAINFO` and `CURL_CA_BUNDLE` at the deployment's egress CA certificate
  (`/run/egress/ca.pem`, section 3). A tool that ignores these variables gets no connection at
  all, never a direct one. Killing the relay only loses the network until the next call, which
  starts it again, as `reset` does.
- A session without network has no socket, no `--host-uds` and none of these variables, and its
  instruction block says that there is no network.
- In phase 2c a session may hold one more socket, its git socket at `/run/git`, which reaches only
  its workspace's repository through the git proxy (git-push.md, section 4). It is independent of
  this one: a session can have git without network, and this proxy neither sees nor changes it.
- The proxy is Core's code (`src/api/entities_api/egress`), started from Core's API image as
  `python -m src.api.entities_api.egress` (research D44), and reuses Core's outbound policy
  (`services/outbound_network_policy.py`: `resolve_public_destination`, research E22); it pins the
  address it checked for each name, per session, as the web reader's egress does per origin
  (PI-06). It runs in a container of its own (`coding-egress`) because the sandbox image holds
  only the sandbox's code (research E23), and so that a fault in it still reaches nothing of the
  platform: its network (`coding_egress_network`) is joined by no other service and reaches the
  internet and no database, cache, Core API or sandbox API. It resolves names through public
  resolvers (1.1.1.1 and 8.8.8.8), because a resolver inside a private network may answer a public
  name with an internal address. As a second wall that does not depend on its own checks, it puts
  routing rules in its own network namespace before it serves anything, which refuse private,
  shared, link-local (the cloud's metadata service included), multicast and reserved destinations,
  except exactly the networks of the operator's private origins (section 3, step 5), checks that
  they refuse, and then gives up root (research D46): it starts as root with only
  `NET_ADMIN`, `CHOWN`, `SETUID` and `SETGID`, and serves as an unprivileged user with no
  capability and no way back (`no-new-privileges`), on a read-only root file system. It gets only
  its own settings, never the deployment's configuration file, and holds no credential of the
  platform except its CA key.
- The proxy listens only on Unix sockets, in two volumes. In `coding_egress`, which only it and the
  sandbox service mount, the sandbox read-only: one socket per session, and a control socket on
  which the sandbox service reads the refusals of each call and closes a session's socket when the
  session closes. In `coding_egress_control`, which only it and Core's API mount: Core's control
  socket, the only place where a session's socket is opened (tasks T059, research D76). Core asks
  for it after the admission's transaction, never under the Run's row lock, for exactly the host
  list of the admission's EgressPolicy, with the hosts on it that are the operator's private
  origins marked (tasks T058), and keyed by the attempt: the proxy keeps the attempt's socket while
  the list and its marks are the same and replaces it when either changes, and Core closes it when
  the policy becomes none and when the attempt or the Run ends. The admission's answer names the
  socket, and the sandbox service mounts that socket's directory alone into the session, by its
  name and never by a path. It never opens a socket, so a process that escaped into its container
  cannot choose the hosts. Nothing outside the platform can use the proxy as a proxy. A socket
  exists while its session lives; closing it ends its tunnels at once. When the proxy stops, every
  session's network stops with it; nothing is ever sent directly.
- With network off (`CODING_EGRESS_ENABLED=false`, the default) the proxy serves nothing and waits.
  A setting, the CA or a rule that is not right stops it with a fixed message, and then no session
  has network (it fails closed).

## 3. What the proxy forwards (INV-COD-15, INV-COD-16, INV-COD-60)

Each request is checked in this order; the first failure refuses it with a fixed text (section 7),
and nothing after that step is done. Before each answer the request bound of section 4 is counted
and checked: the tunnel's `CONNECT` and every request in it count, refused ones too, so a guest
that repeats a refused request slows itself down (research D47).

1. **The host.** The tunnel's target is `<host>:443`, where `<host>` is a name, not an IP literal,
   on the session's list: the operator's default list less the operator's deny list, plus the
   owner's additions from the Run's snapshot. Entries are exact names; only the operator may write a
   `*.` entry. The list is checked before the name is resolved, so a name off the list costs no DNS
   query and cannot carry data out through DNS. Plain HTTP is refused. Then the session's connection
   bound and its byte budget (section 4).
2. **TLS from the guest.** The proxy ends the guest's TLS with a certificate for that name, signed by
   the deployment's egress CA: the proxy creates the CA in its own volume (`coding_egress_ca`) on
   its first start with network on and never replaces it (research D45); an operator may give its
   own instead (`CODING_EGRESS_CA_CERT_FILE` and `CODING_EGRESS_CA_KEY_FILE`, both or neither).
   Only the certificate reaches a guest, beside the session's socket, and nothing else trusts it;
   the key stays in the proxy. The request's `Host` must be the tunnel's name (no domain fronting),
   and a request that asks for a protocol upgrade (WebSocket or a tunnel inside the tunnel) is
   refused. A request that HTTP/1.1 cannot read (two `Host` headers, a bad header line) is refused
   as not allowed. A client may write the whole address where the path stands (RFC 9112, section 3.2.2);
   it must be the tunnel's, with `https` and its port or none. The path and the query are read out of
   it once: steps 3 to 4b and the cache read them in the form in which the host is sent them, and in no
   other (tasks T160).
3. **Downloads only.** `GET` and `HEAD` without a body, and git's fetch, the one request that sends
   something. A git client first asks what a repository has
   (`GET <repository>/info/refs?service=git-upload-pack`) and then says what it wants and what it
   has already (`POST <repository>/git-upload-pack`, the *negotiation*). That `POST` passes only when
   all of this holds (tasks T131, research D117):
   - *The host offered the repository to this session.* It answered git's question, asked in this
     session for this host and path, with 200 and `application/x-git-upload-pack-advertisement`. The
     proxy remembers this for the 256 repositories that the session asked about last; a git client
     asks again at the start of every fetch.
   - *The path is one that every host reads alike*: no query, not even an empty one, no parameter or
     fragment, no empty, `.` or `..` segment, nothing percent-encoded but a space and bytes outside
     ASCII, and at most 1,024 characters for the repository.
   - *The request says that it is one*: one `Content-Type`, which is
     `application/x-git-upload-pack-request`, and no `Content-Encoding` but `gzip`, which git uses
     for what is longer than a kilobyte.
   - *The body is one*: at most 1 MiB as it is sent, read whole before anything leaves, and made of
     whole lines of git's framing, the first of which begins with `want ` (protocol versions 0 and 1)
     or `command=` (version 2), or `0000` alone, git's own question whether it may send a long one. A
     compressed body is read unpacked, up to 4 MiB, and goes on as it came. A body has at most
     65,536 lines.

   Every other method, git's push service (`git-receive-pack`, in the path or in the query, however
   it is encoded) and every other request body are refused. Git over SSH is not offered. A push
   leaves a session only through the git proxy of phase 2c, to the session's own branch
   (git-push.md).
4. **No credential from the guest, and no header that a download does not use.** A request that
   carries a credential is refused: `Authorization`, `Proxy-Authorization`, `Private-Token`,
   `Job-Token`, `Deploy-Token`, `X-Api-Key`, `X-Auth-Token` or `X-Access-Token`, or a query field
   `private_token`, `access_token` or `job_token`, however it is encoded. Of its other headers only
   these go on: `Accept`, `Accept-Encoding`, `Accept-Language`, `Cache-Control`, `Pragma`, `Range`,
   `If-Range`, `If-Match`, `If-None-Match`, `If-Modified-Since`, `If-Unmodified-Since`,
   `Git-Protocol`, `Cargo-Protocol` and `User-Agent`, and for a git fetch the two that describe its
   body. Any other one, `Cookie` among them, is left out without a word, so that a client's own
   header costs no download. `User-Agent` and `Range` go on as step 4b says. The fields of an address
   that a host signed for a download (`X-Amz-Signature`, `sig`, `jwt`, `token`) are the host's own
   and pass. `Set-Cookie` is removed from responses, and so is every
   hop-by-hop header (what `Connection` names is read once, so that a request of thousands of
   headers holds up no other session; tasks T099, GAP-68). The guest holds no credential, so a token pasted into a prompt or planted in
   a file cannot authorise an upload or a push, and the proxy adds none of its own. Since task T047
   it adds one thing, only after every check of this section has passed and only for the host of the
   tunnel that the request arrived in: the owner's stored credential for that exact host, as one
   header, when the Run's snapshot names the host (network-credentials.md, section 5). The log
   line says that a request carried one, never what it was.

   4b. **Which download, and nothing beside it** (tasks T255, research D154, INV-COD-60). Some hosts
   hand on what they are asked: they publish records of their downloads, or they ask other hosts for
   whoever asks them. What a session tells such a host is which download it wants, in words that the
   proxy writes.
   - *The client.* Every host is told the client once, by a name of the proxy's own list (`pip`, `npm`,
     `cargo`; `rules.py::CLIENTS`) in the client's own spelling and without a version. git is `git/2`,
     because git hosts tell git by it, and a client that is not on the list is `coding-session`. A
     request that names no client goes on without one.
   - *A range.* One range of bytes goes on in one spelling (`bytes=0-1023`). A range that says anything
     else is left out, and a host that is asked without one answers with the whole file (RFC 9110,
     section 14.2).
   - *Hosts that publish records of their downloads*, of the default list `pypi.org` and
     `files.pythonhosted.org`: they are sent no range, no query, which none of their files needs, and the
     address in its normal spelling (RFC 3986, section 6.2.2: no plain character written as its number,
     and the numbers in capitals). The steps above read the query before it goes, so a credential in one
     is refused here too. Their answers come without `Accept-Ranges`, so that a client takes whole files.
     A download from them that was cut off begins again, without an option to go on such as curl's `-C`.
   - *Go's module mirror*, `proxy.golang.org`, is asked for what it holds, at its own address for that
     (`/cached-only`), whatever address the guest's `go` asked, and only in the form of the module proxy
     protocol: a module's versions, its newest one, and the `info`, `mod` and `zip` of one version. A
     module that it does not hold gets the mirror's 404, after which `go` asks the module's own host, if
     that host is on the list and `GOPROXY` says so. The mirror also passes the checksum database on
     (`/sumdb/…`), and `go` asks for that first. The proxy answers it as the protocol does where there is
     none, with 404, and `go` asks the database itself: a session that works with Go has both hosts on
     its list, or says `GONOSUMDB` of the modules that it takes without their sums.
   - *Go's checksum database*, `sum.golang.org`, is asked for its tree, for the sums of a module that the
     mirror gave to this session in that version (200, or a hit of the cache), and for the sums of a
     module whose own host is on the session's list. The proxy remembers the 1,024 modules that a session
     was given last. Every other request to the two is refused with a text of its own (section 7).
5. **The address.** The proxy resolves the name itself; every answer must pass principle VI's policy
   (`resolve_public_destination`): public only, never loopback, private, link-local (cloud metadata
   included), shared or reserved, and one bad answer refuses the name. The checked address is pinned
   for the session, so DNS rebinding cannot move a later request. An owner can never add a private
   address. Principle VI also lets an operator list private origins with their networks, as it does
   for MCP servers, and the proxy offers it (tasks T058, research D79): `CODING_EGRESS_PRIVATE_ORIGINS`
   maps exact HTTPS origins (`https://<exact host name>`, port 443, no path) to networks that lie
   inside the private and shared ranges (10.0.0.0/8, 100.64.0.0/10, 172.16.0.0/12, 192.168.0.0/16
   and fc00::/7), at most 64 origins and 64 networks in all, 16 for one origin. Core's API and the
   proxy both read it. Core puts each origin's host on every list with network as an entry of the
   operator's, less the deny list, and marks it in its open request; a name is marked only because
   the operator lists it, never because an owner declared it. The proxy resolves a host that Core
   marked and that its own
   setting lists with principle VI's policy for an operator's origin
   (`resolve_operator_destination`): every answer must lie inside that origin's networks and be
   none of link-local, the wire server, multicast, unspecified, scoped or an IPv4 address in an
   IPv6 form, so one answer elsewhere, private or public, refuses the name. Every other host gets
   the public check, so a host that one side alone names is refused if it resolves privately. A
   name that only an internal resolver knows reaches the proxy through the operator's own compose
   override (`extra_hosts`), since the proxy resolves with public resolvers (section 2). A name that
   does not resolve, or not within 10 seconds, refuses nothing, since no
   address was found: the guest gets the 502 of step 6, which clients such as pip retry, nothing
   is pinned, and the next request resolves the name again (research E47).
6. **Upstream.** The proxy verifies the host's certificate against public roots (`certifi`) for the
   allowed name, with TLS 1.2 or later; a host that cannot be reached, or whose certificate fails,
   gets 502. For the operator's private origins, and for them only, it also trusts the operator's
   own CA certificates (`CODING_EGRESS_PRIVATE_CA_FILE`, a PEM file mounted into the proxy's
   container and read once while it is still root), so that CA vouches for no other host. It hands
   redirects to the client, whose next request is checked from step 1, so a redirect to a host off
   the list is refused; a redirect carries no credential, and the next request gets the credential
   of the host that it names, if the session has one (T047).
7. **Bounds.** The bytes sent are checked before a request is forwarded, the bytes received are
   counted while a response streams and cut when the budget is spent, and each request has its time
   (section 4).

**The cache (T083).** Where the operator turned it on, a request that passed steps 1 to 4b and the
request bound and byte budget of step 7 and may be answered from the cache (section 9) is answered
at that point, instead of steps 5 and 6: no name is resolved and no host is asked. Every refusal
above comes first, so the cache never answers what the proxy would have refused.

## 4. Bounds, record and switches (INV-COD-17)

| Bound (per session) | Default | Setting | When it is passed |
|---|---|---|---|
| requests per minute | 600 | `CODING_EGRESS_REQUESTS_PER_MINUTE` | 429 with a fixed text; the client may retry later |
| connections open at once | 16 | `CODING_EGRESS_MAX_CONNECTIONS` | the new connection is refused with the same 429 |
| bytes received | 2 GiB | `CODING_EGRESS_BYTES_IN` | the download that passes it is cut, and every later request is refused |
| bytes sent | 64 MiB | `CODING_EGRESS_BYTES_OUT` | every later request is refused |
| time per request | 300 s | `CODING_EGRESS_REQUEST_SECONDS` | the connection is closed |
| CPU (every session, network or not) | 2 CPUs | `CODING_SESSION_CPUS` | the session is throttled where the deployment runs gVisor with cgroups |
| CPU time (every session) | 7,200 s | `CODING_SESSION_CPU_SECONDS` | the session closes with `limit` |

The other bounds of a session (idle time, lifetime, memory, processes, disk, sessions per owner) are
those of [workspace-session.md](workspace-session.md), section 6. CPU time is measured on the
sandbox's processes on the host, so it holds with or without cgroups (research E24); a session gets
no GPU. As everywhere in this design, `0` does not mean unlimited: a bound that is not a positive
integer stops the proxy with a message that names the setting, so no session ever gets a network
without its bounds.

**Record.** Each request that the proxy decides is one log line (`coding_egress_request`, JSON):
the session, the owner as the SHA-256 of the owner's id, the host, the method, the status, the
outcome (`forwarded`, `cached` for an answer from the cache (T083), or the refusal's code), the bytes each way and the duration; never a path, a
query, a header value or a body, and a host that is not a host name is shown as `(not a host
name)`. A request that was written to its host with the owner's credential (T047) has
`"credential": true` too, never the credential's value, header or kind. Over the request bound the log keeps one line a second, with the count of the requests it
stands for. The session's opening and closing are lines too, the closing one with its totals. The
session's `coding_session_opened` event gains `network` (`none`, `allowlist` or `unavailable`) and
its `coding_session_closed` event gains `network`, `egress_requests`, `egress_refused`,
`egress_bytes_in` and `egress_bytes_out` beside phase 2a's `cpu_seconds` (data-model.md). A session
whose CPU time is high while its Run makes few calls is visible there.

**Switches.**

| Setting | Default | Effect |
|---|---|---|
| `CODING_EGRESS_ENABLED` | `false` | off: no session gets a socket, a declaration that asks for network is refused, and the proxy serves nothing; stopping the proxy cuts every live session's network at once and changes nothing else |
| `CODING_EGRESS_OWNERS` | empty (nobody) | the owners who may turn network on; `*` means every owner. Rollout (accepted, M4): listed owners first, then every owner |
| `CODING_EGRESS_DENIED_OWNERS` | empty | owners refused even when listed; applies to sessions that start after the change |
| `CODING_EGRESS_DEFAULT_HOSTS`, `CODING_EGRESS_DENIED_HOSTS` | section 5, empty | the operator's lists |
| `CODING_EGRESS_MAX_OWNER_HOSTS` | 20 | the owner's additions per declaration (0 to 1,000; 0 lets owners add none) |
| `CODING_EGRESS_RUN_DIR` | `/run/coding-egress` | where the proxy's sockets are, as the proxy and the sandbox service mount it |
| `CODING_EGRESS_CONTROL_DIR` | `/run/coding-egress-control` | where Core's control socket is, as the proxy and Core's API mount it; never in or under the run directory (the proxy refuses to start) |
| `CODING_EGRESS_CA_CERT_FILE`, `CODING_EGRESS_CA_KEY_FILE` | the proxy's own CA, created in its volume | an operator's own CA instead; both or neither |
| `CODING_EGRESS_PRIVATE_ORIGINS` | empty (none) | the operator's private origins with their networks, as JSON (section 3, step 5); Core's API and the proxy both read it, and a value that is not valid turns network off for every session (Core) and stops the proxy |
| `CODING_EGRESS_CREDENTIALS` | 0 | (T047) the network credentials that one owner may store, 0 to 50: 0 turns them off, so that no declaration names one and the proxy is handed none; only Core's API reads it, and the proxy gets each session's credentials from Core (network-credentials.md) |
| `CODING_EGRESS_CACHE_MB` | 0 | (T083) the size of the proxy's cache of anonymous downloads in whole megabytes, 0 to 4,096: 0 keeps nothing; only the proxy reads it, and a value that is not a whole number in that range stops the proxy with a text that does not repeat it (section 9) |
| `CODING_EGRESS_PRIVATE_CA_FILE` | empty (public roots only) | the operator's own CA certificates for its private origins only, as a path inside the proxy's container; a file that is not one stops the proxy |

Core reads the switches, the lists, the private origins and the control directory (the API
service), the proxy reads the switch, its run and control directories, its CA, the private origins
with their CA and the bounds, and the sandbox service reads only the run directory. A setting
of Core that is not valid turns network off for every session and the log names the setting, never
its value. An owner's permission and the lists are read when a session opens and answered in the
admission (workspace-session.md, section 4): a permission withdrawn or a host denied later reaches
the next session, and a live session whose policy differs at its next call is closed with
`network_changed` so that the next one opens with the new policy (research D48). A single-owner
setting of this kind already exists in Core (research E25).

## 5. The default list (accepted on 2026-12-17, M4; the operator owns it)

Exact names, no wildcard:

| Purpose | Hosts |
|---|---|
| Python | `pypi.org`, `files.pythonhosted.org` |
| JavaScript | `registry.npmjs.org`, `registry.yarnpkg.com` |
| Rust | `crates.io`, `index.crates.io`, `static.crates.io` |
| Java | `repo.maven.apache.org`, `repo1.maven.org` |
| Ruby | `rubygems.org`, `index.rubygems.org` |
| Git hosts | `github.com`, `codeload.github.com`, `raw.githubusercontent.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `gitlab.com`, `bitbucket.org` |

Go's module proxy and checksum database are not on it (tasks T169, research D137), because no image of the
platform carries Go: the owner or the operator who works with Go adds `proxy.golang.org` and `sum.golang.org` by
name, and step 4b of section 3 holds for them wherever they are listed. The mirror sends a large module on to
`storage.googleapis.com`, which is not on the list and does not belong there (below); with
`GOPROXY=https://proxy.golang.org|direct` in the session `go` then fetches it from the module's own host.

Left out on purpose: hosts and wildcards on which anyone can create a site or a bucket and read its
access logs (cloud storage such as `*.amazonaws.com` and `*.googleapis.com`, which Claude Code's
default list has, research O13; site-hosting platforms), because there a download's URL becomes a
channel out (research R8); container registries, because a session runs no containers; and API
hosts that are only useful with a credential (since T047 an owner who has one adds the host and names it in `credentials`). An operator who adds a `*.` entry sends DNS queries
for any name under it, so only domains the operator trusts belong there.

## 6. Threats and what stops them

| Threat | What stops it | What remains |
|---|---|---|
| **Crypto mining** | Pools are out of reach: no raw TCP or UDP, port 443 to listed names only, no protocol upgrade, downloads only, each request cut at 300 s. Compute is bounded for every session, network or not: 2 CPUs, 7,200 CPU seconds, 4 hours of life, 10 minutes idle, 2 sessions per owner, no GPU. A session exists only inside an Agent Mode Run whose every model call is admitted through Core (and billed, for a managed model). CPU seconds are recorded per session (and billable, M14). | An owner can spend a session's CPU budget on anything, with or without network, and could hand results to a host they added through download requests. The budgets bound it; charging for compute (M14) makes it a loss. |
| **Attacks on other hosts** (floods, scans, brute force, spam, exploits) | No raw sockets, UDP or ICMP (no floods or amplification), no port but 443 (no mail, no SSH), names from the list only (no scanning of address ranges), downloads only (no form posts, so no credential stuffing), 600 requests a minute and 16 connections per session, 2 sessions per owner, byte and time bounds. Every request is logged with its owner, so an abuse report can be traced, and the operator can deny the owner or stop the proxy. | An owner who adds a host can send it download requests within those bounds; they are attributable to that owner. |
| **Reaching the platform** (metadata service, databases, Core, other sessions) | The guest has no interface; the proxy applies principle VI to every address, refuses IP literals and pins what it checked; its own namespace refuses private, link-local and metadata ranges again; the proxy's own network has no route to the platform's services; a session's socket is its own, and its mounts hold no other socket. | A sandbox escape, which spec 013 already names; network adds no path into the platform. |
| **Reaching an internal host** (an operator's private origin, T058) | Only the operator opens one, per exact HTTPS origin and per network inside the private and shared ranges; an owner's name is never resolved with those networks; every answer of the name must lie inside them; the operator's CA vouches for those hosts only; the proxy's rules let through exactly those networks and check that their neighbours still refuse. | Downloads from those hosts, as from any listed host, within the session's bounds; an operator who lists a network wider than the host's own lets the name resolve anywhere inside it. |
| **A sandbox escape into the sandbox service's container** | The container's network still reaches only the API; its one way out is the proxy's sockets, through which only HTTPS downloads from public addresses, or from the operator's private origins at their networks, pass, within each session's bounds, each logged. It cannot open a socket: only Core opens one, for the list of a Run's admission, on a control socket in a volume that the container does not mount, and the sandbox service's own control socket refuses to (T059, research D76). | The sockets of the sessions that are live in that container, with the lists that their owners and the operator chose: data placed in download URLs to those hosts (R8), within the sessions' bounds. |
| **A credential used against its owner** (T047) | Exact names only (a subdomain that anyone can create gets none); the Run names its hosts, the owner stores the secret and the operator's switch is off by default; one header on downloads only, so nothing is uploaded or pushed with it; the session cannot set `Authorization`; a redirect carries none; it exists in the proxy's memory for the session's life and in no log; a replacement or deletion reaches live sessions at once. | A host that reflects the request's headers shows the credential to the session; a `GET` that a host treats as a change acts with the owner's rights; a compromise of the proxy exposes the live sessions' credentials (research R22). |
| **A cache that gives one owner what another downloaded, or an answer that is no longer true** (T083) | The owner's hash opens every key, so no owner is given or can tell by timing what another's session downloaded; only anonymous downloads are kept (nothing for a host whose credential the session carries, nothing for a private origin, nothing for a request that asks something of a cache), and only what the host made fit to keep, for the lifetime it named and an hour at most; a hit passes every check and counts its bytes; memory alone, bounded and off by default; an erasure drops the owner's answers. | An answer can be stale for up to an hour; a host that the owner listed can put a wrong answer in the owner's own cache, which only that owner's sessions are given; the proxy's container needs memory for the size, and answers still arriving count again (research R23). |
| **Theft of the platform's or another tenant's data** | No credential of the platform in the guest; only the owner's workspace is mounted; nothing internal is reachable (row above). | Nothing of the platform's is reachable to take. |
| **Exfiltration of the owner's own code** by injected instructions (a README, a package, a page) | Network is off by default; the list comes from the Run's snapshot, so the model cannot add a host; names off the list are refused before any DNS query; downloads only, with no request body but git's fetch, to a repository that its host offered to the session, whose path, type and body are checked (section 3, T131); no header but those of a download; credentials from the guest refused, so an attacker's token cannot authorise an upload (the owner's own credential, T047, is added to downloads only); git push refused here (the git proxy of phase 2c pushes only to the session's own branch of the repository that the owner bound, git-push.md section 7); `Host` must be the tunnel's name; the default list leaves out hosts whose access logs anyone can read, and a host that hands on what it is asked learns which download it is and nothing beside it (section 3, step 4b); request and byte bounds. | Data placed in a download's URL, or in the object names of a fetch, to a listed host whose request records an attacker can read (research R8): low bandwidth, and only through hosts that the operator or the owner chose to list. Beside this proxy, the web tools and MCP servers that an owner gave the Assistant (tasks T141): the words of a search and what a call sends to a server, which wait for the owner in approve mode ([coding-tools.md](coding-tools.md), section 13). |
| **Malicious downloads** (typosquatted or compromised packages) | They run inside gVisor with no credential, beside the owner's workspace only; changes reach the owner as a diff to review, or, with git (phase 2c), as commits on the session's own branch, which the owner reviews before merging. | The owner's review of the diff or the branch (research R5). |
| **Cost** (bandwidth and compute paid by the operator) | Byte bounds, the CPU budget, sessions per owner, the record, and billing (M14). | Until compute is billed, the budgets are the bound (M14). |
| **The proxy as a target** | Its own container and network, the CA key only in its own volume, no capability and no root once it serves, rules in its own namespace, per-session sockets, no content logged or stored, fail closed (research R9). | A compromise of the CA key lets an attacker impersonate hosts to the platform's own guests only; the key is rotated by removing the `coding_egress_ca` volume (or replacing the operator's files) and restarting the proxy. |

## 7. Fixed texts

What the guest receives from the proxy (as the body of the answer to the tunnel or to the request;
the model sees what its tool prints):

| Case | Status | Text |
|---|---|---|
| host not on the list, an IP literal or plain HTTP | 403 | `This host is not on the coding session's allow-list.` |
| an address that principle VI refuses | 403 | `This destination is not permitted.` |
| a method, a push or a body that is not a download | 403 | `Only downloads are allowed from a coding session.` |
| a credential from the guest, in a header or in the query | 403 | `Credentials cannot be sent from a coding session.` |
| a `Host` that differs from the tunnel's name, or an upgrade | 403 | `This request is not allowed from a coding session.` |
| a request to Go's module mirror or checksum database that step 4b does not name | 403 | `This host is asked by a coding session only for what it holds.` |
| Go's module mirror asked for a checksum database (step 4b) | 404 | `Ask the checksum database itself, under its own name.` |
| too many requests or connections | 429 | `Too many requests from this coding session; wait and retry.` |
| bytes spent | 403 | `The coding session's network budget is spent.` |
| the name does not resolve, the host cannot be reached, or its certificate fails | 502 | `The host could not be reached from the coding session.` |

Each answer carries its status's own reason phrase (`Forbidden`, `Not Found`, `Too Many Requests`, `Bad
Gateway`), `Content-Type: text/plain` and `Connection: close`. The 404 is an answer of Go's protocol and
no refusal: no fact line counts it. A download cut by the byte budget or
by its time ends the connection; the client sees a short read.

The sandbox service adds a fact line to a `terminal` result when the proxy refused requests during
the call, such as `[network: 2 requests refused: example.org (not on the allow-list)]` (at most five
hosts, then `and others`), or `[network: not available]` when the session asked for network and
has none (coding-tools.md, section 3), so the model does not retry blindly. Refusals of the
declaration are listed in coding-tools.md, section 1.

## 8. What phase 2b proves

- Offline (`tests/invariants/test_coding_egress.py`, INV-COD-14 to 16, and the session events proof
  of `test_coding_agent.py`, INV-COD-17): the real proxy on real Unix sockets, with a test CA and a
  local upstream over TLS, decides a table of requests, one row for every check of section 3 and
  every fixed text of section 7; a request that differs from git's fetch in one thing (the offer of
  its host, its path, its query, its type, its compression, its first line, its framing or its size)
  goes nowhere, and what reaches the host of any other is the headers of step 4 and no more (T131);
  the machine's own git clones whole, shallow and in part, deepens and fetches through the proxy in
  protocol versions 0 and 2, with a compressed negotiation and with one that it sends in pieces; a
  counting resolver shows that a name off the list is never looked
  up, and a scripted one (public, private, mixed and changing answers) that principle VI refuses
  and pins; the bounds (a burst gets 429 and is logged once a second with its count, the byte
  budget cuts a download, a slow request is closed); the log lines and the fact line hold no path,
  query, header value or body (a canary test); the proxy's entry point puts its rules in place and
  gives up root before it serves, and fails closed on a bad setting, CA or rule; the rules of its
  namespace refuse every range that principle VI refuses; every compose file that starts the
  sandbox runs the proxy as above, mounts Core's control socket in the API and the proxy only, and
  no other runs it; the declaration's refusals and the session's policy from the switches; only
  Core opens a session's socket, for the list of its admission, kept or replaced per attempt and
  closed with the attempt or the Run, while the sandbox service's control socket, on the socket
  itself, opens nothing, and the sandbox service takes a socket by its name only (T059). For the
  operator's private origins (T058): the setting's table (exact HTTPS origins, networks inside the
  private and shared ranges, the bounds, texts that name the setting only); Core's marks (the
  origins' hosts less the deny list, never an owner's name) and its open request, whose marks keep
  or replace the attempt's socket; the proxy resolves with an origin's networks only a host that
  Core marked and its own setting lists, with principle VI's function over scripted answers
  (inside, outside, public, scoped, mapped, failed and slow); the operator's CA vouches for those
  hosts only; the entry point excepts exactly the origins' networks and reads the CA file as root,
  failing closed on one it cannot use; the rules' netlink messages put the exceptions ahead of the
  refusing rules, and the check after them finds an exception wider than the operator's network.
- Offline as well, for step 4b (T255, INV-COD-60; the same file): what a stand-in for a registry's record
  holds of a request is the file that was asked for, however the guest wrote the address, the range and its
  own name; a table of clients and one of ranges; stand-ins for Go's two services that note every host
  that they would have asked for a session, and note none; a Go project that gets its modules and their
  sums; and the machine's own `go`, where there is one, that downloads a module through the proxy and
  checks it.
- On a real kernel (`apps/core/tests/sandbox_isolation/test_egress_rules.py`, the probes job of
  the sandbox-isolation workflow): in a network namespace of the test's own, the rules with the
  operator's networks as exceptions let through exactly those networks, refuse their neighbours,
  the rest of the private ranges, link-local and the wire server, and without exceptions refuse
  them all (T058).
- In a real gVisor session (`apps/core/tests/sandbox_isolation/test_coding_sessions.py`, with a
  stand-in proxy): a session with network sees only its socket and the CA's certificate, read-only,
  and its tools reach the socket through the relay; it still has no interface but loopback and no
  resolver, and the proxy's control socket is out of its reach; the sandbox service never asks for
  a socket (Core opened it); a session without network has no socket and no proxy variable; a
  session whose proxy is missing has no network and says `[network: not available]`.
- On a real engine with the real internet (CI job `image`, step "Coding sessions download through
  the egress proxy, and nothing else leaves", `apps/core/tests/sandbox_isolation/coding_network.py`):
  the compose file's proxy service and a session started by the sandbox service in its own
  container; Core's code opens the sessions' sockets on Core's control socket, which the sandbox's
  container does not see, and the sandbox's own control socket refuses to open one; pip downloads a
  package from PyPI and git clones a public repository, in both of its protocol versions, and
  fetches the rest of a shallow clone's history, through the
  proxy and nothing else; the proxy refuses a host off the list, an IP literal, the metadata
  address, a name of the stack, an upload, a body that is not git's fetch, a credential in a header
  or in the query and a git push, and the `terminal` result
  names the refused hosts; the guest has no interface but loopback and no resolver, and a session
  without network has no socket and no proxy settings; the closing event carries the proxy's
  totals; the proxy runs as an unprivileged user with no capability, cannot reach private,
  link-local or metadata addresses nor resolve a name of the stack; its log lines name the host and
  never a path, a query or a header's value.
- For the owner's credentials (T047): network-credentials.md, section 9.
- For the cache of anonymous downloads (T083): section 9 below.
- Measured in the same job, not checked: a `pip download` of three common packages and a full
  `git clone`, their requests, their pace and their bytes against the default bounds (research
  P5).

## 9. The cache of anonymous downloads (task T083, INV-COD-31)

Built on 2026-12-20 (research D91, E62, O39, R23, M22). Every session leaves from the platform's
addresses, so a registry's limits for anonymous clients are shared by all sessions (research R10),
and two sessions of one owner that install the same project fetch the same files twice. With the
operator's size set, the proxy keeps what a session downloaded anonymously and its host made fit to
keep, in its own memory, and gives it to the same owner's later sessions while it is fresh. Nothing
else changes: a hit passes the same checks and counts the same bytes (INV-COD-16, INV-COD-17), and
the cache is off unless the operator sets it.

**The setting.** `CODING_EGRESS_CACHE_MB` is the size in whole megabytes, 0 to 4,096, default 0,
which keeps nothing and takes no time. Only the proxy reads it; every compose file that starts the
proxy passes the name on (the generated file, the development example, the root file and its
packaged copy), and the three env examples document it. A value that is not a whole number from 0
to 4,096 (a sign, a space, a fraction, a number over six characters) stops the proxy with
`CODING_EGRESS_CACHE_MB must be a whole number from 0 to 4096.` and never the value. The proxy's
container needs about twice the size beside its own use, since answers that are still arriving
count too (research R23).

**What may be looked up and kept (the request).** Only a `GET`, for a host on the session's list
that is neither one of the operator's private origins nor one for which the session carries the
owner's credential (INV-COD-30) when the request leaves (a credential that Core hands the session
while the host's name is being resolved counts, so that answer is not kept; tasks T100, GAP-69),
with a target of at most 2,048 characters and at most one `Accept`
and one `Accept-Encoding` of at most 256 characters each, and with none of `Authorization`,
`Proxy-Authorization`, `Cache-Control`, `Pragma`, `Range`, `If-Match`, `If-None-Match`,
`If-Modified-Since`, `If-Unmodified-Since` or `If-Range`: a request that asks something of a cache
is not answered by one, and nothing is kept for it. A `HEAD`, a `POST` and the rest never use the
cache, and neither does git's question what a repository has: its host answers it anew for every
session, because the fetch that follows rests on that answer (section 3, step 3). The key is the owner's hash, the host, the origin-form target and the two headers, so an
answer is never given to another owner, to another host or for another target or representation.

**What may be kept (the answer).** A 200 whose host named a lifetime: `s-maxage`, else `max-age`,
less the `Age` that the host (or a cache before it) gave it, which must be a plain number; a
lifetime that was not named is never guessed. Not kept: an answer that says `no-store`, `no-cache` or
`private`, one whose `Cache-Control` repeats a directive, one that varies (`Vary`) by anything but
`Accept`, `Accept-Encoding` and `Authorization` (no request that is served or kept has the last),
one with no length and no chunking (its end is the connection's, which a cut cannot be told from),
one whose body is not as long as it said, and one larger than an object, the smaller of 64 MiB and
a quarter of the cache less 1 KiB. A cookie that an answer sets does not matter: no cookie reaches
a guest and none is kept (research E62). A lifetime of more than an hour is an hour, so that a
mistake of a host is not kept for a year.

**What a hit gives.** The kept headers of the host's answer (`Cache-Control`, `Content-Disposition`,
`Content-Encoding`, `Content-Language`, `Content-Type`, `Date`, `ETag`, `Expires`, `Last-Modified`,
`Vary`), then `Age` (the age that the host gave it plus the time that it has been here) and a
`Content-Length`: a chunked answer is given with its length. It is answered after steps 1 to 4b of
section 3, the request bound and the byte budget, in place of steps 5 and 6: the answer counts
against the session's bytes in, and a hit that would pass the bound is refused with the budget's
text (section 7), as the download would have been. Its log line has the outcome `cached`, the
bytes of the answer in and none out, and no path, query or header (section 4).

**How much.** At most the operator's size, the bodies and 1 KiB for each answer's key and headers;
one owner's answers fill at most a quarter of it, and when they would pass it the owner's oldest go
first, so one owner cannot push another's out; when the cache is full the least recently used goes;
an answer that cannot fit an owner's share is not kept. Answers that are still arriving hold at
most the size again (a capture that would pass it is let go, and a closed or cut one leaves
nothing held). Answers that expired are swept at most once a minute, when an answer is added, and a
lookup of one drops it. The owner's `forget` that the erasure sends the proxy (network-credentials.md,
section 6) drops every answer kept for that owner, and the owner's open sessions, which Core
closes next, keep none from then on, whether a download had begun or begins after it (tasks T100);
one that names a host drops none. Nothing is
written to a file or a volume, and a restart empties the cache.

**What it does not do.** Share an answer between owners (research M22); keep an answer for a host
that carries a credential; revalidate (a stale answer is asked for again, whole); answer a range or
a `HEAD`; or hold more than an hour.

**What it proves** (`tests/invariants/test_coding_egress_cache.py`, INV-COD-31; the real proxy on
real Unix sockets with a local upstream over TLS, a clock that the test moves and the cache's own
rules): a download is kept and given again to the owner's later sessions, through the same tunnel
and another, with its `Age`, after every check and counted against the budget; what a host makes
fit and what it does not (a table of answers and of requests, with the registries' real headers
among them); the key, the owner's isolation and the credential and private-origin bypasses; the
lifetimes and the hour; the sizes (the cache, the owner's quarter, an object, the answers still
arriving) and their order of going; a cut answer, a closed capture and an answer that grows past an
object leave nothing; the `forget`, also for the downloads that end or begin after it; a credential
that arrives while a download begins; a proxy with no size; no file or socket in the module; the
setting's table of values; and the entry point's wiring and the compose files' passthrough.
