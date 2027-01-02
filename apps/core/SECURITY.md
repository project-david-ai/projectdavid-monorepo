# Security Policy

## Supported Versions

Security updates are provided for the latest stable release only. Ensure you are running the latest version before reporting a vulnerability.

| Version | Supported |
|---|---|
| >= 1.27.0 | ✅ |
| < 1.27.0 | ❌ |

---

## Reporting a Vulnerability

**Please do not open a public GitHub Issue for security vulnerabilities.**

If you discover a security-related issue in Project David Core, report it privately. All reports are handled with high priority by the maintainer.

**Email:** [engineering@projectdavid.co.uk](mailto:engineering@projectdavid.co.uk)

Include:
- A summary of the issue
- A proof of concept if available
- The version and component affected (API, Sandbox, Inference Worker, Training Pipeline)

**Acknowledgment:** within 48 hours
**Resolution:** coordinated fix and release before public disclosure

We ask that you do not disclose the issue publicly until a patched version has been released.

---

## Security Architecture

Project David Core is designed for deployment in security-sensitive, air-gapped, and sovereignty-constrained environments. The following documents the current security posture of each major component.

### Reverse Proxy and Rate Limiting

All inbound traffic passes through nginx before reaching any application service. nginx enforces:

- **Rate limiting** — 300 requests a minute for each API key, 50 of them at once. Ten more wait for their turn, two seconds at most, so a program that asks for one thing after the other is slowed down and never refused. A request without a key is counted for its visitor, with the same allowance, and no visitor gets further than 3,000 a minute, 500 at once, whatever keys it presents. Behind a proxy on a private network, such as one that ends TLS, the visitor is the last address of `X-Forwarded-For`, which that proxy adds; otherwise it is the address that the request comes from. Whoever is refused gets 429 with `Retry-After` at once. A refusal is in the access log, never in the error log.
- **Request size limits** — 100 MB maximum body size on the core API. Training endpoints that accept dataset uploads allow up to 500 MB.
- **Upstream retry** — failed upstream connections retry once against the same upstream before returning a 502/503/504, preventing stale DNS entries after container restarts from causing permanent failures.
- **SSE / streaming** — `X-Accel-Buffering: no` is set on all proxied responses, disabling buffering at upstream CDN and load balancer layers for correct streaming behaviour.
- **HTTPS** — a TLS server block is included in the nginx configuration as a documented placeholder. Operators should enable it with their own certificates before exposing the platform to untrusted networks. The provided cipher configuration enforces TLSv1.2 and TLSv1.3 with strong ciphers.

The Ray dashboard (port 8265), the Ray client server (port 10001), Ray Serve, vLLM, Ollama and the Jaeger UI ask their callers for no credential. The shipped compose files publish them on the host's loopback interface only (`RAY_BIND_ADDRESS` names a private network's address for the Ray client port), and nginx does not serve them. Reach them from another host through an SSH tunnel; a cluster of several hosts joins over a private overlay such as Tailscale. Inside the stack's Docker network they are reachable by every service on it.

### API Key Authentication

Every API endpoint except the nine listed below requires a valid API key passed in the request. Keys are validated via a FastAPI dependency (`get_api_key`) injected at the router level. The validated key object is passed directly into every route handler, making the authenticated user identity available throughout the request lifecycle.

The routes that carry no API-key dependency are a closed list, and the invariant suite fails when the application gains a route that authenticates nothing and is not on it with a reason (INV-AUT-08): the root greeting (`GET /`), the health probe (`GET /v1/health`), the API description and its documentation pages (`GET /openapi.json`, `GET /mydocs`, `GET /mydocs/try`, `GET /altredoc`, `GET /docs/oauth2-redirect`), the signed file download (`GET /v1/files/download`, where the link's signature is the credential and its lifetime is bounded) and the completions route (`POST /v1/completions`, which authenticates inside its handler before it looks anything up).

API keys are stored hashed in the database. The plain key is returned exactly once at creation time and is never stored or logged. A process computes the hash of a key once; after that it compares a fingerprint, made with a secret that it draws at its start and writes nowhere. The key's row is read for every request, so a revoked, replaced or expired key is refused at the next one (INV-IAM-12). Keys can be named, given an expiry and revoked independently. An ordinary key carries no scope: it acts with all the rights of its owner, an administrator's included when the owner holds admin status (read from the database on every request); a protected service key (`is_protected`) additionally reaches the Playground's own assistants. A key made with `read_only=true` (`POST /v1/users/{user_id}/apikeys?read_only=true`) is a different kind, for a dashboard, a report or a job: its prefix is `ro_`, issued by the server and covered by the key's hash, so a holder cannot turn it into another kind. It may use GET, HEAD and OPTIONS and is refused with `403 This API key is read-only.` for every other method, on every route and in the training application; a route that authenticates for itself and has no method to offer (the completions route) refuses it too. A key issued before this kind existed is an ordinary key. Finer scopes (one Assistant, a list of tools) are not implemented.

**Admin vs user scoping** — a subset of endpoints (user provisioning, admin operations, model registry management) require the authenticated key's owner to hold admin status. This is checked via `_is_admin()` against the database on each request — there is no ambient admin session. Regular user keys are rejected with HTTP 403 on admin-scoped routes.

**Self-service vs cross-user access** — API key management endpoints enforce that the authenticated key belongs to the requested user, or that the key owner is an admin. A user cannot read, create, or revoke API keys belonging to another user.

**Key rotation** — keys can be revoked individually by prefix without affecting other keys for the same user. Revoked keys are soft-deleted (`is_active=False`) and rejected on all subsequent requests.

**Sharing an Assistant** — a user that an Assistant is shared with may use it. Its MCP tools then run as the owner of the registration, with that registration's own credential; the sharee never reads a token, a header or a credential reference, and the Assistant's vector stores answer only to their owner (INV-AUT-17). A message names only an Assistant that its writer owns or that was shared with them (INV-AUT-15).

**Sandbox tokens** — no route hands a client a token that runs code. Core signs such tokens for its own Runs and for the coding tool, and its admission check takes a program's owner from the signed Run; a token that names a user and no Run admits nothing (INV-AUT-12). The one sandbox token a client is given, `GET /v1/computer/session`, watches a computer session. A computer shell's files are announced by the sandbox's own frames alone, with the link made for the file's owner (INV-AUT-25).

**Credentials in source** — no file of the applications or the packages may carry a password inside a connection URL, and a scan in the invariant suite fails the build on one (INV-AUT-18).

### WebSocket Authentication

WebSocket endpoints require a short-lived signed JWT issued by the main API. The JWT is validated before the WebSocket connection is accepted — unauthenticated connections are closed with `WS_1008_POLICY_VIOLATION` before any data exchange occurs. Room access is enforced at the token level: a JWT issued for room A cannot be used to join room B. User identity is taken exclusively from the verified JWT payload — any `user_id` supplied in the message body is ignored.

### Sandbox — Code Interpreter

gVisor is the default runtime: with `SANDBOX_RUNTIME` unset, generated code runs in a gVisor sandbox of its own, and the sandbox image installs the pinned `runsc` release. It has no Firejail, no network tool and no setuid or setgid file (the unsafe `firejail` runtime needs an image built with `INSTALL_FIREJAIL=true`). `SANDBOX_RUNTIME` can also name `none` or `firejail`, but neither separates tenants from each other or hides the host, so the sandbox refuses them (every execution is refused with a fixed message) unless `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE` holds the sentence `generated-code-can-reach-the-host-and-other-tenants`. That is for local development only: no generated file contains it, and the log says `UNSAFE SANDBOX` when the service starts and for every execution. `DISABLE_FIREJAIL` no longer selects anything, for generated code or for the computer shell (below). Design, threat model, measurements and the upgrade guide: [`specs/013-execution-sandbox/`](../../specs/013-execution-sandbox/).

| Runtime | What it gives | What it does not give |
|---|---|---|
| `gvisor` (default) | User-space kernel (`runsc`, rootless), no network, read-only skeleton root, the workspace as the only writable host path, a private `/tmp` per execution, no inherited credentials, hardened resource limits, a self-test at startup | Hardware isolation. It shares the host kernel and costs CPU and memory (measured figures are in the specification) |
| `firejail` (development only, needs the acknowledgement) | `--private=<workspace>`, `--caps.drop=all`, `--seccomp`, `--nogroups`, `--nosound`, `--notv`, `--net=none`; rlimits | Separation of tenants from each other, or hiding of files the service user can read |
| `none` (development only, needs the acknowledgement) | Process-group kill, wall-time and output caps, a memory and workspace watchdog, a scrubbed environment for the child, workspace removed afterwards | Isolation. The code runs with the sandbox service's own rights |

Every runtime starts from the hardened limits (300 s wall time and CPU time, 1 GiB of memory, 256 processes, 256 MiB per file, 1024 open files, 256 MiB of `/tmp`, 1 GiB of workspace, 16 MiB of output); each is set with `SANDBOX_LIMIT_*` (see `.env.example`), and the start-up log names a limit that the chosen runtime cannot enforce itself. A configuration the sandbox refuses, or a runtime that cannot start (for example a host that cannot run gVisor), makes every execution fail with a fixed message; the service never falls back to a weaker runtime. `python -m sandbox.cli.doctor` reports what a host can do before an upgrade, names the setting that stops gVisor when it is not ready, and `--debug` shows runsc's own error lines.

gVisor runs rootless in the sandbox container, which therefore runs without Docker's default AppArmor profile and seccomp filter (`apparmor:unconfined`, `seccomp:unconfined`, measured: each stops runsc in the image); it has no added capability and no device. The service runs as an unprivileged user, and generated code and the computer shell run inside gVisor, not in the container, but an escape from gVisor would meet a container with fewer protections than Docker's defaults (narrower profiles in place of the two `unconfined` settings are follow-up T024). The container joins a network of its own that only the API shares and that has no route out, and it receives only `ADMIN_API_KEY` and the `SANDBOX_*` settings, never the whole `.env` (INV-SBX-11). A host that restricts unprivileged user namespaces (Ubuntu 24.04 and later) needs the AppArmor profile that the repository ships for `runsc` (`apps/core/docker/sandbox/apparmor/sandbox-runsc`), which allows user namespaces for that one binary, or the host-wide `kernel.apparmor_restrict_unprivileged_userns=0`; a compose file from an earlier version needs the `apparmor:unconfined` line. Without them the sandbox refuses every execution and says why.

A static blocklist rejects submissions containing `__import__`, `exec`, `eval`, `subprocess`, `os.system`, `shutil.rmtree`, and related patterns before execution, and syntax is validated with `ast.parse` before the process is spawned. These are convenience checks that catch mistakes; they are **not a security boundary**. Isolation comes from the runtime. Workspaces are removed after each execution, a failed removal is logged, and leftovers are swept.

An installation made before this change has `DISABLE_FIREJAIL=true` in its `.env`, which used to run generated code without isolation. It now selects nothing: the sandbox runs gVisor, or refuses executions where the host cannot run it, and the log says why. Read the upgrade guide in the specification before upgrading a deployment that serves other people.

### Sandbox — Computer Shell

Each computer shell session runs in the runtime that `SANDBOX_RUNTIME` chooses for the Code Interpreter, through the same seam (INV-SBX-10). With gVisor, the default:

- The shell is `bash` in a gVisor sandbox of its own: the read-only skeleton root, the session's workspace as the only writable host path, a private `/tmp`, **no network**
- It inherits only the allowlisted environment: no `ADMIN_API_KEY` and no other credential of the service
- The memory and workspace limits are watched for the whole session and the output of each command is capped; a session that crosses one is ended and names the limit
- An elevated session is refused, and the image has no `sudo`
- A sandbox that is failed or refused (an unknown runtime, an unacknowledged unsafe runtime, a host that cannot run gVisor) refuses the session in fixed words; nothing falls back to a shell without isolation
- At most one shell is alive per room at any time — stale sessions are torn down before new ones are registered
- Sessions auto-destruct after 5 minutes of inactivity
- Files generated during a session are harvested and uploaded to the file server on session end, then the session directory is removed

Because the shell has no network, `pip install`, `curl` and other downloads do not work in it; network access for it waits for the allow-listed egress of [`specs/016-coding-agent/`](../../specs/016-coding-agent/). With an unsafe runtime (`none` or `firejail`, behind the acknowledgement) the shell runs as the service user with the filtered environment, as generated code does.

### Inference Worker

The inference worker runs vLLM through Ray Serve. Each model deployment is isolated as a separate Ray Serve application. The image runs no SSH server and holds no login or key: reach a container through the host (`docker exec`). Nodes of a cluster on several hosts join over a private overlay (Tailscale).

### Training Pipeline

Training jobs are dispatched via Redis queue. The training worker consumes jobs and executes them as subprocess calls within the container. `HF_HUB_OFFLINE=1` can be set to prevent any outbound HuggingFace requests during training — required for fully air-gapped deployments.

### Secret Management

All platform secrets are generated locally at first run using Python's `secrets` module. No secrets are hardcoded in source code or container images. Secrets are stored in a `.env` file on the operator's machine and explicitly excluded from Docker build contexts via `.dockerignore`. `HF_TOKEN`, when set, is passed to containers as an environment variable — operators in classified environments should apply appropriate host-level access controls on the Docker socket.

### Inference Credentials

Two kinds of credential call models, and neither stands in for the other ([`docs/inference.md`](docs/inference.md)):

- **A caller's provider key**, for models on the caller's own account at a provider. It is encrypted before it is stored, resolved only for its owner and its provider, for the call that names it, and no answer, listing or log carries it. A caller without one is refused: no worker falls back to a credential of the operator's (INV-INF-05 to INV-INF-07, INV-INF-21).
- **The operator's Bedrock key**, for managed models alone. It is read from a file (`BEDROCK_API_KEY_FILE`), like the secret that Core shares with the operator's billing service (`MANAGED_BILLING_BRIDGE_SECRET_FILE`). Keep both files out of the checkout, `.env`, the image, command lines and logs, and mount them read-only into the `api` service and no other. A request that brings a key of its own for a managed model is refused. Core reads no cloud metadata and creates no credential (INV-INF-27, INV-INF-28).

### Model Context Protocol (MCP) Security

Project David supports remote Model Context Protocol (MCP) servers as first-class tool providers. MCP registration, credential ownership, discovery, attachment, and execution are handled by Project David Core rather than delegated to the end-user SDK.

#### Tenant Isolation

Remote MCP servers are represented by tenant-owned server registrations.

A registration belongs to a specific Project David user or tenant and is resolved within that ownership boundary. Two tenants may register the same remote MCP endpoint while using entirely different credentials.

MCP credentials are not globally attached to a URL and are not shared implicitly between users.

Credential lookup during execution is constrained by both the credential identifier and authenticated owner. A credential belonging to one tenant cannot be resolved through another tenant's MCP registration.

#### Credential Storage

Authenticated MCP registrations reference a Project David credential record rather than storing authentication material directly in the server registration, assistant configuration, tool definition, or inference state.

Credential values are encrypted before persistence using Fernet authenticated encryption.

The encryption key is supplied independently through:

`PROJECT_DAVID_CREDENTIAL_KEY`

The encryption key is not stored alongside encrypted credential material.

If the required encryption key is unavailable, credential encryption and decryption fail closed rather than falling back to plaintext storage.

Credential records retain an encryption version so that future encryption migrations can be introduced without silently changing the interpretation of existing ciphertext.

#### Secret Resolution

MCP credentials are resolved only when Core is preparing an authenticated outbound request to the registered MCP server.

The plaintext credential:

- is not returned through the MCP registration API
- is not embedded in assistant tool configuration
- is not stored in Redis inference state
- is not included in normal object representations
- is not included in MCP tool metadata
- is not returned to the SDK during tool discovery
- is not required to be resupplied by the client during inference
- is not intentionally written to application logs or error responses

Decryption occurs at the outbound execution boundary and the resolved secret is applied to the remote MCP request immediately before transport.

The client therefore interacts with an MCP server registration and its exposed tools, not with the underlying authentication secret.

#### Authenticated MCP Execution

Authenticated MCP tool execution is owned by Project David Core.

The SDK does not execute registered remote MCP tools locally and does not need access to the remote provider credential.

The execution path is:

1. An authenticated user registers a remote MCP server and supplies its credential.
2. Core encrypts the credential and persists an indirect credential reference on the MCP registration.
3. Core performs MCP tool discovery through the registered server.
4. Selected MCP tools may be attached to an assistant.
5. During inference, the model selects an attached MCP tool.
6. Core resolves the tenant-owned credential server-side.
7. Core opens the authenticated MCP transport and executes the remote tool.
8. The remote result is returned into the inference loop as a tool result.
9. The model continues the conversation using that result.

The original remote credential is not required to cross the SDK boundary again after registration.

#### Tool-Call Correlation

Structured tool calls emitted by model providers are normalized into Project David's internal tool-call representation before dispatch.

Every promoted structured call receives a stable tool-call identifier if the provider did not supply one.

The same identifier is preserved across:

- assistant tool-call persistence
- action creation
- MCP dispatch
- remote tool execution
- tool-result persistence
- subsequent model turns

This prevents tool results from becoming detached from the model call that initiated them and provides a consistent correlation boundary across providers.

Provider-native structured tool calls are authoritative when available. Project David's legacy textual function-call parser remains available as a compatibility fallback for providers that do not emit structured tool-call events.

#### Tool Discovery and Attachment

Remote MCP tools are discovered by Core using the registered server configuration.

Assistant attachment stores the exposed tool definition required for model selection but does not copy the underlying MCP authentication credential into the assistant.

A model therefore receives the callable tool schema necessary to decide whether to use a tool without receiving the secret required to authenticate to the remote service.

#### Authentication Schemes

A registration of a remote MCP server has at most one of these. Each belongs to the registration's owner, is used in Core alone, and none is ever returned by the API:

- **A bearer token** that the owner supplies. Core encrypts it as described above.
- **A role in the owner's AWS account**, for AWS's own MCP servers. Core assumes the role for a short time and signs the requests; no AWS key of the owner is stored. See section 30 of `MCP.md`.
- **The owner's sign-in** at the service that the server names, with OAuth 2.1 and PKCE, for servers that act for a person. Core keeps the refresh token encrypted, renews the access token by itself, sends it to that one server, and drops both when the owner signs out, deletes the registration or deletes the account. See section 31 of `MCP.md`; services that want a registered client, Google among them, need the operator's file of [`docs/mcp-sign-in-clients.md`](docs/mcp-sign-in-clients.md), which holds a secret.

The authentication model is deliberately separated from MCP server registration and tool execution, so none of the three needs provider-specific execution paths. Certificate authentication and other credential mechanisms are not supported.

#### Failure Behaviour

Authenticated MCP execution fails closed when required authentication material cannot be resolved or decrypted.

Authentication failures from the remote MCP server are treated as execution failures and are not converted into anonymous requests.

Project David does not intentionally fall back from an authenticated MCP registration to unauthenticated transport if credential resolution fails.

Malformed structured tool calls, invalid argument payloads, and tool calls that cannot be correlated safely are rejected rather than executed with ambiguous state.

#### Public MCP Servers

MCP servers that require no authentication may be registered and executed without a credential.

Authenticated and unauthenticated MCP servers use the same Core-owned discovery, assistant attachment, routing, execution, and result-handling architecture. Authentication is an execution concern attached to the server registration rather than a separate tool system.

This separation is intended to prevent authentication-specific behaviour from leaking into model prompting, SDK execution, or individual MCP tool implementations.

#### Operator Responsibilities

Operators enabling remote MCP servers should:

- use dedicated provider credentials with the minimum required permissions
- rotate MCP credentials according to the remote provider's security policy
- protect `PROJECT_DAVID_CREDENTIAL_KEY` independently from the database containing encrypted credentials
- restrict access to Docker, container environments, database administration, and host process inspection
- use HTTPS MCP endpoints when credentials are transmitted over remote networks
- revoke remote provider credentials immediately if the Project David host or credential-encryption key is suspected to be compromised
- avoid placing live MCP credentials in source-controlled `.env`, test fixtures, assistant definitions, or integration scripts

Authenticated MCP integration tests should obtain credentials from local secret-bearing test configuration and must not commit live provider credentials to the repository.

### Credential and Fingerprint Key Rotation & Recovery

Core encrypts tenant-owned credentials (`credentials` table: `inference_provider`, MCP auth, and coding `network` rows) with `PROJECT_DAVID_CREDENTIAL_KEY` (Fernet) and fingerprints active provider keys with `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY` (32-byte hex HMAC-SHA256).

Both services support optional comma-separated transition keys without requiring a schema migration:

- `PROJECT_DAVID_CREDENTIAL_KEYS_PREVIOUS` — decrypt-only fallback Fernet keys (`MultiFernet`). All new writes and re-encryptions use `PROJECT_DAVID_CREDENTIAL_KEY` alone.
- `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEYS_PREVIOUS` — previous 32-byte hex HMAC keys checked during provider-key duplicate detection while active rows are migrated to `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY`.

#### Controlled (zero-downtime) rotation

1. **Back up first.** Store an encrypted copy of the current `.env` (or secret manager version) and a database backup **independently** from the live host. Loss of the active Fernet key without a backup makes existing encrypted credentials permanently unrecoverable.
2. **Generate new keys** (do not print them into logs or shell history):
   - Fernet key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
   - HMAC key: `openssl rand -hex 32`
3. **Enter dual-key mode.** Set `PROJECT_DAVID_CREDENTIAL_KEY` and `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY` to the new keys, move the outgoing keys into `PROJECT_DAVID_CREDENTIAL_KEYS_PREVIOUS` and `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEYS_PREVIOUS`, and restart the API containers.
4. **Dry run** (reads only, logs counts and IDs — never keys, plaintext, ciphertext, or fingerprints):
   ```bash
   python -m src.api.entities_api.cli.rotate_credential_keys --dry-run
   ```
5. **Apply** (locks rows in `user → provider_key → credential` order, skips `"revoked"` rows, verifies round-trip decryption with the new Fernet key, and refuses on HMAC collisions):
   ```bash
   python -m src.api.entities_api.cli.rotate_credential_keys --apply
   ```
6. **Verify and exit dual-key mode.** Run `--verify-only` (exits `0` only when every active row uses the new keys alone), then remove `PROJECT_DAVID_CREDENTIAL_KEYS_PREVIOUS` and `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEYS_PREVIOUS`, restart the API containers, and re-run `--verify-only`:
   ```bash
   python -m src.api.entities_api.cli.rotate_credential_keys --verify-only
   ```

#### Rollback

- **Before removing `*_PREVIOUS` (and before `--apply`):** restore the previous values of `PROJECT_DAVID_CREDENTIAL_KEY` and `PROJECT_DAVID_PROVIDER_KEY_HMAC_KEY`, clear `*_PREVIOUS`, and restart.
- **After `--apply`:** restore the previous keys as active **and** place the newer keys in `*_PREVIOUS` so rows already re-encrypted remain decryptable, restart, then run `--apply` and `--verify-only` to roll forward or back cleanly.

#### Emergency rotation (suspected compromise)

1. Complete steps 1–6 above immediately to replace Core's keys and evict the compromised keys from runtime memory.
2. **Rotate or revoke upstream external credentials** (provider API keys, MCP bearer tokens and sign-ins, coding network credentials). Re-encrypting database rows does **not** invalidate plaintext secrets that an attacker could have decrypted offline using a compromised key and database dump.

### Dependency Scanning

All repos run Bandit, Ruff, and mypy in CI. Known suppressions are documented inline with `# nosec` annotations and justification. `shell=False` is enforced on all subprocess calls except where Windows compatibility requires `shell=True`, in which case all arguments are internally constructed with no user input.

---

## Known Limitations

| Item | Status | Mitigation |
|---|---|---|
| HTTP only by default | Addressable | HTTPS server block documented in nginx config — enable with operator certificates |
| HF_TOKEN visible via `docker inspect` | By design | Apply host-level access controls on the Docker socket |
| One shared network for every service but the sandbox | By design | The sandbox has a network of its own that only the API shares (INV-SBX-11); segment the other services with Docker network policies |
| `shell=True` on Windows subprocess paths | By design | Windows-only; all arguments are internally constructed |
| The computer shell has no network | By design | Downloads in the shell wait for the allow-listed egress of `specs/016-coding-agent/` |
| The sandbox service holds an admin key (`ADMIN_API_KEY`) | Addressable | It calls the API's internal sandbox routes with it; generated code and the computer shell never see it. A credential that reaches only those routes is follow-up T027 in `specs/013-execution-sandbox/tasks.md` |
| `SANDBOX_RUNTIME=none` or `firejail` (behind `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE`) does not separate tenants and leaves host files readable | By design | Development only; the default `gvisor` separates them, see `specs/013-execution-sandbox/` |
| Requests per minute are limited at the nginx layer only | By design | nginx is the enforcement point. Core itself bounds work and not requests: for example the completions that one owner has in flight on the compatible routes (`OPENAI_COMPAT_MAX_IN_FLIGHT`, 8) |
| An MCP server that wants a client certificate, or a sign-in without OAuth 2.1 and PKCE, cannot be used | Current scope | Bearer tokens, AWS roles and OAuth sign-ins are supported; each is isolated behind the registration's owner, so another scheme needs no provider-specific tool execution path |

---

## Responsible Disclosure

Project David Core is maintained by Forty Minute Systems Ltd. We appreciate your patience and your help in keeping the ecosystem safe for the operators and organisations depending on it across more than 100 countries.

*Project David is maintained by Forty Minute Systems Ltd.*
*Intellectual property rights remain vested in Forty Minute Systems Ltd and its respective licensors.*
