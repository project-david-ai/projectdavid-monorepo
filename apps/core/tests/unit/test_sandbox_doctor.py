"""The isolation doctor and the startup warnings built on the runtime flags.

An operator runs the doctor before an upgrade and whenever executions are
refused, so its answer has to agree with what the service itself will decide at
startup.
"""

import json
import logging

import pytest
from sandbox.cli.doctor import collect, main, render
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
