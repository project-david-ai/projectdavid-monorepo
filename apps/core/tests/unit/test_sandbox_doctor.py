"""The isolation doctor and the startup warnings built on the runtime flags.

An operator runs the doctor before an upgrade and whenever executions are
refused, so its answer has to agree with what the service itself will decide at
startup.
"""

import json
import logging
import tempfile

import pytest
from sandbox.cli.doctor import (
    _boundary_lines,
    boundary_report,
    collect,
    debug_excerpt,
    hints,
    main,
    render,
)
from sandbox.services.isolation import (
    HARDENED_LIMITS,
    UNSAFE_ACKNOWLEDGEMENT,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    create_runtime,
    selection,
)

UNSAFE = {UNSAFE_ACKNOWLEDGEMENT_VARIABLE: UNSAFE_ACKNOWLEDGEMENT}


@pytest.fixture(autouse=True)
def fresh_status():
    selection.reset_status()
    yield
    selection.reset_status()


def test_flags_say_which_runtime_separates_tenants_and_hides_the_host():
    flags = {
        name: (
            runtime.isolating,
            runtime.tenant_isolated,
            runtime.host_isolated,
        )
        for name in ("none", "firejail", "gvisor")
        for runtime in [create_runtime({"SANDBOX_RUNTIME": name, **UNSAFE})]
    }
    assert flags == {
        "none": (False, False, False),
        "firejail": (True, False, False),
        "gvisor": (True, True, True),
    }


def test_the_doctor_reports_the_runtime_the_service_would_pick():
    report = collect({"SANDBOX_RUNTIME": "none", **UNSAFE})
    assert report["ready"] is True
    assert report["runtime"]["name"] == "none"
    assert report["runtime"]["chosen_by"] == "SANDBOX_RUNTIME"
    assert report["runtime"]["isolating"] is False
    assert report["runtime"]["tenant_isolated"] is False
    assert report["runtime"]["host_isolated"] is False
    assert report["runtime"]["unsafe"] is True
    assert "UNSAFE" in render(report)
    # Every runtime starts from the hardened limits, the unsafe ones included.
    assert report["limits"]["configured"] == HARDENED_LIMITS.describe()


def test_the_doctor_reports_gvisor_as_the_default_and_the_retired_switch(tmp_path):
    report = collect(
        {
            "DISABLE_FIREJAIL": "true",
            "SANDBOX_GVISOR_RUNSC": str(tmp_path / "no-such-runsc"),
            "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
        }
    )
    assert report["runtime"]["name"] == "gvisor"
    assert report["runtime"]["chosen_by"] == "default"
    assert report["runtime"]["unsafe"] is False
    assert any("DISABLE_FIREJAIL" in note for note in report["notes"])
    assert "note: DISABLE_FIREJAIL=true no longer" in render(report)
    assert report["ready"] is False, "no runsc here, and the doctor says so"


def test_the_doctor_reports_a_bad_configuration_instead_of_raising():
    report = collect({"SANDBOX_RUNTIME": "kata"})
    assert report["ready"] is False
    assert "SANDBOX_RUNTIME must be one of" in report["error"]
    assert render(report).startswith("configuration error")
    report = collect(
        {"SANDBOX_RUNTIME": "none", "SANDBOX_LIMIT_MEMORY_MB": "lots", **UNSAFE}
    )
    assert report["ready"] is False and "SANDBOX_LIMIT_MEMORY_MB" in report["error"]


@pytest.mark.parametrize("name", ["none", "firejail"])
def test_the_doctor_refuses_an_unsafe_runtime_and_says_what_to_set(name):
    report = collect({"SANDBOX_RUNTIME": name})
    assert report["ready"] is False
    assert UNSAFE_ACKNOWLEDGEMENT_VARIABLE in report["error"]
    assert "configuration error" in render(report)


def test_the_doctor_says_when_a_runtime_cannot_start(tmp_path):
    report = collect(
        {
            "SANDBOX_RUNTIME": "gvisor",
            "SANDBOX_GVISOR_RUNSC": str(tmp_path / "no-such-runsc"),
            "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
        }
    )
    assert report["ready"] is False
    assert "error" in report["preflight"]
    assert "ready: NO" in render(report)


def test_the_excerpt_of_runsc_logs_keeps_the_error_lines_and_names_the_stage(tmp_path):
    (tmp_path / "runsc.log.20261214-000000.1.boot.txt").write_text(
        "I1214 00:00:00.000000       1 boot.go:1] starting\n"
        "E1214 00:00:00.000001       1 boot.go:2] mount: operation not permitted\n"
        "D1214 00:00:00.000002       1 boot.go:3] noise\n"
    )
    (tmp_path / "runsc.log.20261214-000000.2.gofer.txt").write_text(
        "I1214 00:00:00.000000       2 g.go:1] one\n"
        "I1214 00:00:00.000001       2 g.go:2] two\n"
        "I1214 00:00:00.000002       2 g.go:3] three\n"
        "I1214 00:00:00.000003       2 g.go:4] four\n"
    )
    (tmp_path / "runsc.log.20261214-000000.3.run.txt").write_text(
        "W1214 00:00:00.000000       3 util.go:107] FATAL ERROR: running container: x\n"
        "W1214 00:00:00.000001       3 other.go:1] a warning that is only noise\n"
    )
    (tmp_path / "runsc.log.20261214-000001.4.delete.txt").write_text(
        "W1214 00:00:01.000000       4 delete.go:97] could not find: failed to open\n"
    )
    lines = debug_excerpt(str(tmp_path))
    assert lines == [
        "boot: E1214 00:00:00.000001       1 boot.go:2] mount: operation not permitted",
        "gofer: I1214 00:00:00.000001       2 g.go:2] two",
        "gofer: I1214 00:00:00.000002       2 g.go:3] three",
        "gofer: I1214 00:00:00.000003       2 g.go:4] four",
        "run: W1214 00:00:00.000000       3 util.go:107] FATAL ERROR: running container: x",
    ]
    assert debug_excerpt(str(tmp_path / "missing")) == []
    assert len(debug_excerpt(str(tmp_path), limit=2)) == 2


def test_debug_asks_runsc_for_its_logs_and_prints_the_error_lines(
    tmp_path, monkeypatch, capsys
):
    fake = tmp_path / "runsc"
    fake.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "runsc version fake"; exit 0; fi\n'
        'for arg in "$@"; do case "$arg" in --debug-log=*) dir="${arg#--debug-log=}";; esac; done\n'
        '[ -n "$dir" ] && echo "E1214 00:00:00.000000 1 boot.go:1] mount denied" '
        '> "${dir}runsc.log.x.1.boot.txt"\n'
        'echo "the sandbox exited before the container started" >&2\n'
        "exit 1\n"
    )
    fake.chmod(0o755)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("SANDBOX_GVISOR_RUNSC", str(fake))
    monkeypatch.setenv("SANDBOX_GVISOR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("SANDBOX_RUNTIME", raising=False)
    monkeypatch.delenv("SANDBOX_GVISOR_DEBUG_LOG", raising=False)
    assert main([]) == 1
    plain = capsys.readouterr().out
    assert "the sandbox exited before the container started" in plain
    assert "run it again with --debug" in plain and "runsc logs" not in plain
    assert main(["--debug"]) == 1
    text = capsys.readouterr().out
    assert "runsc logs (all of them are in " in text
    assert "boot: E1214 00:00:00.000000 1 boot.go:1] mount denied" in text
    # The settings of the host that runs this test may add hints of their own.
    assert "hint: run it again with --debug" not in text
    assert main(["--debug", "--json"]) == 1
    log = json.loads(capsys.readouterr().out)["runsc_log"]
    assert log["directory"].startswith(str(tmp_path / "runsc-debug-"))
    assert any("mount denied" in line for line in log["lines"])


def test_the_doctor_names_the_container_and_host_settings_that_stop_gvisor():
    stopped = {
        "security_label": "docker-default (enforce)",
        "seccomp": "2",
        "apparmor_restricts_userns": "1",
    }
    found = hints(stopped)
    assert len(found) == 3
    assert "apparmor:unconfined" in found[0] and "mounts" in found[0]
    assert "seccomp:unconfined" in found[1]
    assert "kernel.apparmor_restrict_unprivileged_userns" in found[2]
    # Nothing to say about a container that is already as the compose file makes it.
    assert (
        hints(
            {
                "security_label": "unconfined",
                "seccomp": "0",
                "apparmor_restricts_userns": "0",
            }
        )
        == []
    )
    assert hints({"security_label": None, "seccomp": None}) == []


def test_the_hints_are_part_of_a_report_that_says_gvisor_is_not_ready(tmp_path):
    report = collect(
        {
            "SANDBOX_GVISOR_RUNSC": str(tmp_path / "no-such-runsc"),
            "SANDBOX_GVISOR_STATE_DIR": str(tmp_path / "state"),
        }
    )
    assert report["ready"] is False
    report["host"] = {**report["host"], "security_label": "docker-default (enforce)"}
    text = render(report)
    assert "  hint: the container runs under Docker's default AppArmor profile" in text
    assert "  hint: run it again with --debug" in text
    # A runtime that is ready says nothing of the kind.
    ready = collect({"SANDBOX_RUNTIME": "none", **UNSAFE})
    ready["host"] = {**ready["host"], "security_label": "docker-default (enforce)"}
    assert "hint:" not in render(ready)


def test_the_doctor_names_limits_that_nothing_enforces():
    report = collect({"SANDBOX_RUNTIME": "none", **UNSAFE})
    assert report["limits"]["not_enforceable"] == [
        "cpu_seconds",
        "file_size_bytes",
        "open_files",
        "processes",
        "tmp_bytes",
    ]
    text = render(report)
    assert (
        "NOT ENFORCED: cpu_seconds, file_size_bytes, open_files, processes, tmp_bytes"
        in text
    )
    assert "host watchdog" in text
    assert "wall_seconds: 300 (execution service)" in text


def test_the_doctor_prints_json_and_sets_the_exit_status(monkeypatch, capsys):
    monkeypatch.setenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE, UNSAFE_ACKNOWLEDGEMENT)
    monkeypatch.setenv("SANDBOX_RUNTIME", "none")
    assert main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["runtime"]["name"] == "none"
    monkeypatch.setenv("SANDBOX_RUNTIME", "nonsense")
    assert main([]) == 1
    assert "configuration error" in capsys.readouterr().out
    monkeypatch.delenv("SANDBOX_RUNTIME")
    assert main(["--runtime", "none"]) == 0
    monkeypatch.delenv(UNSAFE_ACKNOWLEDGEMENT_VARIABLE)
    assert main(["--runtime", "none"]) == 1
    assert UNSAFE_ACKNOWLEDGEMENT_VARIABLE in capsys.readouterr().out


def test_startup_warns_when_a_runtime_does_not_separate_tenants(caplog):
    with caplog.at_level(logging.WARNING):
        selection.startup_check({"SANDBOX_RUNTIME": "none", **UNSAFE})
    assert "UNSAFE SANDBOX" in caplog.text
    assert UNSAFE_ACKNOWLEDGEMENT_VARIABLE in caplog.text
    selection.reset_status()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        selection.startup_check(
            {"SANDBOX_RUNTIME": "none", "SANDBOX_LIMIT_PROCESSES": "9", **UNSAFE}
        )
    assert "cannot enforce:" in caplog.text and "processes" in caplog.text


def _network(tmp_path, ipv4: str, ipv6: str) -> str:
    (tmp_path / "net").mkdir()
    header = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
    (tmp_path / "net" / "route").write_text(header + ipv4)
    (tmp_path / "net" / "ipv6_route").write_text(ipv6)
    return str(tmp_path)


def _unknown(name, port):
    raise OSError("unknown")


OWN_NETWORK = "eth0 000012AC 00000000 0001 0 0 0 0000FFFF 0 0 0\n"
LINK_LOCAL = "fe800000000000000000000000000000 40 " + "0" * 32 + " 00 " + "0" * 32
LINK_LOCAL += " 00000100 00000001 00000000 00000001 eth0\n"
NO_DEFAULT = "0" * 32 + " 00 " + "0" * 32 + " 00 " + "0" * 32
NO_DEFAULT += " ffffffff 00000001 00000000 00200200 lo\n"


def test_the_doctor_finds_nothing_in_a_container_that_reaches_the_api_only(tmp_path):
    proc = _network(tmp_path, OWN_NETWORK, LINK_LOCAL + NO_DEFAULT)
    environ = {
        "SANDBOX_SERVICE_KEY": "0f" * 32,
        "SANDBOX_RUNTIME": "gvisor",
        "PATH": "/bin",
    }
    clean = {
        "settings_beyond_the_listed_ones": [],
        "services_that_resolve": [],
        "routes_beyond_its_network": [],
    }
    assert boundary_report(environ, resolve=_unknown, proc_root=proc) == clean
    # The platform's own key is reported, by the name it came under and never by value.
    for name in ("ADMIN_API_KEY", "SANDBOX_SERVICE_KEY"):
        held = dict(environ, **{name: "ad_secret"})
        found = boundary_report(held, resolve=_unknown, proc_root=proc)
        assert found == dict(clean, platform_api_key_held_as=[name])
        text = "\n".join(_boundary_lines({"boundary": found}))
        assert "CHECK:" in text and "ad_secret" not in text


def test_the_doctor_names_what_the_container_should_not_hold_or_reach(tmp_path):
    default4 = "eth0 00000000 010012AC 0003 0 0 0 00000000 0 0 0\n"
    default6 = "0" * 32 + " 00 " + "0" * 32 + " 00 " + "fd00" + "0" * 27 + "1"
    default6 += " 00000400 00000001 00000000 00000003 eth1\n"
    proc = _network(tmp_path, default4 + OWN_NETWORK, default6)

    def resolve(name, port):
        if name not in ("db", "redis"):
            raise OSError("unknown")

    found = boundary_report(
        {"DATABASE_URL": "mysql://user:password@db/x", "SANDBOX_RUNTIME": "gvisor"},
        resolve=resolve,
        proc_root=proc,
    )
    assert found == {
        "settings_beyond_the_listed_ones": ["DATABASE_URL"],
        "services_that_resolve": ["db", "redis"],
        "routes_beyond_its_network": ["eth0 (IPv4)", "eth1 (IPv6)"],
    }
    text = "\n".join(_boundary_lines({"boundary": found}))
    assert "DATABASE_URL" in text and "password" not in text and "CHECK:" in text
