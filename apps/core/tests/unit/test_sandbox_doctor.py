"""The isolation doctor and the startup warnings built on the runtime flags.

An operator runs the doctor before switching ``SANDBOX_RUNTIME``, so its
answer has to agree with what the service itself will decide at startup.
"""

import json
import logging

import pytest
from sandbox.services.isolation import create_runtime, selection
from sandbox.services.isolation.doctor import collect, main, render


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
        for runtime in [create_runtime({"SANDBOX_RUNTIME": name})]
    }
    assert flags == {
        "none": (False, False, False),
        "firejail": (True, False, False),
        "gvisor": (True, True, True),
    }


def test_the_doctor_reports_the_runtime_the_service_would_pick():
    report = collect({"DISABLE_FIREJAIL": "true"})
    assert report["ready"] is True
    assert report["runtime"]["name"] == "none"
    assert report["runtime"]["chosen_by"] == "DISABLE_FIREJAIL"
    assert report["runtime"]["isolating"] is False
    assert report["runtime"]["tenant_isolated"] is False
    assert report["runtime"]["host_isolated"] is False
    assert all(value is None for value in report["limits"]["configured"].values())


def test_the_doctor_reports_a_bad_configuration_instead_of_raising():
    report = collect({"SANDBOX_RUNTIME": "kata"})
    assert report["ready"] is False
    assert "SANDBOX_RUNTIME must be one of" in report["error"]
    assert render(report).startswith("configuration error")
    report = collect({"SANDBOX_RUNTIME": "none", "SANDBOX_LIMIT_MEMORY_MB": "lots"})
    assert report["ready"] is False and "SANDBOX_LIMIT_MEMORY_MB" in report["error"]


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
    report = collect(
        {
            "SANDBOX_RUNTIME": "none",
            "SANDBOX_LIMIT_PROCESSES": "8",
            "SANDBOX_LIMIT_MEMORY_MB": "64",
        }
    )
    assert report["limits"]["not_enforceable"] == ["processes"]
    text = render(report)
    assert "NOT ENFORCED: processes" in text
    assert "host watchdog" in text
    assert "wall_seconds: none" in text


def test_the_doctor_prints_json_and_sets_the_exit_status(monkeypatch, capsys):
    monkeypatch.setenv("SANDBOX_RUNTIME", "none")
    assert main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["runtime"]["name"] == "none"
    monkeypatch.setenv("SANDBOX_RUNTIME", "nonsense")
    assert main([]) == 1
    assert "configuration error" in capsys.readouterr().out
    monkeypatch.delenv("SANDBOX_RUNTIME")
    monkeypatch.setenv("DISABLE_FIREJAIL", "true")
    assert main(["--runtime", "none"]) == 0


def test_startup_warns_when_a_runtime_does_not_separate_tenants(caplog):
    with caplog.at_level(logging.WARNING):
        selection.startup_check({"SANDBOX_RUNTIME": "none"})
    assert "not isolation" in caplog.text
    selection.reset_status()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        selection.startup_check(
            {"SANDBOX_RUNTIME": "none", "SANDBOX_LIMIT_PROCESSES": "9"}
        )
    assert "cannot enforce: processes" in caplog.text
