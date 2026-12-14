"""Report what the selected isolation runtime can and cannot do on this host.

    python -m sandbox.cli.doctor [--json] [--runtime gvisor]

Run it in the sandbox container (or on a candidate host) before switching
``SANDBOX_RUNTIME``. It never changes anything except starting one throwaway
sandbox for the runtime's self-test. Exit status 0 means the runtime is ready.

An operator tool: the failures it reports (including the text of a rejected
launch) go to the terminal of the person who runs it, so it lives under ``cli``.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any, Mapping

from sandbox.services.isolation.policy import IsolationError
from sandbox.services.isolation.selection import (
    ENFORCEMENT,
    RUNTIME_NAMES,
    create_runtime,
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
        "kvm_device": os.path.exists("/dev/kvm"),
        "cgroup_v2": os.path.exists("/sys/fs/cgroup/cgroup.controllers"),
    }


def collect(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    environ = os.environ if environ is None else environ
    report: dict[str, Any] = {"host": host_facts()}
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
    return report


def render(report: Mapping[str, Any]) -> str:
    lines = []
    if "error" in report:
        return f"configuration error: {report['error']}"
    runtime = report["runtime"]
    lines.append(
        f"runtime: {runtime['name']} (chosen by {runtime['chosen_by']}); "
        f"isolating={runtime['isolating']}, "
        f"tenant_isolated={runtime['tenant_isolated']}, "
        f"host_isolated={runtime['host_isolated']}"
    )
    lines.append("ready: " + ("yes" if report["ready"] else "NO"))
    for key, value in report["preflight"].items():
        lines.append(f"  {key}: {value}")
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
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    if args.runtime:
        environ["SANDBOX_RUNTIME"] = args.runtime
    report = collect(environ)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if report.get("ready") else 1


if __name__ == "__main__":
    sys.exit(main())
