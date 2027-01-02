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
from invariant_support import NOT_SHIPPED, every_compose_document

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
    # Docker itself keeps a second file of a container until the first one is full once more.
    ages = {
        **{"syslog": 40, "syslog.1": 21, "syslog.3.gz": 24, "auth.log.4": 31, "kern.log.2.gz": 23},
        **{"mail.log.2.gz": 24, "cron.log.2.gz": 24, "ufw.log.2.gz": 24, "wtmp.1": 45},
        **{"a1/a1-json.log": 40, "a1/a1-json.log.1": 23, "b2/b2-json.log.1": 21, "a1/hosts": 90},
        # The copies of the database that a deployment left.
        **{"deployment-1/database.sql.gz": 29, "deployment-2/database.sql.gz": 28},
        **{"deployment-1/state.json": 90},
    }
    for name, days in ages.items():
        (logs / name).parent.mkdir(parents=True, exist_ok=True)
        (logs / name).write_text("a line")
        os.utime(logs / name, (time.time() - days * DAY - 60,) * 2)
    script = daily.read_text()
    for place in ("/var/log", "/var/lib/docker/containers", str(deployment.STATE)):
        assert f"find {place} " in script
        script = script.replace(place, str(logs))
    subprocess.run(["sh", "-c", script], check=True)
    # A file that is being written stays, whatever its date says, and so does what is no log.
    left = {str(path.relative_to(logs)) for path in logs.rglob("*") if path.is_file()}
    assert left == {
        *("syslog", "syslog.1", "wtmp.1", "a1/a1-json.log", "b2/b2-json.log.1", "a1/hosts"),
        *("deployment-1/state.json", "deployment-2/database.sql.gz"),
    }


@pytest.mark.invariant("INV-ARC-15")
def test_a_limit_is_set_once_and_fails_no_release(deployment, tmp_path, capsys):
    deployment.limit_logs(tmp_path)
    assert ("systemctl", "restart", "systemd-journald") in deployment.commands
    deployment.commands.clear()
    deployment.limit_logs(tmp_path)
    assert deployment.commands == [] and "in place" in capsys.readouterr().out


@pytest.mark.invariant("INV-ARC-15")
@pytest.mark.parametrize("program", ["logrotate", "systemctl"])
@pytest.mark.parametrize("failure", [RuntimeError("it failed"), FileNotFoundError("no such program")])
def test_a_limit_that_did_not_take_effect_is_said_and_tried_again(
    deployment, tmp_path, monkeypatch, capsys, program, failure
):
    """One file that logrotate cannot read stops every rotation of the host, and one that is left
    without its program having taken it would look as if it were in place at every deployment."""
    limits = {
        "logrotate": "etc/logrotate.d/projectdavid-containers",
        "systemctl": "etc/systemd/journald.conf.d/projectdavid.conf",
    }

    def refuses(*command, **_):
        deployment.commands.append(command)
        if command[0] == program:
            raise failure

    noted = deployment.run
    monkeypatch.setattr(deployment, "run", refuses)
    deployment.limit_logs(tmp_path)
    assert f"not all in place: {limits[program]} ({failure})" in capsys.readouterr().out
    there = {name for name in limits if (tmp_path / limits[name]).exists()}
    assert there == limits.keys() - {program}
    assert (tmp_path / "etc/cron.daily/projectdavid-logs").exists()

    monkeypatch.setattr(deployment, "run", noted)
    deployment.commands.clear()
    deployment.limit_logs(tmp_path)
    assert [command[0] for command in deployment.commands] == [program]
    assert "not all in place" not in capsys.readouterr().out
    assert (tmp_path / limits[program]).exists()


@pytest.mark.invariant("INV-ARC-15")
def test_a_second_rule_for_the_same_logs_is_said_at_every_deployment(deployment, tmp_path, capsys):
    """Of two rules for one log logrotate takes the first, whatever that one keeps."""
    for name in ("etc/logrotate.conf", "etc/logrotate.d/docker-containers"):
        other = tmp_path / name
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_text("/var/lib/docker/containers/*/*.log {\n  monthly\n  rotate 12\n}\n")
        for _ in range(2):
            deployment.limit_logs(tmp_path)
            assert f"not all in place: {other} has a rule" in capsys.readouterr().out
        # A rule for another log, and a line that is none.
        other.write_text(
            "# /var/lib/docker/containers/*/*.log is limited elsewhere\n"
            "/var/log/dpkg.log {\n  monthly\n}\n"
        )
    # logrotate passes over a file of this name.
    (tmp_path / "etc/logrotate.d/docker.dpkg-old").write_text(
        "/var/lib/docker/containers/*/*.log {\n  monthly\n}\n"
    )
    deployment.limit_logs(tmp_path)
    assert "not all in place" not in capsys.readouterr().out
    # It reads a pattern as well.
    other.write_text("/var/lib/docker/*/*/*.log {\n  monthly\n}\n")
    deployment.limit_logs(tmp_path)
    assert f"not all in place: {other} has a rule" in capsys.readouterr().out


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
def test_every_shipped_stack_keeps_the_ledgers_anchors_in_a_volume(code_root, tmp_path, monkeypatch):
    """Where the API's container runs the ledger's programs, what they publish outlives it."""
    from src.api.entities_api.services import execution_ledger_integrity as ledger

    volume = ledger.ANCHOR_VOLUME
    checked = set()
    for relative, document in every_compose_document(code_root).items():
        api = (document.get("services") or {}).get("api")
        if not api or not {"image", "build"} & set(api) or "command" in api:
            continue  # it adds to another stack's API, or runs the API without those programs
        assert f"ledger_anchors:{volume}" in api["volumes"], relative
        assert "ledger_anchors" in document["volumes"], relative
        # An API of an earlier release does not know a directory as their place: told of one, it
        # would publish none at all. This one goes by the volume.
        assert not [item for item in api["environment"] if "LEDGER_ANCHOR_SINK" in item], relative
        checked.add(relative)
    assert len(checked) >= 3, checked

    monkeypatch.setattr(ledger, "ANCHOR_VOLUME", str(tmp_path))
    anchor = ledger.LedgerAnchor("epoch_1", 1, "a" * 64, 1_800_000_000)
    for unset in (None, "", " "):
        ledger.build_anchor_sink(unset).publish([anchor])
    (month,) = tmp_path.iterdir()
    assert month.read_text().count(ledger.ANCHOR_MARKER) == 3
    # Whoever asks for the log gets the log, and a stack without the volume has nothing else.
    assert isinstance(ledger.build_anchor_sink("log"), ledger.LogAnchorSink)
    monkeypatch.setattr(ledger, "ANCHOR_VOLUME", str(tmp_path / "not mounted"))
    assert isinstance(ledger.build_anchor_sink(None), ledger.LogAnchorSink)


@pytest.mark.invariant("INV-LED-05")
def test_no_image_of_core_holds_the_directory_of_the_anchors(code_root):
    """There it would stand for a volume that nobody mounted, and go with the container."""
    docker = code_root / "apps/core/docker"
    files = [path for path in docker.rglob("*") if path.is_file()]
    images = [path for path in files if not NOT_SHIPPED & set(path.relative_to(docker).parts)]
    assert images and not [p for p in images if "ledger_anchors" in p.read_text(errors="replace")]
    assert not (code_root / "apps/core/ledger_anchors").exists()


@pytest.mark.invariant("INV-LED-05")
def test_a_stack_that_was_there_before_gets_the_volume_too(code_root, tmp_path):
    from projectdavid_platform.runtime_reconcile import load_compose, reconcile_compose

    shipped = (
        code_root / "packages/platform/projectdavid_platform/docker-compose.yml"
    ).read_text("utf-8")
    local, overlay = tmp_path / "docker-compose.yml", tmp_path / "overlay.yml"
    local.write_text("\n".join(s for s in shipped.splitlines() if "ledger_anchors" not in s))
    assert reconcile_compose(packaged_compose=shipped, local_compose=local, overlay_path=overlay)
    added = load_compose(overlay.read_text())
    assert added["services"]["api"] == {"volumes": ["ledger_anchors:/app/ledger_anchors"]}
    assert "ledger_anchors" in added["volumes"]
