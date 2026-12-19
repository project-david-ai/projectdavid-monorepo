"""Report what the selected isolation runtime can and cannot do on this host.

    python -m sandbox.cli.doctor [--json] [--debug] [--runtime gvisor]

Run it in the sandbox container (or on a candidate host) before an upgrade and
whenever executions are refused: gVisor is the default runtime, and a host that
cannot run it refuses every execution instead of running code without a sandbox.
It never changes anything except starting one throwaway sandbox for the runtime's
self-test. Exit status 0 means the runtime is ready. ``--runtime none`` or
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
import sys
import tempfile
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


def collect(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    environ = os.environ if environ is None else environ
    report: dict[str, Any] = {"host": host_facts()}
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
        return "\n".join(lines)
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
    lines.append("host:")
    for key, value in report["host"].items():
        lines.append(f"  {key}: {value}")
    return "\n".join(lines)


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
    report = collect(environ)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if report.get("ready") else 1


if __name__ == "__main__":
    sys.exit(main())
