"""``pdavid --nuke`` removes the stack and nothing else (spec 011 FR-010), and
``pdavid worker --join`` runs the inference worker of the stack's release (FR-009)."""

from __future__ import annotations

import re

import pytest

from projectdavid_platform import start_orchestration
from projectdavid_platform.runtime_reconcile import load_compose


def packaged_compose() -> dict:
    compose = start_orchestration.importlib.resources.files("projectdavid_platform")
    return load_compose(
        compose.joinpath("docker-compose.yml").read_text(encoding="utf-8")
    )


@pytest.fixture
def nuke(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    instance = start_orchestration.Orchestrator.__new__(
        start_orchestration.Orchestrator
    )
    instance.log = start_orchestration.log
    instance.args = start_orchestration.SimpleNamespace(
        ollama=False, vllm=False, training=False, release_override=None
    )
    instance.base_compose = "/pkg/docker-compose.yml"
    instance.ollama_compose = "/pkg/docker-compose.ollama.yml"
    commands: list[list[str]] = []
    instance._run_command = lambda command, **kwargs: commands.append(command)

    def answer(reply):
        monkeypatch.setattr("builtins.input", lambda prompt="": reply)
        return instance, commands

    return answer


def test_nuke_removes_this_stacks_containers_volumes_and_images_only(nuke, tmp_path):
    instance, commands = nuke("confirm nuke")

    instance._handle_nuke()

    assert commands, "nothing was removed"
    for command in commands:
        assert command[:2] == ["docker", "compose"], command
        assert "prune" not in command and "system" not in command
        assert command[command.index("--project-directory") + 1] == str(tmp_path)
    down = commands[-1]
    assert {"/pkg/docker-compose.yml", "/pkg/docker-compose.ollama.yml"} <= set(down)
    assert down[down.index("down") :] == [
        "down",
        "--volumes",
        "--remove-orphans",
        "--rmi",
        "all",
    ]


@pytest.mark.parametrize("reply", ["", "yes", "confirm"])
def test_nuke_does_nothing_without_the_confirmation(nuke, reply):
    instance, commands = nuke(reply)

    with pytest.raises(SystemExit):
        instance._handle_nuke()

    assert commands == []


@pytest.mark.parametrize("pull", [False, True])
def test_a_joining_worker_runs_the_stacks_inference_image(monkeypatch, tmp_path, pull):
    worker = start_orchestration.WorkerNodeOrchestrator(
        head_ip="192.0.2.1",
        ray_port=10001,
        serve_port=8000,
        hf_cache_path=str(tmp_path / "hf"),
        shared_path=str(tmp_path / "shared"),
        pull=pull,
        verbose=False,
    )
    monkeypatch.setattr(start_orchestration.shutil, "which", lambda name: name)
    monkeypatch.setattr(worker, "_check_nvidia", lambda: True)
    monkeypatch.setattr(worker, "_verify_head_reachable", lambda: True)
    commands = []
    monkeypatch.setattr(worker, "_run_command", lambda cmd, **k: commands.append(cmd))

    worker.join()

    image = packaged_compose()["services"]["inference-worker"]["image"]
    assert re.search(r":\d+\.\d+", image), "the stack pins its release"
    assert commands[-1][:2] == ["docker", "run"] and commands[-1][-1] == image
    assert not [part for part in commands[-1] if "VERSION_MISMATCH" in part]
    if pull:
        assert commands[0] == ["docker", "pull", image]
