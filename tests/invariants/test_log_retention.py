"""What the platform logs and traces goes after a stated time (INV-ARC-15), and what proves the
execution ledger, which is no log, is kept as long as the ledger (INV-LED-05).

The limits of a host that the release workflow deploys to are put there by the deployment itself
(``tools/deploy/core-production.py``); those of a shipped stack stand in its compose file.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import stat
import subprocess
import time

import pytest
from invariant_support import every_compose_document

DEPLOYMENT = "tools/deploy/core-production.py"
DAY = 86400


@pytest.fixture
def deployment(code_root, monkeypatch):
    """The deployment's program, with the commands that it would run on the host noted instead."""
    spec = importlib.util.spec_from_file_location("core_production", code_root / DEPLOYMENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.commands = []
    monkeypatch.setattr(module, "run", lambda *command, **_: module.commands.append(command))
    return module


@pytest.mark.invariant("INV-ARC-15")
def test_a_deployed_host_lets_go_of_a_log_after_thirty_days(deployment, tmp_path):
    deployment.limit_logs(tmp_path)

    # A container writes one file, and Docker limits it by its size alone. Rotated every week, the
    # oldest line stands in the last of the files that are kept.
    rotation = (tmp_path / "etc/logrotate.d/projectdavid-containers").read_text()
    assert "/var/lib/docker/containers/*/*-json.log {" in rotation
    settings = [line.split() for line in rotation.partition("{")[2].splitlines() if line.strip()]
    assert ["weekly"] in settings and ["copytruncate"] in settings
    kept = {name: int(rest[0]) for name, *rest in settings if rest}
    assert 7 * (kept["rotate"] + 1) <= 30 and kept["maxage"] <= 30

    journal = (tmp_path / "etc/systemd/journald.conf.d/projectdavid.conf").read_text()
    assert "MaxRetentionSec=30day" in journal.splitlines()
    # A file of the journal goes as a whole, so none may span more than a day.
    assert "MaxFileSec=1day" in journal.splitlines()

    # The daily program itself, on files of this test: a rotated one covers a week.
    daily = tmp_path / "etc/cron.daily/projectdavid-logs"
    assert stat.S_IMODE(daily.stat().st_mode) == 0o755
    logs = tmp_path / "log"
    logs.mkdir()
    ages = {"syslog": 40, "syslog.1": 21, "syslog.3.gz": 24, "auth.log.4": 31, "kern.log.2.gz": 23}
    for name, days in ages.items():
        (logs / name).write_text("a line")
        os.utime(logs / name, (time.time() - days * DAY - 60,) * 2)
    script = daily.read_text()
    assert " /var/log " in script
    subprocess.run(["sh", "-c", script.replace("/var/log", str(logs))], check=True)
    # The file that is being written stays, whatever its date says.
    assert {path.name for path in logs.iterdir()} == {"syslog", "syslog.1"}


@pytest.mark.invariant("INV-ARC-15")
def test_a_limit_is_set_once_and_fails_no_release(deployment, tmp_path, monkeypatch, capsys):
    deployment.limit_logs(tmp_path)
    assert ("systemctl", "restart", "systemd-journald") in deployment.commands
    deployment.commands.clear()
    deployment.limit_logs(tmp_path)
    assert deployment.commands == [] and "in place" in capsys.readouterr().out

    def refuses(*command, **_):
        raise RuntimeError(f"{command[0]} failed")

    monkeypatch.setattr(deployment, "run", refuses)
    elsewhere = tmp_path / "another"
    deployment.limit_logs(elsewhere)
    assert "not all in place: logrotate failed" in capsys.readouterr().out
    # One file that logrotate cannot read stops every rotation of the host.
    assert not (elsewhere / "etc/logrotate.d/projectdavid-containers").exists()


@pytest.mark.invariant("INV-ARC-15")
def test_every_deployment_that_is_live_looks_at_the_limits(code_root):
    program = ast.parse((code_root / DEPLOYMENT).read_text("utf-8"))
    deploy = next(
        node for node in program.body if isinstance(node, ast.FunctionDef) and node.name == "deploy"
    )
    # At the level of the function itself: whatever images it replaced, and only once it is live.
    steps = [ast.unparse(step) for step in deploy.body]
    live = next(place for place, step in enumerate(steps) if "readiness passed" in step)
    assert "limit_logs()" in steps[live + 1 :]


@pytest.mark.invariant("INV-ARC-15")
def test_every_shipped_stack_forgets_a_trace_after_three_days(code_root):
    checked = set()
    for relative, document in every_compose_document(code_root).items():
        for service in (document.get("services") or {}).values():
            if "jaeger" not in str((service or {}).get("image", "")):
                continue
            settings = dict(item.split("=", 1) for item in service["environment"])
            # In its memory, the default, it keeps every trace for as long as it runs.
            assert settings.get("SPAN_STORAGE_TYPE") == "badger", relative
            hours = re.fullmatch(r"(\d+)h", settings.get("BADGER_SPAN_STORE_TTL", ""))
            assert hours and int(hours.group(1)) <= 72, relative
            checked.add(relative)
    assert len(checked) >= 3, checked


@pytest.mark.invariant("INV-LED-05")
def test_every_shipped_stack_keeps_the_ledgers_anchors_in_a_volume(code_root):
    """Where the API's container runs the ledger's programs, what they publish outlives it."""
    checked = set()
    for relative, document in every_compose_document(code_root).items():
        api = (document.get("services") or {}).get("api")
        if not api or not {"image", "build"} & set(api) or "command" in api:
            continue  # it adds to another stack's API, or runs the API without those programs
        sink = [
            item.partition("=")[2]
            for item in api["environment"]
            if item.startswith("LEDGER_ANCHOR_SINK=")
        ]
        assert sink == ["${LEDGER_ANCHOR_SINK:-dir:/app/ledger_anchors}"], relative
        assert "ledger_anchors:/app/ledger_anchors" in api["volumes"], relative
        assert "ledger_anchors" in document["volumes"], relative
        checked.add(relative)
    assert len(checked) >= 3, checked


@pytest.mark.invariant("INV-LED-05")
def test_a_stack_that_was_there_before_gets_the_volume_too(code_root, tmp_path):
    from projectdavid_platform.runtime_reconcile import load_compose, reconcile_compose

    shipped = (
        code_root / "packages/platform/projectdavid_platform/docker-compose.yml"
    ).read_text("utf-8")
    local, overlay = tmp_path / "docker-compose.yml", tmp_path / "overlay.yml"
    local.write_text("\n".join(l for l in shipped.splitlines() if "ledger_anchors" not in l))
    assert reconcile_compose(packaged_compose=shipped, local_compose=local, overlay_path=overlay)
    added = load_compose(overlay.read_text())
    assert added["services"]["api"] == {
        "environment": ["LEDGER_ANCHOR_SINK=${LEDGER_ANCHOR_SINK:-dir:/app/ledger_anchors}"],
        "volumes": ["ledger_anchors:/app/ledger_anchors"],
    }
    assert "ledger_anchors" in added["volumes"]
