"""``pdavid --nuke`` removes the stack and nothing else (spec 011 FR-010)."""

from __future__ import annotations

import pytest

from projectdavid_platform import start_orchestration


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
