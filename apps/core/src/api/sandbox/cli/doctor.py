"""Report what the selected isolation runtime can and cannot do on this host.

    python -m sandbox.cli.doctor [--json] [--debug] [--runtime gvisor]

Run it in the sandbox container (or on a candidate host) before an upgrade and
whenever executions are refused: gVisor is the default runtime, and a host that
cannot run it refuses every execution instead of running code without a sandbox.
It never changes anything except starting one throwaway sandbox for the runtime's
self-test. In a container it also reports, by names only, what the container can reach
(INV-SBX-11): settings beyond the listed ones, services of the platform that resolve and
a route beyond its own network. That report does not change the exit status. Exit status 0 means the runtime is ready. ``--runtime none`` or
``firejail`` is refused unless the acknowledgement of an unsafe runtime is set.
``--debug`` keeps runsc's own logs of that self-test and prints their error lines:
when gVisor cannot start, they say why (the one line in the report is only the last).

An operator tool: the failures it reports (including the text of a rejected
launch) go to the terminal of the person who runs it, so it lives under ``cli``.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import socket
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Mapping

from sandbox.services.coding.environments import check_environment, parse_environments
from sandbox.services.coding.settings import CodingConfigError, coding_settings_from_env
from sandbox.services.isolation.policy import IsolationError
from sandbox.services.isolation.selection import (
    ENFORCEMENT,
    RUNTIME_NAMES,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    create_runtime,
    is_unsafe,
    legacy_switch_set,
    resolve_runtime_name,
    unenforced_limits,
)

#: The settings that the compose files hand to the sandbox container: the names that the
#: service reads (a test keeps this list equal to them).
LISTED_SETTINGS = frozenset(
    """
ADMIN_API_KEY SANDBOX_SERVICE_KEY SANDBOX_API_BASE_URL SANDBOX_RUNTIME SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE
SANDBOX_EXECUTIONS_PER_OWNER SANDBOX_SHELLS_PER_OWNER SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER
SANDBOX_GVISOR_CGROUPS SANDBOX_GVISOR_DEBUG_LOG SANDBOX_GVISOR_PLATFORM
SANDBOX_GVISOR_PYTHONPATH SANDBOX_GVISOR_RO_PATHS SANDBOX_GVISOR_RUNSC SANDBOX_GVISOR_STATE_DIR
SANDBOX_LIMIT_CPU_SECONDS SANDBOX_LIMIT_FILE_SIZE_MB SANDBOX_LIMIT_MEMORY_MB
SANDBOX_LIMIT_OPEN_FILES SANDBOX_LIMIT_OUTPUT_MB SANDBOX_LIMIT_PROCESSES SANDBOX_LIMIT_TMP_MB
SANDBOX_LIMIT_WALL_SECONDS SANDBOX_LIMIT_WORKSPACE_MB
CODING_CALL_MAX_TIMEOUT_SECONDS CODING_CALL_TIMEOUT_SECONDS CODING_EGRESS_RUN_DIR
CODING_ENVIRONMENTS CODING_GIT_RUN_DIR CODING_MAX_EDIT_BYTES CODING_MAX_OUTPUT_CHARS
CODING_NO_OUTPUT_SECONDS CODING_SESSIONS_PER_OWNER CODING_SESSIONS_TOTAL CODING_SESSION_CPUS
CODING_SESSION_CPU_SECONDS CODING_SESSION_IDLE_SECONDS CODING_SESSION_LIFETIME_SECONDS
CODING_SESSION_MEMORY_BYTES CODING_SESSION_PROCESSES CODING_SESSION_TMP_BYTES CODING_UNDO_DEPTH
CODING_WORKSPACES_PER_OWNER CODING_WORKSPACE_BYTES CODING_WORKSPACE_RETENTION_SECONDS
CODING_WORKSPACE_ROOT
""".split()
)

#: What a container of the sandbox image holds without a compose file: the image's own
#: settings and those that Docker adds.
IMAGE_NAMES = frozenset(
    "GPG_KEY HOME HOSTNAME LANG PATH PYTHONUNBUFFERED PYTHON_SHA256 PYTHON_VERSION TERM".split()
)

#: The names under which the platform's compose files run their other services. None of them
#: may resolve in the sandbox container: only the API shares its network.
OTHER_SERVICES = tuple(
    """
db my_mysql_cosmic_catalyst qdrant qdrant_server redis browser browserless_chromium searxng
searxng-relay searxng_relay otel-collector otel_collector jaeger jaeger_ui ingestion-worker
coding-egress coding_egress coding-git coding_git agent-egress agent_egress samba samba_server
router pd_router nginx nginx_proxy inference-worker inference_worker training-worker
training_worker training-api training_api
""".split()
)


def _resolving(names, resolve, seconds: float = 10.0) -> list[str]:
    """Those of ``names`` that resolve, each looked up apart so that a slow resolver ends."""

    def found(name: str) -> str | None:
        try:
            resolve(name, None)
        except OSError:
            return None
        return name

    pool = ThreadPoolExecutor(max_workers=len(names) or 1)
    lookups = [pool.submit(found, name) for name in names]
    done, _ = wait(lookups, timeout=seconds)
    pool.shutdown(wait=False, cancel_futures=True)
    return sorted(result for lookup in done if (result := lookup.result()))


def _routes_beyond(proc_root: str) -> list[str]:
    """The routes that lead out of the container's own network, by interface and family."""
    found = set()
    for line in (_read(os.path.join(proc_root, "net", "route")) or "").splitlines()[1:]:
        fields = line.split()
        if len(fields) > 7:
            interface, destination, gateway = fields[0], fields[1], fields[2]
            if gateway != "00000000" or (destination, fields[7]) == ("00000000",) * 2:
                found.add(f"{interface} (IPv4)")
    for line in (
        _read(os.path.join(proc_root, "net", "ipv6_route")) or ""
    ).splitlines():
        fields = line.split()
        if len(fields) == 10 and fields[9] != "lo":
            default = set(fields[0]) == {"0"} and fields[1] == "00"
            if default or set(fields[4]) != {"0"}:
                found.add(f"{fields[9]} (IPv6)")
    return sorted(found)


def boundary_report(
    environ: Mapping[str, str], *, resolve=socket.getaddrinfo, proc_root: str = "/proc"
) -> dict[str, list[str]]:
    """What the sandbox container can see and reach, by names only (INV-SBX-11)."""
    report = {
        "settings_beyond_the_listed_ones": sorted(
            set(environ) - LISTED_SETTINGS - IMAGE_NAMES
        ),
        "services_that_resolve": _resolving(OTHER_SERVICES, resolve),
        "routes_beyond_its_network": _routes_beyond(proc_root),
    }
    # A key of a user of the platform, which has a two-letter prefix, is more than the
    # sandbox needs: it needs ``SANDBOX_SERVICE_KEY`` and no other (INV-SBX-17).
    wider = ["ADMIN_API_KEY"] if environ.get("ADMIN_API_KEY") else []
    if re.match(r"[a-z]{2}_", environ.get("SANDBOX_SERVICE_KEY") or ""):
        wider.append("SANDBOX_SERVICE_KEY")
    if wider:
        report["platform_api_key_held_as"] = wider
    return report


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def host_facts() -> dict[str, Any]:
    status: dict[str, str] = {}
    text = _read("/proc/self/status") or ""
    for line in text.splitlines():
        key, _, value = line.partition(":")
        status[key] = value.strip()
    return {
        "kernel": platform.release(),
        "machine": platform.machine(),
        "euid": os.geteuid(),
        "in_container": os.path.exists("/.dockerenv"),
        "cap_eff": status.get("CapEff"),
        "no_new_privs": status.get("NoNewPrivs"),
        "seccomp": status.get("Seccomp"),
        "max_user_namespaces": _read("/proc/sys/user/max_user_namespaces"),
        "unprivileged_userns_clone": _read(
            "/proc/sys/kernel/unprivileged_userns_clone"
        ),
        "apparmor_restricts_userns": _read(
            "/proc/sys/kernel/apparmor_restrict_unprivileged_userns"
        ),
        "security_label": _read("/proc/self/attr/current"),
        "kvm_device": os.path.exists("/dev/kvm"),
        "cgroup_v2": os.path.exists("/sys/fs/cgroup/cgroup.controllers"),
    }


def hints(host: Mapping[str, Any]) -> list[str]:
    """What to change when the container or the host stops runsc, from the facts above.

    Each line names a setting that was measured to stop gVisor in a container (the
    ``image`` job of the workflow ``sandbox-isolation``), and where the platform's
    compose file already sets what is needed.
    """
    found = []
    if str(host.get("security_label") or "").startswith("docker-default"):
        found.append(
            "the container runs under Docker's default AppArmor profile, which denies "
            "the mounts that runsc makes: the sandbox service needs security_opt "
            "apparmor:unconfined (the platform's compose file sets it; a compose "
            "file from an earlier version does not)."
        )
    if str(host.get("seccomp")) == "2":
        found.append(
            "the container runs under a seccomp filter, which stops runsc from creating "
            "a user namespace: the sandbox service needs security_opt seccomp:unconfined."
        )
    if str(host.get("apparmor_restricts_userns")) == "1":
        found.append(
            "the host lets only programs with an AppArmor profile create user "
            "namespaces (kernel.apparmor_restrict_unprivileged_userns=1, the default "
            "on Ubuntu 24.04 and later): load the profile that lets runsc create them "
            "(apps/core/docker/sandbox/apparmor/sandbox-runsc), or set the value to 0 "
            "on the host (specs/013-execution-sandbox/migration-plan.md, section 2.4)."
        )
    return found


#: runsc writes glog lines: a level letter, the date, then the message. It reports its
#: own fatal error as a warning, so a warning that says "failed" or "fatal" counts.
_LOG_ERROR = re.compile(
    r"^(?:[EF]\d{4} |W\d{4} .*(?:fatal|failed|failure|denied|not permitted))", re.I
)


def debug_excerpt(directory: str, limit: int = 40) -> list[str]:
    """The error lines of runsc's own logs in ``directory``, oldest first.

    The sentry and the gofer log through their own files, so the file's name
    (``boot``, ``gofer``, ``run``) goes in front of each line. A log with no error
    line contributes its last lines instead: a process that was killed says nothing.
    The clean-up that follows a failed start (``delete``) says nothing about why.
    """
    lines: list[str] = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return lines
    for name in names:
        text = _read(os.path.join(directory, name))
        if not text:
            continue
        stage = name.rsplit(".", 2)[-2] if name.count(".") >= 2 else name
        if stage == "delete":
            continue
        found = [line for line in text.splitlines() if _LOG_ERROR.match(line)]
        for line in found or text.splitlines()[-3:]:
            lines.append(f"{stage}: {line[:300]}")
    return lines[-limit:]


def coding_report(environ: Mapping[str, str], *, gvisor_ready: bool) -> dict[str, Any]:
    """Whether coding sessions (spec 016) can start here, and why not, in fixed words.

    Coding sessions run only under gVisor: a host that cannot run it has no coding sessions,
    whatever else is configured. Each environment root is checked as the service checks it.
    """
    try:
        coding_settings_from_env(environ)
        declared = parse_environments(environ)
    except CodingConfigError as error:
        return {"ready": False, "reason": str(error), "environments": {}}
    environments = {}
    for name, environment in sorted(declared.items()):
        checked, refusal = check_environment(environment)
        environments[name] = "ready" if checked is not None else refusal
    usable = [name for name, state in environments.items() if state == "ready"]
    if not gvisor_ready:
        reason = (
            "coding sessions run only under gVisor, which is not ready on this host "
            "(see the runtime above)"
        )
    elif not usable:
        reason = "no coding environment is usable"
    else:
        reason = None
    return {"ready": reason is None, "reason": reason, "environments": environments}


def collect(
    environ: Mapping[str, str] | None = None, *, boundary: bool = False
) -> dict[str, Any]:
    environ = os.environ if environ is None else environ
    report: dict[str, Any] = {"host": host_facts()}
    if boundary and report["host"]["in_container"]:
        report["boundary"] = boundary_report(environ)
    if legacy_switch_set(environ):
        report["notes"] = [
            "DISABLE_FIREJAIL=true no longer chooses anything; SANDBOX_RUNTIME chooses the "
            "runtime of generated code and of the computer shell."
        ]
    try:
        name, source = resolve_runtime_name(environ)
        runtime = create_runtime(environ)
    except IsolationError as error:
        report.update(ready=False, error=str(error))
        return report
    report["runtime"] = {
        "name": name,
        "chosen_by": source,
        "isolating": runtime.isolating,
        "tenant_isolated": runtime.tenant_isolated,
        "host_isolated": runtime.host_isolated,
        "unsafe": is_unsafe(runtime),
    }
    report["limits"] = {
        "configured": runtime.limits.describe(),
        "enforced_by_runtime": ENFORCEMENT.get(name, {}),
        "not_enforceable": unenforced_limits(runtime),
        "always_enforced_by_the_service": ["wall_seconds", "output_bytes"],
    }
    try:
        report["preflight"] = runtime.preflight()
        report["ready"] = True
    except IsolationError as error:
        report["preflight"] = {"error": str(error)}
        report["ready"] = False
    report["coding"] = coding_report(
        environ,
        gvisor_ready=bool(
            report["ready"] and runtime.tenant_isolated and runtime.host_isolated
        ),
    )
    debug_log = (environ.get("SANDBOX_GVISOR_DEBUG_LOG") or "").strip()
    if name == "gvisor" and debug_log:
        report["runsc_log"] = {
            "directory": debug_log,
            "lines": debug_excerpt(debug_log) if not report["ready"] else [],
        }
    return report


def render(report: Mapping[str, Any]) -> str:
    lines = []
    for note in report.get("notes", []):
        lines.append(f"note: {note}")
    if "error" in report:
        lines.append(f"configuration error: {report['error']}")
        return "\n".join(lines + _boundary_lines(report))
    runtime = report["runtime"]
    lines.append(
        f"runtime: {runtime['name']} (chosen by {runtime['chosen_by']}); "
        f"isolating={runtime['isolating']}, "
        f"tenant_isolated={runtime['tenant_isolated']}, "
        f"host_isolated={runtime['host_isolated']}"
    )
    if runtime["unsafe"]:
        lines.append(
            "UNSAFE: this runtime does not separate tenants or hide the host; it is "
            f"allowed only because {UNSAFE_ACKNOWLEDGEMENT_VARIABLE} is set. Local "
            "development only."
        )
    lines.append("ready: " + ("yes" if report["ready"] else "NO"))
    for key, value in report["preflight"].items():
        lines.append(f"  {key}: {value}")
    if "runsc_log" in report:
        log = report["runsc_log"]
        lines.append(f"runsc logs (all of them are in {log['directory']}):")
        for line in log["lines"]:
            lines.append(f"  {line}")
    if runtime["name"] == "gvisor" and not report["ready"]:
        for hint in hints(report["host"]):
            lines.append(f"  hint: {hint}")
        if "runsc_log" not in report:
            lines.append(
                "  hint: run it again with --debug to see runsc's own error lines."
            )
    coding = report.get("coding")
    if coding is not None:
        state = "ready" if coding["ready"] else f"unavailable: {coding['reason']}"
        lines.append(f"coding sessions: {state}")
        for name, environment in coding["environments"].items():
            lines.append(f"  environment {name}: {environment}")
    limits = report["limits"]
    lines.append("limits:")
    for key, value in limits["configured"].items():
        how = limits["enforced_by_runtime"].get(key)
        if how is None and key in limits["always_enforced_by_the_service"]:
            how = "execution service"
        if value is None:
            lines.append(f"  {key}: none")
        else:
            lines.append(f"  {key}: {value} ({how or 'not enforced by this runtime'})")
    if limits["not_enforceable"]:
        lines.append("  NOT ENFORCED: " + ", ".join(limits["not_enforceable"]))
    lines.extend(_boundary_lines(report))
    lines.append("host:")
    for key, value in report["host"].items():
        lines.append(f"  {key}: {value}")
    return "\n".join(lines)


def _boundary_lines(report: Mapping[str, Any]) -> list[str]:
    boundary = report.get("boundary")
    if boundary is None:
        return []
    lines = ["container boundary (names only):"]
    for key, names in boundary.items():
        lines.append(f"  {key.replace('_', ' ')}: {', '.join(names) or 'none'}")
    if any(boundary.values()):
        lines.append(
            "  CHECK: this container sees or reaches more than the sandbox service needs "
            "(specs/013-execution-sandbox/migration-plan.md, section 9)."
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument(
        "--runtime",
        choices=RUNTIME_NAMES,
        help="check this runtime instead of the configured one",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="keep runsc's own logs of the self-test and print their error lines",
    )
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    if args.runtime:
        environ["SANDBOX_RUNTIME"] = args.runtime
    if args.debug and not environ.get("SANDBOX_GVISOR_DEBUG_LOG"):
        environ["SANDBOX_GVISOR_DEBUG_LOG"] = tempfile.mkdtemp(prefix="runsc-debug-")
    report = collect(environ, boundary=True)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if report.get("ready") else 1


if __name__ == "__main__":
    sys.exit(main())
