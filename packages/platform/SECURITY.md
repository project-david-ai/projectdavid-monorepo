# Security Policy

## Supported Versions

Security updates are provided for the latest stable release only. Make sure you are running the latest version before reporting a vulnerability.

| Version | Supported |
|---|---|
| >= 1.32.0 | ✅ |
| < 1.32.0 | ❌ |

---

## Reporting a Vulnerability

**Please do not open a public GitHub Issue for security vulnerabilities.**

If you discover a security-related issue in Project David, report it privately. All reports are handled with high priority by the maintainer.

**Email:** [engineering@projectdavid.co.uk](mailto:engineering@projectdavid.co.uk)

Include:
- A summary of the issue
- A proof of concept if available
- The version and component affected (Platform, Core API, Sandbox, Inference Worker, Training Pipeline, SDK)

**Acknowledgment:** within 48 hours
**Resolution:** coordinated fix and release before public disclosure

---

## Security Architecture

`pdavid --mode up` orchestrates the full Project David stack. This document covers the complete security posture of the platform and all components it manages. Operators running the platform stack should read this document in full before deployment in production or regulated environments.

---

### Platform Orchestrator

The `pdavid` CLI manages Docker Compose stack lifecycle from the host machine. A container guard exits immediately if the orchestrator detects it is running inside a Docker container, preventing Docker-in-Docker execution paths.

**Secret generation** — all platform secrets (database passwords, API keys, signing keys, sandbox tokens) are generated locally at first run using Python's `secrets` module with cryptographically secure entropy. No secrets are hardcoded in source or images. Secrets are written to a `.env` file on the operator's machine that only its owner reads (mode 0600; one that an earlier release generated is tightened at the next start), excluded from Docker build contexts via `.dockerignore`, and never printed: the first run says only which values are set.

**Docker socket** — the orchestrator (`pdavid` on the host) requires access to the Docker socket (`/var/run/docker.sock`); no container of the shipped stacks mounts it. Any process with Docker socket access has effective root on the host. Operators should restrict access to the socket to trusted users only.

**Least privilege** — only the network planes are given capabilities, for their firewall rules, and only the sandbox runs without a security profile. The training and inference services receive the settings that they read, by name, not the whole `.env`; a setting of your own for them goes into an override file.

**Environment variables** — `HF_TOKEN` and other credentials are passed to containers as environment variables. These are visible via `docker inspect` to any user with Docker socket access. Apply appropriate host-level controls.

**subprocess execution** — the orchestrator uses Python `subprocess` to run Docker Compose commands. `shell=True` is used on Windows hosts for PowerShell compatibility. All command arguments are constructed from internal values — no user input is passed to shell commands. Known suppressions are documented with `# nosec B602`.

---

### License Enforcement

Platform licensing uses an Ed25519 cryptographic offline mechanism. Validation is entirely local — no network call, no registration server, no telemetry. The license file is a signed JSON payload verified against a public key embedded in the platform binary. It cannot be forged without the private key and cannot be modified without invalidating the signature.

The platform will start and operate normally with no network access whatsoever, provided a valid license file is present on disk. The license file is suitable for delivery via USB or any out-of-band channel appropriate to the operator's environment.

---

### Reverse Proxy and Rate Limiting

All inbound traffic passes through nginx before reaching any application service. nginx enforces:

- **Rate limiting** — 300 requests a minute for each API key, 50 of them at once. Ten more wait for their turn, two seconds at most, so a program that asks for one thing after the other is slowed down and never refused. A request without a key is counted for its visitor, with the same allowance, and no visitor gets further than 3,000 a minute, 500 at once, whatever keys it presents. Behind a proxy on a private network, such as one that ends TLS, the visitor is the last address of `X-Forwarded-For`, which that proxy adds; otherwise it is the address that the request comes from. Whoever is refused gets 429 with `Retry-After` at once. A refusal is in the access log, never in the error log.
- **Request size limits** — 100 MB on the core API. Training endpoints accept up to 500 MB for dataset uploads.
- **Upstream retry** — failed upstream connections retry once before returning a 502/503/504.
- **SSE / streaming** — `X-Accel-Buffering: no` is set on all proxied responses for correct streaming behaviour through upstream CDN and load balancer layers.
- **HTTPS** — a TLS server block is included in the nginx configuration as a documented placeholder. Operators must enable it with their own certificates before exposing the platform to untrusted networks. The provided cipher configuration enforces TLSv1.2 and TLSv1.3 with strong ciphers.

The Ray dashboard (port 8265), the Ray client server (port 10001), Ray Serve, vLLM, Ollama and the Jaeger UI ask their callers for no credential. The shipped compose files publish them on the host's loopback interface only (`RAY_BIND_ADDRESS` names a private network's address for the Ray client port), and nginx does not serve them. Reach them from another host through an SSH tunnel; a cluster of several hosts joins over a private overlay such as Tailscale. Inside the stack's Docker network they are reachable by every service on it.

---

### API Key Authentication

Every API endpoint except eight requires a valid API key. Keys are validated via a FastAPI dependency injected at the router level. The validated key object is passed into every route handler, making the authenticated user identity available throughout the request lifecycle. The eight routes that carry no API-key dependency are a closed list that the invariant suite enforces: the root greeting, the health probe, the API description and its three documentation pages, the signed file download (the link's signature is the credential) and the completions route (which authenticates inside its handler); see `apps/core/SECURITY.md` for the routes.

API keys are stored hashed in the database. The plain key is returned exactly once at creation and is never stored or logged. Keys can be named, given an expiry and revoked independently. An ordinary key carries no scope: it acts with all the rights of its owner, an administrator's included when the owner holds admin status. A key made with `read_only=true` has the prefix `ro_`, may use GET, HEAD and OPTIONS and is refused with a 403 for every other method; see `apps/core/SECURITY.md`. Finer scopes are not implemented.

**Admin vs user scoping** — a subset of endpoints require the authenticated key's owner to hold admin status, checked against the database on each request. Regular user keys are rejected with HTTP 403 on admin-scoped routes.

**Self-service vs cross-user access** — API key management endpoints enforce that the authenticated key belongs to the requested user, or that the key owner is an admin. A user cannot read, create, or revoke keys belonging to another user.

---

### WebSocket Authentication

WebSocket endpoints require a short-lived signed JWT issued by the main API. The JWT is validated before the WebSocket connection is accepted — unauthenticated connections are closed with `WS_1008_POLICY_VIOLATION` before any data exchange. Room access is enforced at the token level: a JWT issued for room A cannot be used to join room B. User identity is taken exclusively from the verified JWT payload.

---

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

---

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

---

### Inference Worker

The inference worker runs vLLM through Ray Serve. Each model deployment is isolated as a separate Ray Serve application. The image runs no SSH server and holds no login or key: reach a container through the host (`docker exec`). Nodes of a cluster on several hosts join over a private overlay (Tailscale).

When `RAY_ADDRESS` is set, the worker joins the cluster as a worker node via `ray start --address` before the Python inference process starts. When `RAY_ADDRESS` is empty, the worker starts as the Ray HEAD node.

---

### Training Pipeline

Training jobs are dispatched via Redis queue and consumed by the training worker as subprocess calls within the container. `HF_HUB_OFFLINE=1` prevents any outbound HuggingFace requests during training — required for fully air-gapped deployments.

---

### Dependency Scanning

All repos run Bandit, Ruff, and mypy in CI. Known suppressions are documented inline with `# nosec` annotations and justification. Third-party images in the compose file are pinned by SHA256 digest in production releases.

---

## Known Limitations

| Item | Status | Mitigation |
|---|---|---|
| HTTP only by default | Addressable | HTTPS server block documented in nginx config — enable with operator certificates |
| Docker socket access required by the orchestrator | By design | Restrict Docker socket access to trusted users on the host |
| HF_TOKEN visible via `docker inspect` | By design | Apply host-level access controls on the Docker socket |
| One shared network for every service but the sandbox | By design | The sandbox has a network of its own that only the API shares (INV-SBX-11); segment the other services with Docker network policies |
| `shell=True` on Windows subprocess paths | By design | Windows-only; all arguments are internally constructed |
| The computer shell has no network | By design | Downloads in the shell wait for the allow-listed egress of `specs/016-coding-agent/` |
| The sandbox service holds an admin key (`ADMIN_API_KEY`) | Addressable | It calls the API's internal sandbox routes with it; generated code and the computer shell never see it. A credential that reaches only those routes is follow-up T027 in `specs/013-execution-sandbox/tasks.md` |
| `SANDBOX_RUNTIME=none` or `firejail` (behind `SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE`) does not separate tenants and leaves host files readable | By design | Development only; the default `gvisor` separates them, see `specs/013-execution-sandbox/` |
| Rate limiting at nginx layer only | By design | No application-layer rate limiting — nginx is the enforcement point |

---

## Responsible Disclosure

Project David is maintained by Forty Minute Systems Ltd. We appreciate your patience and your help in keeping the ecosystem safe for the operators and organisations depending on it across more than 100 countries.

*Project David is maintained by Forty Minute Systems Ltd.*
*Intellectual property rights remain vested in Forty Minute Systems Ltd and its respective licensors.*
