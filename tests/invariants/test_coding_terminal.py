"""The terminal of a coding session: its long outputs and its background commands, and what
every call says that it is for.

specs/016-coding-agent, contracts/coding-tools.md: INV-COD-45, INV-COD-46 and INV-COD-47. The
guest's own helper runs here with a real bash, by itself (``terminal``) or behind the sandbox
service with the stand-in runtime (``coding``), both of ``test_coding_agent``; the same is proven
under the real runtime by ``apps/core/tests/sandbox_isolation/test_coding_sessions.py``. What Core
makes of it runs through the real engine and Core's own admission (``_play``), over a double of the
sandbox service.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
from pathlib import Path

import pytest
from projectdavid.cli import code
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)
from projectdavid_orm import Action

from src.api.entities_api.services import (
    coding_approval,
    coding_condensation,
    coding_explore,
    coding_tool,
)

from test_coding_agent import (  # noqa: F401 - the fixtures are used by their names
    CodingSettings,
    _admission,
    _alive,
    _approve_play,
    _bundle,
    _coding_frames,
    _editor,
    _events,
    _left_running,
    _play,
    _result,
    _stored,
    _tool_messages,
    _tree,
    coding,
    helper,
    no_pause,
    sandbox,
    terminal,
)

SESSION_MODULE = pytest.importorskip("sandbox.services.coding.session")


def _numbers(first, last):
    return "".join(f"{number}\n" for number in range(first, last + 1))


def _named(result, what="the whole output"):
    """The file that the omission line of an answer names."""
    (path,) = re.findall(
        rf"\n\[\.\.\. [\d,]+ characters omitted; {what} is in (/\S+) \.\.\.\]\n",
        result["text"],
    )
    return Path(path)


def _holds(terminal, command, words):  # noqa: F811
    """Start a command that stops after ``words``, and leave it once an answer has them: on a
    slow machine the first call can return before the command has said anything."""
    answer = terminal(command, silence=0.3)
    for _again in range(30):
        if words in answer["text"]:
            break
        answer = terminal(silence=0.3)
    assert words in answer["text"] and answer["still_running"] is True
    return answer


def _files(terminal):  # noqa: F811
    directory = Path(terminal.shell.records.directory)
    return sorted(directory.iterdir()) if directory.exists() else []


# --- INV-COD-45: a long output is kept whole ------------------------------------------------------


@pytest.mark.invariant("INV-COD-45")
def test_an_output_that_an_answer_cannot_hold_is_whole_in_the_file_that_the_answer_names(
    terminal,  # noqa: F811
):
    assert terminal("seq 1 50")["truncated"] is False
    assert _files(terminal) == []  # an answer that holds everything names no file

    # in two parts, the second after the file was begun with the first
    begun = f"until [ -e {terminal.shell.records.directory}/1.txt ]; do sleep 0.02; done"
    result = terminal(f"seq 1 2500; {begun}; seq 2501 3000; (exit 4)", timeout=10)
    assert result["truncated"] is True and result["exit_code"] == 4
    path = _named(result)
    assert path.read_text() == _numbers(1, 3000)
    assert path.parent == Path(terminal.shell.config["tmp"]) / "pd-output"
    assert path.stat().st_mode & 0o777 == 0o600
    # what the model does with it: it looks for the line that it needs
    assert terminal(f"grep -n '^2718$' {path}")["text"].startswith("2718:2718\n")
    assert _files(terminal) == [path]


@pytest.mark.invariant("INV-COD-45")
def test_the_file_holds_a_command_from_its_first_character_whichever_answer_names_it(
    terminal,  # noqa: F811
):
    slow = _holds(terminal, f"seq 1 20; {terminal.held}; seq 21 3000", "20\n")
    assert slow["truncated"] is False
    terminal.go()
    last = terminal(timeout=10)
    assert last["text"].startswith("21\n") and last["exit_code"] == 0
    assert _named(last).read_text() == _numbers(1, 3000)

    # and when the command ended while there was no call, in a file of its own
    terminal.wait()
    _holds(terminal, f"seq 1 20; {terminal.held}; seq 21 2500", "20\n")
    terminal.go()
    terminal.pause()
    told = terminal("echo next")
    assert told["text"].startswith("[the command before this one has ended with exit ")
    assert "\nnext\n[exit code: 0] " in told["text"]
    assert _named(told).read_text() == _numbers(1, 2500) and _named(told) != _named(last)


@pytest.mark.invariant("INV-COD-45")
def test_the_files_are_bounded_each_and_together_and_the_oldest_makes_room(
    terminal,  # noqa: F811
):
    records = terminal.shell.records
    records.file_bytes, records.all_bytes = 1001, 2600
    paths = []
    for _turn in range(4):
        result = terminal("printf 'é%.0s' $(seq 1 2000)")
        path = _named(result, "the beginning of the output")
        # as many whole characters as fit
        assert path.read_bytes() == "é".encode() * 500
        paths.append(path)
        assert len(_files(terminal)) <= 2
    assert _files(terminal) == paths[-2:]

    # a file that is still written to keeps its place, and an output without a file says nothing
    records.all_bytes = 1500
    _holds(terminal, "seq 1 20; sleep 30", "20\n")
    (kept,) = _files(terminal)
    beside = terminal("seq 1 3000")
    assert re.search(r"\n\[\.\.\. [\d,]+ characters omitted \.\.\.\]\n", beside["text"])
    assert _files(terminal) == [kept] and kept.read_text() == _numbers(1, 20)


@pytest.mark.invariant("INV-COD-45")
def test_an_output_whose_file_cannot_be_written_is_shown_as_far_as_it_was(
    terminal, tmp_path  # noqa: F811
):
    (tmp_path / "pd-output").write_text("in the way")
    result = terminal("seq 1 3000")
    assert result["text"].startswith("1\n2\n") and result["exit_code"] == 0
    assert re.search(r"\n\[\.\.\. [\d,]+ characters omitted \.\.\.\]\n", result["text"])


@pytest.mark.invariant("INV-COD-45")
def test_the_editor_shows_what_is_kept_in_the_sessions_tmp_and_changes_nothing_there(
    tmp_path,
):
    editor, workspace = _editor(tmp_path)
    (tmp_path / "secret").write_text("outside\n")
    directory = tmp_path / "tmp" / "pd-output"
    directory.mkdir(parents=True)
    kept = directory / "1.txt"
    kept.write_text(_numbers(1, 3000))
    (directory / "link").symlink_to(tmp_path / "secret")

    def edit(command, path=kept, **more):
        return editor.run({"command": command, "path": str(path), **more})

    assert edit("view", view_range=[2000, 2001])["text"] == (
        "  2000\t2000\n  2001\t2001\n"
    )
    assert edit("view", directory)["text"] == f"{kept}\n{directory / 'link'}\n"
    for refused in (
        edit("view", directory / "link"),  # it leads out
        edit("view", tmp_path / "tmpfile"),  # it only begins with the same letters
        edit("create", directory / "2.txt", file_text="x"),
        edit("str_replace", old_str="2718\n", new_str="x\n"),
        edit("insert", insert_line=0, new_str="x"),
    ):
        assert (refused["outcome"], refused["text"]) == ("refused", helper.TEXT_PATH)
    assert kept.read_text() == _numbers(1, 3000)
    assert sorted(directory.iterdir()) == [kept, directory / "link"]
    assert list(workspace.iterdir()) == []


@pytest.mark.invariant("INV-COD-45")
def test_a_session_keeps_its_long_outputs_within_its_own_tmp(coding):  # noqa: F811
    settings = CodingSettings()
    config = SESSION_MODULE.helper_config(
        coding.default.environments["standard"], settings, "build"
    )
    # an eighth of the session's /tmp for all of them, and an eighth of that for each
    assert config["output_files_bytes"] * 8 == settings.tmp_bytes
    assert config["output_file_bytes"] * 8 == config["output_files_bytes"]
    assert config["output_file_bytes"] == 8 * 1024 * 1024

    admission = _admission()
    long = coding.run(
        coding.default.call(admission, "terminal", {"command": "seq 1 3000"})
    )
    path = _named(long)
    shown = coding.run(
        coding.default.call(
            admission,
            "file_editor",
            {"command": "view", "path": str(path), "view_range": [1500, 1501]},
        )
    )
    assert shown["text"] == "  1500\t1500\n  1501\t1501\n"
    # nothing of it is in the workspace, whose files can reach a commit
    assert list(_tree(coding.default, admission).iterdir()) == []


# --- INV-COD-46: commands in the background -------------------------------------------------------


@pytest.fixture
def quick(monkeypatch):
    """The call that starts a background command leaves it at once."""
    monkeypatch.setattr(helper, "FIRST_SECONDS", 0.1)


def _beside(terminal, number):  # noqa: F811
    return terminal.shell.beside[number].shell


def _ended(terminal, number):  # noqa: F811
    terminal.pause(lambda: not _beside(terminal, number).running)


@pytest.mark.invariant("INV-COD-46")
def test_a_background_command_leaves_the_terminal_free_and_its_end_is_told_once(
    terminal, quick  # noqa: F811
):
    started = terminal(
        f"{terminal.held}; echo 2 failed; (exit 3)", background=True, call="act_1"
    )
    assert started["still_running"] is True and started["exit_code"] is None
    assert re.match(
        r"\[background command 1 runs; to wait for its end .*; the whole output is in "
        r"/\S+/pd-output/1\.txt\]$",
        started["text"],
    )
    (fact,) = started["background"]
    assert (fact["id"], fact["call"], fact["state"]) == (1, "act_1", "running")
    assert fact["exit_code"] is None

    free = terminal("echo free")
    assert free["text"].startswith("free\n[exit code: 0] ")
    assert re.search(
        r"\n\[running in the background: 1 \(until .*\(exit 3\)\), for \d+ s\]$",
        free["text"],
    )

    terminal.go()
    _ended(terminal, 1)
    told = terminal("echo next")
    assert told["exit_code"] == 0 and told["text"].startswith("next\n[exit code: 0] ")
    assert re.search(
        r"\n\[background command 1 \(until .*\(exit 3\)\) has ended with exit code 3 after "
        r"[\d.]+ s; the whole output is in /\S+/pd-output/1\.txt\]$",
        told["text"],
    )
    (fact,) = told["background"]
    assert (fact["call"], fact["state"], fact["exit_code"]) == ("act_1", "ended", 3)
    assert 100 <= fact["duration_ms"] < 10_000  # it ran for longer than its call

    later = terminal("echo later")
    assert "background command" not in later["text"] and later["background"] == []
    # what it wrote waits until it is asked for, and is told once as well
    read = terminal(background_id=1)
    assert read["text"].startswith("2 failed\n[exit code: 3] [duration: ")
    assert read["exit_code"] == 3
    again = terminal(background_id=1)
    assert again["text"].startswith("[background command 1 (until ")
    assert "(exit 3)) has ended with exit code 3 after " in again["text"]


@pytest.mark.invariant("INV-COD-46")
def test_a_background_command_that_fails_at_once_says_so_in_the_answer_that_starts_it(
    terminal,  # noqa: F811
):
    began = time.monotonic()
    failed = terminal("echo no such thing; (exit 127)", background=True)
    assert time.monotonic() - began < helper.FIRST_SECONDS
    assert failed["text"].startswith("no such thing\n[exit code: 127] [duration: ")
    assert (failed["exit_code"], failed["still_running"]) == (127, False)
    assert [fact["state"] for fact in failed["background"]] == ["ended"]
    after = terminal("echo next")
    assert "background command" not in after["text"] and after["background"] == []


@pytest.mark.invariant("INV-COD-46")
def test_a_command_that_starts_in_the_background_starts_in_a_shell_like_the_terminals(
    terminal, tmp_path  # noqa: F811
):
    (tmp_path / "web").mkdir()
    terminal('cd web; export PORT=8123; serve() { echo "serves on $PORT"; }')
    started = terminal("serve; pwd; cd /; PORT=1", background=True)
    said = started["text"].split("\n")
    assert said[0] == "serves on 8123" and said[1].endswith("/web")
    # what it changes is its own: the terminal's shell stays as it was
    said = terminal("serve; pwd")["text"].split("\n")
    assert said[0] == "serves on 8123" and said[1].endswith("/web")


@pytest.mark.invariant("INV-COD-46")
def test_the_next_command_runs_beside_the_one_that_is_not_finished(
    terminal, tmp_path  # noqa: F811
):
    (tmp_path / "sub dir").mkdir()
    terminal(
        "cd 'sub dir'; plain='a b'; export SEEN=yes; list=(1 'two words'); umask 027; "
        "greet() { echo \"hello $1\"; }; alias shout='echo LOUD'; shopt -s nullglob; set -f"
    )
    slow = terminal(
        f"plain=changed; {terminal.held}; echo slow $plain; (exit 5)",
        call="act_7",
        silence=0.3,
    )
    assert slow["still_running"] is True

    result = terminal(
        'echo "$plain|${list[1]}|$(printenv SEEN)|$(umask)|$-"; greet you; shout; '
        "shopt nullglob; pwd"
    )
    said = result["text"].split("\n")
    assert said[0].startswith("a b|two words|yes|0027|") and "f" in said[0].split("|")[-1]
    assert said[1:3] == ["hello you", "LOUD"] and said[3].split() == ["nullglob", "on"]
    assert said[4].endswith("/sub dir") and result["exit_code"] == 0
    assert re.search(
        r"\n\[the command before this one still runs after \d+ s and goes on as background "
        r"command 1; to wait for its end .*; the whole output is in /\S+\] \[this is a new "
        r"shell, with the directory and the variables from before that command\]$",
        result["text"],
    )
    (fact,) = result["background"]
    assert (fact["call"], fact["state"]) == ("act_7", "running")
    terminal.go()
    waited = terminal(background_id=1, timeout=10)
    assert waited["text"].startswith("slow changed\n[exit code: 5] ")
    assert terminal.own() == [0, 5, 0]


@pytest.mark.invariant("INV-COD-46")
def test_a_model_is_told_what_runs_in_the_background_and_how_to_wait_and_to_stop(
    terminal, quick  # noqa: F811
):
    """Many calls later a number alone says nothing: a model started the same suite twice, waited
    with ``sleep`` and looked for the processes to stop. So the number comes with both ways, and
    each later answer names the command beside it."""
    how = (
        "; to wait for its end and read its new output: background_id {0} with an empty command "
        "and a timeout; to stop it: background_id {0} with reset; the whole output is in /"
    )
    terminal("echo first")
    started = terminal("cd /\nsleep 30  # \x07\u202eserves\tall", background=True)
    assert started["text"].startswith("[background command 1 runs" + how.format(1))
    terminal("cd / && sleep 31; " + "echo again; " * 9 + "echo the end", silence=0.1)
    moved = terminal("echo free")["text"]
    assert " and goes on as background command 2" + how.format(2) in moved
    one = "[running in the background: 1 (cd / sleep 30 # serves all), for "
    assert one in moved and " 2 (" not in moved
    both = terminal("echo free")["text"]
    assert one in both
    two = "; 2 (cd / && sleep 31; echo again; ech ... o again; echo again; echo the end), for "
    assert two in both, both
    # and both ways do what the notices say
    waited = terminal(background_id=2, timeout=1)
    assert "[still running after the call's timeout of 1 s]" in waited["text"]
    stopped = terminal(background_id=2, reset=True)
    named = two.removeprefix("; ").removesuffix(", for ")
    assert stopped["text"].startswith(f"[background command {named} was stopped after ")


@pytest.mark.invariant("INV-COD-46")
def test_a_background_command_is_waited_for_answered_and_stopped_by_its_number(
    terminal, quick, monkeypatch  # noqa: F811
):
    with monkeypatch.context() as slower:  # it has the time to ask
        slower.setattr(helper, "FIRST_SECONDS", 2)
        asked = terminal(
            "read -p 'name? ' name; echo hi $name; (exit 6)", background=True
        )
    assert asked["text"].startswith("name? \n[background command 1 runs; ")
    terminal("sleep 30 & sleep 31", background=True)
    waited = terminal(background_id=1, silence=0.3)
    assert waited["still_running"] is True
    assert waited["text"].startswith(
        "[still running after 0.3 s without new output] [it goes on as background command 1]"
    )
    answered = terminal("Ada", background_id=1, is_input=True)
    assert answered["text"].startswith("hi Ada\n[exit code: 6] ")

    for wish in ({}, {"reset": True}):  # a new command is never dropped without a word
        refused = terminal("echo wrong", background_id=2, **wish)
        assert refused["outcome"] == "refused"
        assert refused["text"].startswith(
            "[this command was not run: with background_id the command is empty, also "
        )
        assert refused["background"][-1]["state"] == "running"
    unknown = terminal(background_id=9)
    assert (unknown["outcome"], unknown["text"].split("\n")[0]) == (
        "refused",
        "[there is no background command 9]",
    )

    left = helper.family(helper.processes(), _beside(terminal, 2).pid)
    assert len(left) == 3  # its shell and both of its processes
    kept = terminal.shell.pid
    stopped = terminal(background_id=2, reset=True)
    assert re.match(
        r"\[background command 2 \(sleep 30 & sleep 31\) was stopped after [\d.]+ s",
        stopped["text"],
    )
    (fact,) = stopped["background"]
    assert (fact["id"], fact["state"], fact["exit_code"]) == (2, "stopped", None)
    assert not [pid for pid in left if _alive(pid)]
    assert terminal.shell.pid == kept  # and the terminal's own shell goes on

    terminal("sleep 32", background=True)
    interrupted = terminal("C-c", background_id=3, is_input=True)
    assert interrupted["exit_code"] == 130


@pytest.mark.invariant("INV-COD-46")
def test_a_session_runs_at_most_its_number_of_background_commands_at_once(
    terminal, quick  # noqa: F811
):
    assert CodingSettings().background_commands == 4
    for number in range(4):
        started = terminal("sleep 30", background=True)
        assert started["still_running"] is True, number
    refused = terminal("sleep 30", background=True)
    assert refused["text"].startswith("[this command was not run: 4 commands run in ")
    assert len(terminal.shell.beside) == 4
    # the terminal itself is free, and so is a place once one has ended
    assert terminal("echo free")["text"].startswith("free\n")
    terminal(background_id=2, reset=True)
    assert terminal("sleep 30", background=True)["still_running"] is True


@pytest.mark.invariant("INV-COD-46")
def test_the_end_of_the_shell_spares_the_background_and_a_reset_ends_all_of_it(
    terminal, quick  # noqa: F811
):
    terminal("sleep 30", background=True)
    beside = _beside(terminal, 1).pid
    ended = terminal("exit 4")
    assert ended["exit_code"] == 4 and helper.TEXT_NEW_SHELL in ended["text"]
    assert _alive(beside)
    assert terminal("echo next")["background"][0]["state"] == "running"

    reset = terminal(reset=True)
    assert "[the shell was reset; the workspace is unchanged]" in reset["text"]
    assert "\n[background command 1 (sleep 30) was stopped after " in reset["text"]
    assert [fact["state"] for fact in reset["background"]] == ["stopped"]
    assert not _alive(beside)


@pytest.mark.invariant("INV-COD-46")
def test_the_shell_of_a_background_command_goes_with_it_unless_something_is_left_in_it(
    terminal, quick, tmp_path  # noqa: F811
):
    held = terminal.held
    terminal(held, background=True)
    terminal(f"{held}; (sleep 30; touch late) & echo left", background=True)
    pids = [_beside(terminal, number).pid for number in (1, 2)]
    terminal.go()
    _ended(terminal, 1)
    _ended(terminal, 2)
    terminal("true")
    terminal("true")
    assert [_alive(pid) for pid in pids] == [False, True]
    assert terminal(background_id=2)["text"].startswith("left\n[exit code: 0] ")
    # the ends that were told long ago are forgotten, never one that still has a process
    for turn in range(helper.KEPT_ENDS + 3):
        terminal("true", background=True)
        _ended(terminal, 3 + turn)
    terminal("true")  # tells the last end, if its own call did not see it
    terminal("true")
    assert 2 in terminal.shell.beside and 3 not in terminal.shell.beside
    assert len(terminal.shell.beside) <= helper.KEPT_ENDS + 1


@pytest.mark.invariant("INV-COD-46")
def test_a_background_command_never_waits_for_a_reader_and_every_answer_tells_its_end(
    coding,  # noqa: F811
):
    """Through the service: the ends reach an answer of the file editor as well, and what the
    guest says of a background command names a call of its session."""
    service, admission = coding.default, _admission()
    tree = _tree(service, admission)
    started = coding.run(
        service.call(
            _admission(action_id="act_9"),
            "terminal",
            {"command": "sleep 2.2; seq 1 50000; touch ended", "background": True},
        )
    )
    assert started["still_running"] is True and started["outcome"] == "ok"
    assert started["background"][0]["action_id"] == "act_9"
    between = {"command": "echo between"}  # another call, after which it is still act_9's
    said = coding.run(service.call(_admission(action_id="act_10"), "terminal", between))
    assert [fact["action_id"] for fact in said["background"]] == ["act_9"]
    deadline = time.monotonic() + 20
    while not (tree / "ended").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (tree / "ended").exists(), "nobody took what it wrote"
    time.sleep(0.3)
    view = {"command": "view", "path": str(tree)}
    shown = coding.run(service.call(admission, "file_editor", view))
    assert shown["outcome"] == "ok"
    assert re.search(
        r"/ended\n\[background command 1 \(sleep 2.2; seq 1 50000; touch ended\) has ended "
        r"with exit code 0 after ",
        shown["text"],
    )
    (fact,) = shown["background"]
    assert (fact["action_id"], fact["state"], fact["exit_code"]) == ("act_9", "ended", 0)
    assert set(fact) == {"action_id", "number", "state", "exit_code", "duration_ms"}
    assert coding.run(service.call(admission, "file_editor", view))["background"] == []


@pytest.mark.invariant("INV-COD-46")
def test_what_the_guest_says_of_the_background_is_checked_and_bounded(coding):  # noqa: F811
    honest = {"id": 3, "call": "act_1", "state": "ended", "exit_code": 2, "duration_ms": 5}
    passed = {"action_id": "act_1", "number": 3, "state": "ended"}

    def told(entries, actions=("act_1",)):
        return coding.default._normalise({"background": entries}, "command", actions)[
            "background"
        ]

    assert told([honest]) == [{**passed, "exit_code": 2, "duration_ms": 5}]
    for wrong in (
        {"call": "act_of_another_run"},
        {"call": None},
        {"call": ["act_1"]},
        {"state": "done"},
        {"state": ["ended"]},
        {"id": 0},
        {"id": "3"},
        {"id": True},
        {"id": None},
    ):
        assert told([{**honest, **wrong}]) == [], wrong
    assert told([{**honest, "state": "running"}])[0]["exit_code"] is None
    assert told([{**honest, "state": "stopped"}])[0]["exit_code"] is None
    odd = told([{**honest, "exit_code": "2", "duration_ms": -5, "text": "x"}])
    assert odd == [{**passed, "exit_code": None, "duration_ms": 0}]
    assert len(told([honest] * 100)) == 32
    for nothing in (None, "x", {"call": "act_1"}, [None, "x", 3]):
        assert told(nothing) == []


@pytest.mark.invariant("INV-COD-46")
@pytest.mark.parametrize(
    "wrong", [{"background": "yes"}, {"background_id": True}, {"background_id": -1},
              {"background_id": "1"}, {"background_id": 1.5}]
)
def test_an_argument_for_the_background_that_is_not_valid_starts_nothing(
    coding, wrong  # noqa: F811
):
    refused = coding.run(
        coding.default.call(_admission(), "terminal", {"command": "sleep 9", **wrong})
    )
    assert (refused["outcome"], refused["text"]) == ("refused", helper.TEXT_PARAMETER)
    assert coding.default.sessions == {}
    # a model that fills in every field means none by a zero
    request = coding.default._request(
        "terminal", {"command": "true", "background_id": 0}, _admission()
    )
    assert "background_id" not in request and request["background"] is False


@pytest.mark.invariant("INV-COD-46")
def test_a_call_that_has_no_command_to_give_may_leave_it_out(coding):  # noqa: F811
    def request(**arguments):
        return coding.default._request("terminal", arguments, _admission())

    # it waits for a command in the background, stops one, or restarts the shell
    for asked in ({"background_id": 2}, {"background_id": 2, "reset": True}, {"reset": True}):
        assert request(**asked) == request(command="", **asked), asked
        assert request(**asked)["command"] == "", asked
        assert request(command=None, **asked) == request(**asked), asked
    # any other call forgot its command, or gave something else for one
    for asked in (
        {}, {"background": True}, {"is_input": True}, {"background_id": 0}, {"reset": False},
        {"command": 7, "background_id": 2}, {"command": ["ls"], "reset": True},
        {"background_id": "2"}, {"background_id": -1}, {"reset": 1},
    ):
        refused = request(**asked)
        assert (refused["outcome"], refused["text"]) == ("refused", helper.TEXT_PARAMETER), asked


# --- what Core makes of it: INV-COD-45, INV-COD-46 ------------------------------------------------


def _calls(frames, kind="coding_call"):
    return [frame for frame in _coding_frames(frames) if frame["type"] == kind]


@pytest.mark.invariant("INV-COD-45")
def test_an_output_that_the_context_leaves_out_still_names_its_file(tmp_path):
    """Once the model is not sent an old output any more, it can look into the file of it."""
    config = {"tmp": str(tmp_path), "output_file_bytes": 99, "output_files_bytes": 999}
    line = helper.omission_line(5000, helper.Records(config).begin("the output"))
    call = {"id": "c1", "type": "function", "function": {"name": "terminal"}}
    asked = {"role": "assistant", "content": None, "tool_calls": [call]}

    def masked(content):
        answer = {"role": "tool", "tool_call_id": "c1", "content": content}
        items = [
            coding_condensation.Item("a", "assistant", asked),
            coding_condensation.Item("t", "tool", answer),
        ]
        unit = coding_condensation.Unit(0, 2, True)
        return coding_condensation.masked_unit(items, unit)[1]["content"]

    # in a session the file is in /tmp, which here is the test's own folder
    text = f"head{line}tail".replace(str(tmp_path), "/tmp")
    kept = "the output was kept in /tmp/pd-output/1.txt"
    assert masked(text) == f"[output of terminal omitted: {len(text)} characters; {kept}]"
    # only the name of such a file is taken over, never what an output says in its place
    for other in ("/tmp/pd-output/../x.txt", "/etc/passwd", "/tmp/pd-output/a.txt"):
        said = text.replace("/tmp/pd-output/1.txt", other)
        assert masked(said) == f"[output of terminal omitted: {len(said)} characters]"
    assert masked("short") == "[output of terminal omitted: 5 characters]"


@pytest.mark.invariant("INV-COD-46")
@pytest.mark.invariant("INV-COD-10")
def test_the_record_and_the_stream_say_what_became_of_a_background_command(
    db, make, sandbox, no_pause  # noqa: F811
):
    def answers(tool, arguments):
        started = double.calls[0].claims["action_id"]
        one = {"action_id": started, "number": 1}
        runs = {**one, "state": "running", "exit_code": None, "duration_ms": 12}
        ended = {**one, "state": "ended", "exit_code": 3, "duration_ms": 900}
        odd = ["x", {"action_id": 7, "state": "ended"}, {"action_id": started, "state": "lost"}]
        told = runs if arguments.get("background") else ended
        yield _result("said", background=[*odd, {**told, "command": "npm start"}])

    double = sandbox(answer=answers)
    bundle = _bundle(db, make)
    script = [
        ("call", "terminal", {"command": "npm start", "background": True}),
        ("call", "terminal", {"command": "", "background_id": 1}),
        ("call", "terminal", {"command": "ls"}),
        ("answer",),
    ]
    frames, run, _engine = _play(db, bundle, script)

    started = double.calls[0].claims["action_id"]
    # whoever follows the work sees which call is about the background
    about = [(f.get("background"), f.get("background_id")) for f in _calls(frames)]
    assert about == [(True, None), (None, 1), (None, None)]
    # and each result says how the command does, by the call that started it
    one = {"action_id": started, "number": 1}
    runs = [{**one, "state": "running", "duration_ms": 12}]
    ended = [{**one, "state": "ended", "exit_code": 3, "duration_ms": 900}]
    results = _calls(frames, "coding_result")
    assert [frame["background"] for frame in results] == [runs, ended, ended]
    # which the record of the calls keeps for whoever looks later, and never a command
    actions = [db.get(Action, call.claims["action_id"]) for call in double.calls]
    assert [action.result["background"] for action in actions] == [runs, ended, ended]
    assert [action.function_args for action in actions] == [{"operation": "command"}] * 3
    assert "npm start" not in _stored(db)
    # a result that tells of none says nothing of it
    plain = coding_tool.background_facts([])
    assert plain == coding_tool.background_facts(None) == coding_tool.background_facts("x") == []
    many = [{"action_id": "act", "state": "running"}] * 99
    assert len(coding_tool.background_facts(many)) == coding_tool.MOST_IN_BACKGROUND


@pytest.mark.invariant("INV-COD-46")
def test_the_model_is_told_when_the_session_that_it_worked_in_is_gone(
    db, make, sandbox, no_pause  # noqa: F811
):
    """Its commands in the background, its shell and its files in /tmp went with it."""
    opens = [True, False, True, True]

    def answers(tool, arguments):
        broken = {"outcome": "failed"} if arguments["command"] == "lost" else {}
        yield _result("hello", session_opened=opens.pop(0), **broken)

    double = sandbox(answer=answers)
    bundle = _bundle(db, make)
    script = [
        ("call", "terminal", {"command": command})
        for command in ("first", "second", "third", "lost")
    ]
    frames, run, _engine = _play(db, bundle, [*script, ("answer",)])

    told = [message.content for message in _tool_messages(db, bundle.thread.id)]
    replaced = f"{coding_tool.TEXT_NEW_SESSION}\nhello"
    # the thread's first session is no news, and neither is one that ended before it answered
    assert told == ["hello", "hello", replaced, "hello"]
    results = _calls(frames, "coding_result")
    assert [frame.get("new_session") for frame in results] == [None, None, True, None]
    actions = [db.get(Action, call.claims["action_id"]) for call in double.calls]
    assert [a.result.get("new_session") for a in actions] == [None, None, True, None]

    # another Run of the thread works in a session of its own, and is told so
    opens[:] = [True]
    later = make.run(bundle.owner, bundle.thread, bundle.assistant, agent_mode="autonomous")
    later.tools = list(bundle.run.tools)
    db.commit()
    bundle.run = later
    _play(db, bundle, [script[0], ("answer",)])
    assert _tool_messages(db, bundle.thread.id)[-1].content == replaced
    # what another thread did is no session of this one
    opens[:] = [True]
    other = _bundle(db, make)
    _play(db, other, [script[0], ("answer",)])
    assert [message.content for message in _tool_messages(db, other.thread.id)] == ["hello"]


# --- INV-COD-27: a yes is for the shell that its owner knew ---------------------------------------


def _approved(terminal, command="", **more):  # noqa: F811
    """A call that its owner has said yes to, and what it says of itself."""
    return terminal.shell.run({"command": command, "approved": True, **more}, [].append)


def _refused(answer, why):
    assert (answer["outcome"], answer["new_shell"], answer["exit_code"]) == (
        "refused",
        True,
        None,
    )
    assert (answer["rest"], answer["output_chars"]) == (why, 0)
    assert answer["text"].startswith(why)


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.parametrize("background", [False, True])
def test_an_approved_command_does_not_run_while_another_holds_its_shell(
    terminal, tmp_path, background  # noqa: F811
):
    """The other one would have to make way, and the new shell is where that command began."""
    (tmp_path / "build").mkdir()
    (tmp_path / "kept").write_text("x", "utf-8")
    _holds(terminal, "cd build && echo up && sleep 30", "up")
    answer = _approved(terminal, "rm -r ./* && echo gone", background=background)
    _refused(answer, helper.TEXT_KEPT_SHELL)
    assert "goes on as background command 1" in answer["text"]
    assert (tmp_path / "kept").exists() and "gone" not in answer["text"]
    # once: the model has read how the shell stands, and what it writes now runs there
    again = _approved(terminal, "pwd")
    assert again["outcome"] == "ok" and again["text"].startswith(f"{tmp_path}\n")
    assert "new_shell" not in again


@pytest.mark.invariant("INV-COD-27")
@pytest.mark.parametrize("listening", [True, False])
def test_an_approved_command_does_not_run_in_a_shell_that_came_after_an_exit(
    terminal, tmp_path, listening  # noqa: F811
):
    """The shell ended while no call waited for it, so nothing has said so yet."""
    (tmp_path / "build").mkdir()
    (tmp_path / "kept").write_text("x", "utf-8")
    _left_running(terminal, f"cd build; {terminal.held}; exit 3", listening)
    if not listening:  # its marker closes before its exit can be seen: wait for that too
        os.waitid(os.P_PID, terminal.shell.pid, os.WEXITED | os.WNOWAIT)
    answer = _approved(terminal, "rm -r ./* && echo gone")
    _refused(answer, helper.TEXT_EXITED_SHELL)
    assert helper.TEXT_NEW_SHELL in answer["text"] and "gone" not in answer["text"]
    assert (tmp_path / "kept").exists()
    again = _approved(terminal, "pwd")
    assert again["outcome"] == "ok" and again["text"].startswith(f"{tmp_path}\n")


@pytest.mark.invariant("INV-COD-27", "INV-COD-46")
@pytest.mark.parametrize("ended", [False, True])
def test_an_approved_command_does_not_run_after_the_check_moved_a_command_aside(
    terminal, tmp_path, ended  # noqa: F811
):
    """The platform's check moves a running command aside too, and no answer says so yet."""
    (tmp_path / "build").mkdir()
    (tmp_path / "kept").write_text("x", "utf-8")
    held = terminal(f"cd build; {terminal.held}", silence=0.3)
    assert held["still_running"]
    terminal.shell.config["check"] = "pass"
    helper.run_check(terminal.shell.config, terminal.shell, {"seconds": 5}, [].append)
    if ended:  # it was over before the model said anything more
        (moved,) = terminal.shell.beside.values()
        terminal.go()
        terminal.pause(lambda: not moved.shell.running)
    answer = _approved(terminal, "rm -r ./* && echo gone")
    _refused(answer, helper.TEXT_KEPT_SHELL)
    assert (tmp_path / "kept").exists() and "gone" not in answer["text"]
    assert _approved(terminal, "pwd")["outcome"] == "ok"


@pytest.mark.invariant("INV-COD-27", "INV-COD-46")
def test_an_answer_that_tells_of_a_new_shell_says_so(terminal, tmp_path):  # noqa: F811
    """Core refuses what stands behind it in the same reply: the model has not read it."""
    exited = terminal("exit 3")
    assert exited["new_shell"] is True and helper.TEXT_NEW_SHELL in exited["text"]
    assert "new_shell" not in terminal("true")
    # a call about another command tells of the move too
    assert terminal(terminal.held, silence=0.3)["still_running"]
    terminal.shell.config["check"] = "pass"
    helper.run_check(terminal.shell.config, terminal.shell, {"seconds": 5}, [].append)
    said = terminal(background_id=1, silence=0.3)
    assert said["new_shell"] is True and "goes on as background command 1" in said["text"]
    assert _approved(terminal, "pwd")["outcome"] == "ok"


@pytest.mark.invariant("INV-COD-27")
def test_an_approved_command_runs_after_a_reset_and_after_a_command_was_told(
    terminal, tmp_path  # noqa: F811
):
    """The model asked for the new shell, or has read of it."""
    assert terminal(terminal.held, silence=0.3)["still_running"]
    terminal.shell.config["check"] = "pass"
    helper.run_check(terminal.shell.config, terminal.shell, {"seconds": 5}, [].append)
    assert terminal(reset=True)["still_running"] is False
    assert _approved(terminal, "pwd")["outcome"] == "ok"
    # and a command that ended by itself, told in the answer that the model has read
    assert terminal("cd /")["outcome"] == "ok"
    assert _approved(terminal, "pwd")["text"].startswith("/\n")


@pytest.mark.invariant("INV-COD-46")
def test_the_check_of_the_work_sets_one_command_more_aside_and_no_further(
    terminal, tmp_path  # noqa: F811
):
    """Four may run in the background, and the check may make them five, never six; it has the
    variables for the tests all the same."""
    assert terminal("export MARK=kept")["outcome"] == "ok"
    for _number in range(4):
        assert terminal("sleep 30", background=True)["outcome"] == "ok"
    terminal.shell.config["check"] = "pass"

    def check():
        helper.run_check(
            terminal.shell.config, terminal.shell, {"seconds": 5}, [].append
        )
        return len([c for c in terminal.shell.beside.values() if c.shell.running])

    assert terminal("sleep 30", silence=0.3)["still_running"]
    assert check() == 5 and not terminal.shell.running
    held = terminal(terminal.held, silence=0.3)
    assert held["still_running"]
    assert check() == 5 and terminal.shell.running
    assert terminal.shell.environment()["MARK"] == "kept"
    assert terminal.shell.running
    terminal.go()
    assert terminal(silence=5)["exit_code"] == 0


# --- INV-COD-47: every call says what it is for ---------------------------------------------------


NOTE = "Run the tests of the cart (note-canary-3b9d)"


@pytest.mark.invariant("INV-COD-47")
def test_the_definitions_ask_for_a_note_first_and_no_call_is_refused_without_one(
    db, make, sandbox, no_pause  # noqa: F811
):
    for mode in ("build", "plan", "approve"):
        for definition in coding_tool.tool_definitions(mode):
            parameters = definition["function"]["parameters"]
            assert next(iter(parameters["properties"])) == "note"
            assert parameters["required"][0] == "note"

    double = sandbox()
    bundle = _bundle(db, make)
    odd = [{}, {"note": 7}, {"note": None}, {"note": " \n"}, {"note": NOTE}]
    script = [("call", "terminal", {"command": "ls", **note}) for note in odd]
    frames, run, _engine = _play(db, bundle, [*script, ("answer",)])
    assert [call.arguments["command"] for call in double.calls] == ["ls"] * 5
    assert [f.get("note") for f in _calls(frames)] == [None, None, None, None, NOTE]


@pytest.mark.invariant("INV-COD-47")
@pytest.mark.invariant("INV-COD-10")
@pytest.mark.invariant("INV-COD-18")
def test_a_note_is_one_short_line_that_the_stream_shows_and_no_record_keeps(
    db, make, sandbox, no_pause  # noqa: F811
):
    sandbox()
    bundle = _bundle(db, make)
    view = {"command": "view", "path": "/workspace/a.py", "note": NOTE}
    frames, run, _engine = _play(db, bundle, [("call", "file_editor", view), ("answer",)])
    (call,) = _calls(frames)
    assert call["note"] == NOTE
    # like the command itself, it reaches the stream and no record of the call
    assert "note-canary" not in _stored(db)
    assert "note-canary" not in json.dumps([e.details for e in _events(db, run.id)])

    note = coding_tool.note
    assert note({"note": "  Look at\n\tthe cart  "}) == "Look at the cart"
    assert note({"note": "a\x1b[31m\u202e\u200bb\x00"}) == "a[31mb"  # nothing that is not seen
    assert note({"note": "x" * 500}) == "x" * coding_tool.NOTE_CHARS
    assert note({"note": "\u200b"}) is note({}) is None


@pytest.mark.invariant("INV-COD-47")
@pytest.mark.invariant("INV-COD-46")
@pytest.mark.invariant("INV-COD-27")
def test_who_approves_a_call_sees_its_note_and_that_it_is_for_the_background(
    db, make, sandbox, no_pause, monkeypatch  # noqa: F811
):
    double = sandbox()
    bundle = _bundle(db, make, mode="approve")
    server = {"command": "npm start", "note": NOTE, "background": True}
    stop = {"command": "", "background_id": 2, "reset": True}
    script = [("call", "terminal", server), ("call", "terminal", stop), ("answer",)]
    frames, run, waiting = _approve_play(
        db, bundle, script, lambda frame: "approve", monkeypatch
    )
    first, second = [wait.frame for wait in waiting]
    assert (first["note"], first["background"], first["command"]) == (NOTE, True, "npm start")
    assert (second["background_id"], second["operation"]) == (2, "reset")
    assert "note" not in second and "background" not in second
    assert len(double.calls) == 2

    # a number names a command that runs already, whatever else the call says; a file has none
    about = coding_tool.background_of
    assert about("terminal", {"background": True, "background_id": 3}) == {"background_id": 3}
    for odd in ({"background": "yes"}, {"background_id": 0}, {"background_id": True}):
        assert about("terminal", odd) == {}, odd
    assert about("file_editor", {"background": True, "background_id": 3}) == {}


@pytest.mark.parametrize(
    "arguments, line, question",
    [
        ({"command": "rm -rf build", "reset": True}, "[terminal reset] $ rm -rf build", "Run it?"),
        ({"command": "", "reset": True}, "[terminal reset]", "Reset it?"),
        ({"command": "npm start", "background": True}, "[in the background] $ npm start", "Run it?"),
        ({"command": "y", "is_input": True}, "> y", "Type it?"),
    ],
    ids=["a new shell and its command", "a new shell", "background", "input"],
)
@pytest.mark.invariant("INV-COD-27")
def test_the_command_line_client_shows_all_that_a_yes_would_do(
    db, make, sandbox, no_pause, monkeypatch, arguments, line, question  # noqa: F811
):
    shown, asked = _client(db, make, sandbox, monkeypatch, "terminal", arguments)
    assert shown == line + "\n"
    assert asked.startswith(f"{line}\n{question}")


def _client(db, make, sandbox, monkeypatch, tool, arguments):  # noqa: F811
    """What ``projectdavid-code --approve`` shows of a call on the frames of the real engine: the
    transcript, and the question with what stands beside it, as the transcript is no screen here."""
    sandbox()
    script = [("call", tool, arguments), ("answer",)]
    frames, run, waiting = _approve_play(
        db, _bundle(db, make, mode="approve"), script, lambda frame: "approve", monkeypatch
    )
    kinds = ("coding_call", "coding_approval")
    stream = SynchronousInferenceStream(None)
    events = [stream._map_coding(f["type"], f) for f in frames if f["type"] in kinds]
    out, err = io.StringIO(), io.StringIO()
    client = code.Terminal(out, err, io.StringIO("y\n"), interactive=True)
    for event in events:
        client.show(event)
    assert client.ask_about(events[-1]) == "y"
    return out.getvalue(), err.getvalue()


@pytest.mark.invariant("INV-COD-27")
def test_the_command_line_client_says_why_nobody_was_asked_about_a_call(
    db, make, sandbox, no_pause, monkeypatch  # noqa: F811
):
    double = sandbox()
    path = "/workspace/a"
    long = {"command": "create", "path": path, "file_text": "x" * 30_001}
    script = [("call", "file_editor", long), ("answer",)]
    frames, run, waiting = _approve_play(
        db, _bundle(db, make, mode="approve"), script, lambda frame: "approve", monkeypatch
    )
    assert waiting == [] and double.calls == []
    stream, out = SynchronousInferenceStream(None), io.StringIO()
    client = code.Terminal(out, io.StringIO(), io.StringIO(), interactive=True)
    for frame in frames:
        if frame["type"].startswith("coding_"):
            client.show(stream._map_coding(frame["type"], frame))
    assert out.getvalue() == f"[create] {path}\n{coding_approval.TEXT_TOO_LONG}\n[refused]\n"


#: More than fits on a screen, behind blank lines that would push it off one, and at its end a line
#: with two characters that nobody sees.
LONG_CALL = "\n" * 60 + "".join(f"line {n}\n" for n in range(700)) + "rm\u200b -rf\u3164x"


@pytest.mark.parametrize(
    "tool, arguments, mark",
    [
        ("terminal", {"command": LONG_CALL}, "  "),
        ("file_editor", {"command": "create", "path": "/workspace/a", "file_text": LONG_CALL}, "+ "),
        ("file_editor", {"command": "insert", "path": "/workspace/a", "new_str": LONG_CALL}, "+ "),
        ("file_editor", {"command": "str_replace", "path": "/workspace/a", "old_str": LONG_CALL}, "- "),
    ],
    ids=["a command", "a new file", "inserted", "replaced"],
)
@pytest.mark.invariant("INV-COD-27")
def test_the_command_line_client_leaves_nothing_of_a_call_out_and_hides_nothing_in_it(
    db, make, sandbox, no_pause, monkeypatch, tool, arguments, mark  # noqa: F811
):
    shown, asked = _client(db, make, sandbox, monkeypatch, tool, arguments)
    blank = "[60 blank lines]" if mark.strip() else "$ [60 blank lines]"
    lines = [f"line {n}" for n in range(700)] + [r"rm\u200b -rf\u3164x"]
    whole = "\n".join(
        [f"{mark if mark.strip() else ''}{blank}", *(mark + line for line in lines)]
    )
    assert f"{whole}\n" in shown
    # and beside the question, which says how much there is to read
    assert asked.startswith(shown)
    question = asked.removeprefix(shown)
    assert re.fullmatch(
        r"(Run it|Make this change)\? \(70[234] lines, [\d,]+ characters; \d+ s to answer\) \[y/N\] ",
        question,
    )


@pytest.mark.invariant("INV-COD-46")
@pytest.mark.invariant("INV-COD-47")
@pytest.mark.invariant("INV-COD-28")
def test_what_an_explorers_call_does_and_is_for_reaches_the_stream_of_its_run():
    frame = {"tool": "terminal", "operation": "command", "command": "rg add", "note": NOTE}
    for beside in ({}, {"background": True}, {"command": "", "background_id": 2}):
        call = {**frame, **beside}
        event = coding_explore._call_event(1, {**call, "mode": "plan"})
        assert event == {"event": "explorer_call", "explorer": 1, **call}
    assert "note" not in coding_explore._call_event(1, {**frame, "note": None})
