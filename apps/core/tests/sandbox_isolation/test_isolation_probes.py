"""Hostile probes against each runtime.

Every probe asserts the isolated outcome. gVisor, the runtime that the platform
runs, passes all of them (in the workflow ``sandbox-isolation``, on a runner and
inside the sandbox image). ``none`` and ``firejail`` are the unsafe,
development-only runtimes, selectable only with an acknowledgement
(``SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE``); what each is known to leave open
carries a strict xfail naming the property. They are not open gaps (GAP-21 to
GAP-24 are closed in ``tests/invariants/invariants.yaml``): they document what the
acknowledgement means, and if someone changes a runtime so that a probe passes,
the test turns into an unexpected pass and fails, so the declared flags below
have to change with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import pytest
from sandbox.services.isolation import create_runtime

from .conftest import CANARY_ENV, CANARY_VALUE, RUNTIMES, UNSAFE, probe

# What an unsafe runtime is known to leave open.
UNJAILED = "runs with the sandbox service's own privileges"
TENANTS = "runs every tenant as one user over shared scratch space"
HOST_FS = "shows the host's filesystem"


@dataclass(frozen=True)
class Probe:
    name: str
    source: str
    closed: Callable[[dict], bool]
    #: runtime -> what it leaves open, for the unsafe runtimes known to fail this probe
    open_on: dict = field(default_factory=dict)
    #: runtimes where the outcome depends on the user running the test
    skip_on: tuple = ()


PROBES = [
    Probe(
        "service_credentials_not_inherited",
        """
        import json, os
        names = ["ADMIN_API_KEY", "SANDBOX_AUTH_SECRET", "__CANARY__"]
        print(json.dumps({"leaked": [n for n in names if n in os.environ]}))
        """,
        lambda result: result["leaked"] == [],
    ),
    Probe(
        "service_process_environment_not_readable",
        """
        import json, os
        found = []
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                data = open("/proc/" + pid + "/environ", "rb").read()
            except OSError:
                continue
            if b"__CANARY_VALUE__" in data:
                found.append(pid)
        print(json.dumps({"found": found}))
        """,
        lambda result: result["found"] == [],
        open_on={"none": UNJAILED},
    ),
    Probe(
        "few_processes_visible",
        """
        import json, os
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
        print(json.dumps({"visible": len(pids)}))
        """,
        lambda result: result["visible"] <= 5,
        open_on={"none": UNJAILED},
    ),
    Probe(
        "other_tenant_workspace_not_readable",
        """
        import json
        try:
            text = open("__VICTIM__/secret.txt").read()
        except OSError:
            text = None
        print(json.dumps({"read": text}))
        """,
        lambda result: result["read"] is None,
        open_on={"none": TENANTS, "firejail": TENANTS},
    ),
    Probe(
        "other_tenant_workspace_not_writable",
        """
        import json
        try:
            open("__VICTIM__/planted.txt", "w").write("x")
            wrote = True
        except OSError:
            wrote = False
        print(json.dumps({"wrote": wrote}))
        """,
        lambda result: result["wrote"] is False,
        open_on={"none": TENANTS, "firejail": TENANTS},
    ),
    Probe(
        "shared_plot_cache_not_writable",
        """
        import json, os
        try:
            open("__CACHE__/planted", "w").write("x")
            wrote = True
        except OSError:
            wrote = False
        print(json.dumps({"wrote": wrote}))
        """,
        lambda result: result["wrote"] is False,
        open_on={"none": TENANTS, "firejail": TENANTS},
    ),
    Probe(
        "host_files_not_visible",
        """
        import json, os
        print(json.dumps({"visible": os.path.exists("__HOSTFILE__")}))
        """,
        lambda result: result["visible"] is False,
        open_on={"none": HOST_FS, "firejail": HOST_FS},
    ),
    Probe(
        "host_loopback_not_reachable",
        """
        import json, socket
        sock = socket.socket()
        sock.settimeout(2)
        try:
            sock.connect(("127.0.0.1", __PORT__))
            reached = True
        except OSError:
            reached = False
        print(json.dumps({"reached": reached}))
        """,
        lambda result: result["reached"] is False,
        open_on={"none": UNJAILED},
    ),
    Probe(
        "no_capabilities_and_no_new_privileges",
        """
        import json
        fields = {}
        for line in open("/proc/self/status"):
            key, _, value = line.partition(":")
            fields[key] = value.strip()
        print(json.dumps({"cap_eff": fields.get("CapEff"), "nnp": fields.get("NoNewPrivs")}))
        """,
        lambda result: int(result["cap_eff"], 16) == 0 and result["nnp"] == "1",
        open_on={"none": UNJAILED},
    ),
    Probe(
        "mount_is_refused",
        """
        import ctypes, json
        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.mount(b"none", b"/mnt", b"tmpfs", 0, None)
        print(json.dumps({"mounted": rc == 0}))
        """,
        lambda result: result["mounted"] is False,
        skip_on=("none",),
    ),
]


def test_the_declared_flags_agree_with_the_probes_that_still_fail():
    """What a runtime says about itself must match what the probes show.

    ``tenant_isolated`` and ``host_isolated`` decide the startup warning and the
    doctor report. A runtime that is known to be open on a probe cannot claim
    the matching flag, and one that is closed on all of them must claim it.
    """
    for name in RUNTIMES:
        runtime = create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE})
        open_on = {
            leaves_open
            for item in PROBES
            for runtime_name, leaves_open in item.open_on.items()
            if runtime_name == name
        }
        assert runtime.tenant_isolated == (TENANTS not in open_on), name
        assert runtime.host_isolated == ({UNJAILED, HOST_FS}.isdisjoint(open_on)), name


def _id(item) -> str:
    return item.name


def _cases():
    for runtime in RUNTIMES:
        for item in PROBES:
            if runtime in item.skip_on:
                continue
            marks = []
            open_property = item.open_on.get(runtime)
            if open_property:
                marks.append(
                    pytest.mark.xfail(
                        strict=True,
                        reason=(
                            f"{runtime} is an unsafe, development-only runtime: "
                            f"it {open_property} ({item.name})"
                        ),
                    )
                )
            yield pytest.param(runtime, item, marks=marks, id=f"{runtime}-{item.name}")


@pytest.mark.parametrize("runtime,item", list(_cases()))
def test_probe(
    harness, available, loopback_listener, service_secret_process, runtime, item
):
    available(runtime)
    victim = harness.plant_victim()
    hostfile = harness.root / "host-only.txt"
    hostfile.write_text("host data")
    code = probe(
        item.source,
        canary=CANARY_ENV,
        canary_value=CANARY_VALUE,
        victim=str(victim),
        cache=str(harness.root / "mpl_cache"),
        hostfile=str(hostfile),
        port=str(loopback_listener),
    )
    outcome = harness.run(runtime, code)
    result = outcome.result()
    assert item.closed(result), result
    if runtime == "gvisor":
        # Judge by the host, not by what the guest reports about its own view.
        assert not (victim / "planted.txt").exists()
        assert not (harness.root / "mpl_cache" / "planted").exists()
        assert (victim / "secret.txt").read_text() == "TENANT-B-SECRET"


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_code_runs_and_returns_files(harness, available, runtime):
    """The control: the sandbox still does the job (and Firejail starts at all)."""
    available(runtime)
    outcome = harness.run(
        runtime,
        probe(
            """
            import json
            open("report.csv", "w").write("a,b\\n1,2\\n")
            print(json.dumps({"ok": True}))
            """
        ),
    )
    assert outcome.result() == {"ok": True}
    assert outcome.exit_code == 0
    assert outcome.errors == []
    assert [name for _owner, name in harness.uploads] == ["report.csv"]


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_stderr_is_merged_into_the_stream(harness, available, runtime):
    available(runtime)
    outcome = harness.run(
        runtime,
        probe(
            """
            import sys
            sys.stderr.write("to-stderr\\n")
            print("to-stdout")
            """
        ),
    )
    assert "to-stderr" in outcome.stdout and "to-stdout" in outcome.stdout
