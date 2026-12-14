# Control inventory: Code Interpreter isolation

Every control that stands between model-written code and the tenant, the host or the platform,
what provides it under each runtime, and what proves it. "Yes" means the control is in place and
proved; "No" means it is absent and registered as a gap; "n/a" means it does not apply to that
runtime. Invariant proofs are in `tests/invariants/test_sandbox.py`, probes in
`apps/core/tests/sandbox_isolation`. The threats the controls answer are in
[threat-model.md](threat-model.md).

## Before the code starts

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C01 | The code receives an allowlist of fifteen names and `LC_*`, never the service's environment | service | Yes | Yes | Yes | INV-SBX-01 |
| C02 | The guest has an environment of its own (its home, scratch and cache directories) | runtime | n/a | n/a | Yes | INV-SBX-01 |
| C03 | `runsc` itself starts with three variables | runtime | n/a | n/a | Yes | INV-SBX-01 |
| C04 | The runtime is chosen by `SANDBOX_RUNTIME`; unset keeps the legacy rule; an explicit name wins | service | Yes | Yes | Yes | INV-SBX-02 |
| C05 | An unknown runtime, a malformed limit or a runtime that cannot start refuses every execution in fixed words; no fallback | service | Yes | Yes | Yes | INV-SBX-02 |
| C06 | The real Firejail option list is run once at start-up | runtime | n/a | Yes | n/a | INV-SBX-08 |
| C07 | The platform's generated configuration selects an isolating runtime | tooling | No | n/a | n/a | INV-SBX-09; GAP-21 |
| C08 | A script outside the workspace is not started | runtime | n/a | n/a | Yes | INV-SBX-03 |

## What the code can see and do

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C10 | A skeleton root with four tiny files and mount points, no host data | runtime | No | No | Yes | INV-SBX-03 |
| C11 | Interpreter and library files are mounted read-only and nothing else of the host | runtime | No | No | Yes | INV-SBX-03 |
| C12 | An operator's extra read-only path may not expose a forbidden root or anything below it | runtime | n/a | n/a | Yes | INV-SBX-03 |
| C13 | Scratch space (`/tmp`, `/dev/shm`) is private, memory-backed and size-limited | runtime | No | No | Yes | INV-SBX-04, INV-SBX-05 |
| C14 | The workspace is the only writable host path; per hashed owner and per run, mode 0700 | service and runtime | Directory convention only | Directory convention only | Mount boundary | INV-SBX-04; GAP-22 |
| C15 | The host's processes, files and the service's environment are not visible | runtime | No | Partly (processes, not files) | Yes | INV-SBX-04; GAP-23 |
| C16 | No capabilities, no new privileges | runtime | No | Yes (`--caps.drop=all`) | Yes | INV-SBX-03, INV-SBX-08 |
| C17 | Own pid, ipc, uts, mount and network namespaces | runtime | No | Not tested one by one (the probes for processes, mounts and the network are closed) | Yes | INV-SBX-03 |
| C18 | No network | runtime | No | Yes (`--net=none`) | Yes (`--network=none` and no network namespace sharing) | INV-SBX-03, INV-SBX-08 |
| C19 | A syscall filter | runtime | No | Yes (seccomp) | Yes (the sentry answers the calls) | INV-SBX-08, INV-SBX-03 |
| C20 | A runtime states what it guarantees and never more | runtime | Yes | Yes | Yes | INV-SBX-04, the probe-agreement test |

## While it runs

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C30 | Wall time, enforced while the code keeps printing | service | Yes (when a limit is set) | Yes (when set) | Yes (300 s default) | INV-SBX-06 |
| C31 | Output cap | service | Yes (when set) | Yes (when set) | Yes (16 MiB default) | INV-SBX-06 |
| C32 | Memory: address-space limit plus a watchdog charging proportional share | runtime and service | Watchdog only | Yes | Yes | INV-SBX-06 |
| C33 | Workspace size watchdog, links not followed | service | Yes (when set) | Yes (when set) | Yes (1 GiB default) | INV-SBX-06 |
| C34 | CPU time, processes, file size, open files | runtime | No | Yes (rlimits, when set) | Yes (rlimits, defaults set) | INV-SBX-05 |
| C35 | Default limits | policy | No | No | Yes | INV-SBX-05; GAP-24 |
| C36 | A limit the runtime cannot enforce itself is named at start-up | service | Yes | Yes | Yes | INV-SBX-05 |

## When it ends

| # | Control | Layer | `none` | Firejail | gVisor | Proof |
|---|---|---|---|---|---|---|
| C40 | The process and its group are killed while still running, then reaped, on every outcome | service | Yes | Yes | Yes | PI-14 |
| C41 | The runtime's own state (bundle, container) is cleaned once, and not at all when nothing started | service and runtime | n/a | n/a | Yes | PI-14, INV-SBX-03 |
| C42 | The one-off workspace is removed; a run's workspace is kept for its run | service | Yes | Yes | Yes | PI-14 |
| C43 | A hostile tree is removed completely and nothing it links to is touched; a failed removal is reported, not swallowed | service | Yes | Yes | Yes | INV-SBX-07 |
| C44 | The sweepers remove what a request could not; the erasure drain refuses while a workspace is left | service | Yes | Yes | Yes | INV-SBX-07 |
| C45 | Only regular, non-link files are uploaded, as the owner | service | Yes | Yes | Yes | PI-14 |
| C46 | The client is told in fixed words, and the socket is closed | service | Yes | Yes | Yes | PI-14 |
| C47 | Detached background processes do not survive the execution | runtime | No (measured) | Killed after the idle timeout | Yes | threat-model R4 |

## For the operator

| # | Control | Layer | Proof |
|---|---|---|---|
| C50 | `python -m sandbox.cli.doctor` reports what the selected runtime can do on this host, runs a throwaway self-test and exits non-zero when it is not ready | tooling | `apps/core/tests/unit/test_sandbox_doctor.py` |
| C51 | The image installs `runsc` only with `INSTALL_GVISOR=true`, from a pinned release checked against a SHA-512 | image | Dockerfile; checked by the `sandbox-isolation` workflow's own download |
| C52 | The workflow `sandbox-isolation` runs the probes with gVisor and Firejail installed and fails when a runtime is missing | CI | `SANDBOX_ISOLATION_REQUIRED=1` |

## Controls that are not provided

The regex blocklist of the handler is not counted (research D10). Rate limiting, per-tenant
quotas and abuse detection are application policies outside this context (threat-model R10). The
computer shell's own wrapper is outside the seam (T019).
