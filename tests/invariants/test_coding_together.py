"""Proofs that calls of one reply run at the same time only when they provably only read, and that
nothing else changes with it (spec 016 T122, contracts/coding-tools.md section 11, INV-COD-44).

The proof of a command is compared with what a real bash makes of the same text. The group itself
runs in the guest's real helper, beside a shell that gets the same calls one after another. Core's
part is proven with the engine, its records and its admission; the sandbox is the double of
``test_coding_agent``, which answers the last call first."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import os
import random
import re
import signal
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from projectdavid_orm import Action, Run
from projectdavid_orm.enums import StatusEnum

from src.api.entities_api.harness import hooks
from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.harness.session import open_session
from src.api.entities_api.orchestration.mixins import tool_routing_mixin
from src.api.entities_api.services import coding_together, coding_tool
from src.api.entities_api.utilities import safe_errors

agent = importlib.import_module("test_coding_agent")
coding = agent.coding
no_pause = agent.no_pause
sandbox = agent.sandbox
helper = agent.helper

from sandbox.services import core_artifacts  # noqa: E402
from sandbox.services.coding import service as coding_service  # noqa: E402
from sandbox.services.coding import session as coding_session  # noqa: E402


# --- the proof that a command only reads ---------------------------------------------------------

#: Commands that are proven, each with the folder that its leading ``cd`` names.
PROVEN = {
    "ls": None,
    "ls -la src tests": None,
    "cat a.py b.py | head -50": None,
    "grep -rn 'def add(' --include='*.py' . | sort | uniq -c": None,
    'rg -n "class \\"A\\"|\\$x" src || echo "none: $?"': None,
    "cd /workspace && git diff": "/workspace",
    "cd 'a folder'; pwd": "a folder",
    'cd "sub"\nls': "sub",
    "git log --oneline -5 -- calc.py 2>/dev/null": None,
    "git --no-pager -C sub show HEAD:calc.py": None,
    "git status --short; git branch -a; git stash list; git tag -l; git remote -v": None,
    "git grep -n needle": None,
    "sed -n '10,40p' a.py": None,
    "sed -ne '/^def/,/^class/p;$=' a.py": None,
    "sed 's/a/b/g' a.py | wc -l": None,
    "find . -name '*.py' -not -path './x/*' | xargs -0 -n 5 grep -l add": None,
    "find src -type f | xargs -I{} cat {}": None,
    "tail -n 20 log.txt": None,
    "tail -20 log.txt >/dev/null 2>&1": None,
    "sort -k1,1n -u names | uniq -d": None,
    "uniq -c names": None,
    "test -f a && test -d b || echo no": None,
    "printf '%s\\n' a b": None,
    "cat a \\\n  b  # both": None,
    "cat </dev/null &>/dev/null": None,
    "\n\nls\n\n": None,
    "ls *.py": None,
    "cat ~/notes": None,
    "ls && ls ||\nls |\nwc -l": None,
    "echo costs 5$ 'and $x' \"a$ b\"": None,
    "true; echo $?": None,
    "xargs -r wc -l": None,
}

#: Commands that are not, with a bar between two: each has an effect, or something in it whose
#: effect nobody has looked at.
UNPROVEN = r"""
rm a¦touch a¦python -m pytest¦make¦npm test¦mkdir d¦tee a¦ls | tee a¦awk 1 a¦curl x¦less a¦ls | sh
cat a > b¦cat a >> b¦cat a >| b¦cat a 2> err¦ls &> out¦cat < a¦cat <<< x¦echo x >&3¦ls 2>/dev/nullx
ls &¦(ls)¦{ ls; }¦! ls¦time ls¦[ -f a ]¦[[ -f a ]]¦if ls; then ls; fi¦for x in a; do ls; done
echo $HOME¦echo ${x}¦echo $(rm a)¦echo `rm a`¦cat "$x"¦cat "`rm a`"¦cat "$(rm a)"¦echo $'a'¦cat <(ls)
X=1 ls¦env ls¦sudo ls¦bash -c ls¦eval ls¦exec ls¦source a¦. a¦command ls¦builtin echo x¦f() { ls; }
ls; cd sub¦ls && cd sub¦cd sub | ls¦cd¦cd -¦cd ~¦cd s*¦cd -P sub¦cd a b¦cd ""¦cd a &¦ls | cd a
echo $?¦cat a $?¦cd $?¦ls "$?" && ls¦cd a$? && ls
git commit -m x¦git add .¦git checkout x¦git stash¦git stash pop¦git branch new¦git tag v1¦git gc
git diff --output=x¦git diff --ou x¦git log --ext-diff¦git grep -Oless x¦git grep -nO x¦git grep --open x
git¦git -c a=b log¦git diff *¦git -C¦git --no-pager¦git fetch¦git pull¦git config a b¦git remote add a b
sed -i 's/a/b/' a¦sed 's/a/b/w c' a¦sed 's/a/b/e' a¦sed -n 'w b' a¦sed -f s a¦sed '1e rm a' a¦sed
sed -n¦sed a* b¦sed 'r b' a¦sed --in-place 1p a¦sed -n 1p a -i¦sed -ni 1p a¦sed -e 1p -e 'w b' a¦sed -e¦sed -n '1p;w b' a
find . -delete¦find . -exec rm {} \;¦find . -execdir ls¦find . -fprint x¦find . -fls x¦find . -okdir ls
find . -name *.py¦find . -ok ls¦l* a¦{ls,-l}¦~/ls¦a=b¦"l"* a
sort -o a a¦sort -uo a a¦sort --output=a a¦sort --compress-program=x a¦sort -k1 *¦cat a | sort -o b
uniq a b¦uniq a -c b¦uniq *¦uniq - b¦printf -v x a¦rg --pre x a¦rg --pre=x a¦rg --hostname-bin=x a¦rg x *
tail -f a¦tail -F a¦tail --follow a¦tail --retry a¦tail -nf a
xargs¦xargs rm¦ls | xargs rm¦xargs -t ls¦xargs find¦xargs git log¦xargs {ls,rm}¦xargs -n¦xargs -a b ls
cat 'a¦cat "a¦cat a\¦ls ||¦ls &&¦|| ls¦&& ls¦; ls¦ls;; ls¦ls | | ls¦| ls¦ls |¦ls && # x¦ls | # x
"""
UNPROVEN = [
    *[case for case in re.split("[¦\n]", UNPROVEN) if case],
    *["ls\x00", "ls\ra", "ls \x1b[A", "cat " + "a" * 4000, "ls # 'x\nrm a #'"],
]


@pytest.mark.invariant("INV-COD-44")
def test_a_command_is_proven_to_read_only_by_its_words_alone():
    found = {command: coding_together.read_only(command) for command in PROVEN}
    assert found == {c: coding_together.Read(folder) for c, folder in PROVEN.items()}
    assert [case for case in UNPROVEN if coding_together.read_only(case)] == []
    assert len(UNPROVEN) > 160


#: What a random command is made of: every kind of word, quote and operator of the shell.
PIECES = [
    *"  \n;|&<>()'\"\\$`#~*?{}!=",
    *[
        "cat",
        "ls",
        "grep",
        "echo",
        "sed -n",
        "find",
        "sort",
        "uniq",
        "tail",
        "xargs",
        "cd",
    ],
    *[
        "git",
        "log",
        "status",
        "rm",
        "&&",
        "||",
        ">/dev/null",
        "2>&1",
        "&>",
        "2>",
        "</dev/null",
    ],
    *[
        "$?",
        "$x",
        "$(",
        "a",
        "b",
        "-n",
        "-",
        "--",
        "1p",
        "x y",
        "'a b'",
        '"a b"',
        "\\\n",
        "\t",
    ],
]
#: In place of every program: it writes down its name and its arguments, and ends well.
STUB = """#!/bin/bash
{ printf '%s\\0' "${0##*/}" "$@"; printf '\\1\\0'; } >> "$PD_LOG"
"""


@pytest.mark.invariant("INV-COD-44")
def test_what_is_proven_is_what_the_shell_runs(tmp_path):
    """Random commands: whatever the parser accepts, a real bash runs no other program, with no
    other argument, and writes no file."""
    dice = random.Random(44)
    accepted = {}
    while len(accepted) < 400:
        text = "".join(
            dice.choice(["", " "]) + dice.choice(PIECES)
            for _ in range(dice.randint(1, 9))
        )
        if coding_together.read_only(text):
            accepted[text] = None
    names = [*coding_together._READS, "rm"]
    bin_folder, work = tmp_path / "bin", tmp_path / "work"
    bin_folder.mkdir()
    work.mkdir()
    for name in names:
        (bin_folder / name).write_text(STUB)
        (bin_folder / name).chmod(0o755)
    builtins = "enable -n echo printf test pwd true false type\n"
    for command in accepted:
        log = tmp_path / "log"
        log.write_text("")
        done = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", builtins + ". ./script"],
            input=b"",
            capture_output=True,
            cwd=_scripted(work, command),
            env={"PATH": f"{bin_folder}:/usr/bin:/bin", "PD_LOG": str(log)},
            timeout=20,
        )
        ran = [call[:-1].split("\0") for call in log.read_text().split("\1\0")[:-1]]
        parsed = [
            words for pipeline in coding_together._parse(command) for words in pipeline
        ]
        for call in ran:
            assert any(_is(call, words) for words in parsed), (command, call, done)
        assert sorted(os.listdir(work)) == ["a", "b", "script"], command


def _is(call, words):
    if any(word.expands for word in words):
        return call[0] == words[0].text  # the shell makes the arguments
    return call == [word.text for word in words]


def _scripted(work, command):
    for folder in ("a", "b"):
        (work / folder).mkdir(exist_ok=True)
    (work / "script").write_text(command + "\n")
    return work


# --- the groups of a reply -----------------------------------------------------------------------


def _call(name, **arguments):
    return {"name": name, "arguments": json.dumps(arguments)}


def _batch(*calls):
    """The calls of a reply, with ids of their own: a view when a text begins with a slash, else
    a command."""
    made = []
    for n, call in enumerate(calls):
        if isinstance(call, str):
            view = dict(command="view", path=call)
            call = _call("file_editor", **view) if call[0] == "/" else _ls(call)
        made.append({"id": f"c{n}", **call})
    return made


def _ls(command="ls", **more):
    return _call("terminal", command=command, **more)


def _groups(batch, mode="build", together=4, **coding):
    arguments_of = agent._engine_class()._coding_arguments
    coding = {"mode": mode, "together": together, **coding}
    found = coding_together.groups(batch, coding, arguments_of)
    return {place: [m.call_id for m in members] for place, members in found.items()}


@pytest.mark.invariant("INV-COD-44")
def test_only_neighbours_that_read_form_a_group_and_no_more_than_the_operator_allows():
    batch = _batch("ls", "/workspace/a", "make", "cat a", "cat b", "rm c", "cat d")
    assert _groups(batch) == {0: ["c0", "c1"], 3: ["c3", "c4"]}
    seven = _batch(*["cat a"] * 7)
    assert _groups(seven) == {0: ["c0", "c1", "c2", "c3"], 4: ["c4", "c5", "c6"]}
    assert _groups(seven, together=3) == {0: ["c0", "c1", "c2"], 3: ["c3", "c4", "c5"]}
    assert _groups(seven, together=1) == {}
    assert coding_together.groups(seven, None, dict) == {}
    assert coding_together.groups(seven, {"mode": "build"}, json.loads) == {}
    # what the session gets of a member: its tool, its arguments and where its cd leads
    (group,) = coding_together.groups(
        _batch("cd /w/sub && ls", "/workspace/a"),
        {"mode": "plan", "together": 2},
        json.loads,
    ).values()
    assert [member.request() for member in group] == [
        {
            "tool": "terminal",
            "arguments": {"command": "cd /w/sub && ls"},
            "directory": "/w/sub",
        },
        {
            "tool": "file_editor",
            "arguments": {"command": "view", "path": "/workspace/a"},
            "directory": None,
        },
    ]


@pytest.mark.invariant("INV-COD-44")
@pytest.mark.parametrize(
    "alone",
    [
        _ls(is_input=True),
        _ls(is_input="no"),
        _ls(reset=True),
        _ls(timeout="5"),
        _ls(timeout=True),
        _ls(background=True),
        _ls(background_id=1),
        _ls("", background_id=1),
        _ls(["ls"]),
        _ls("make"),
        _call("terminal"),
        _call("file_editor", command="create", path="/workspace/a", file_text=""),
        _call("file_editor", command="undo_edit", path="/workspace/a"),
        _call("file_editor", command="view"),
        _call("file_editor", command="view", path=5),
        _call("explore", tasks=["look"]),
        _call("get_weather", command="ls"),
        {"name": "terminal", "arguments": "no json"},
        {**_ls(), "id": ""},
        {**_ls(), "id": None},
    ],
    ids=lambda call: " ".join(map(str, call.values())),
)
def test_a_call_that_is_more_than_a_look_or_has_no_name_runs_alone(alone):
    assert _groups(_batch(*["ls"] * 5)) == {0: ["c0", "c1", "c2", "c3"]}
    assert _groups(_batch("ls", "ls", alone, "ls", "ls")) == {
        0: ["c0", "c1"],
        3: ["c3", "c4"],
    }


@pytest.mark.invariant("INV-COD-44", "INV-COD-47")
def test_what_a_call_says_of_itself_or_leaves_as_it_is_keeps_it_in_its_group():
    batch = _batch("ls", _ls(note="look", background=False), _ls(background_id=0))
    assert _groups(batch) == {0: ["c0", "c1", "c2"]}


@pytest.mark.invariant("INV-COD-44")
def test_two_calls_with_one_id_run_alone():
    """Their answers could not be told apart."""
    batch = _batch("ls", "ls", {**_ls(), "id": "c0"}, "ls", "ls")
    assert _groups(batch) == {3: ["c3", "c4"]}


@pytest.mark.invariant("INV-COD-44")
def test_a_command_that_waits_for_its_owner_is_never_in_a_group():
    batch = _batch("/workspace/a", "/workspace/b", "ls", "/workspace/c", "/workspace/d")
    assert _groups(batch, "approve") == {0: ["c0", "c1"], 3: ["c3", "c4"]}
    assert _groups(batch, "plan", together=8) == {0: ["c0", "c1", "c2", "c3", "c4"]}


@pytest.mark.invariant("INV-COD-44", "INV-COD-01")
@pytest.mark.parametrize("gate", ["tools that cannot be read", "a research role"])
def test_calls_that_have_to_pass_a_gate_each_never_run_as_a_group(gate):
    told, asked = [], []

    async def tell(**answer):
        told.append((answer["tool_call_id"], answer["is_error"]))

    async def research_control(run_id, **call):
        asked.append(call["call_id"])
        return {"allowed": False}

    async def active(run_id):
        return None

    class Router(tool_routing_mixin.ToolRoutingMixin):
        _coding = {"mode": "build", "together": 4}
        _coding_arguments = staticmethod(agent._engine_class()._coding_arguments)
        _batfish_owner_user_id = None
        _native_exec = SimpleNamespace(
            assert_execution_active=active,
            submit_tool_output=tell,
            research_control=research_control,
        )
        _research_output_role = "supervisor" if gate == "a research role" else None

        async def _resolve_allowed_platform_tool_names(self, assistant_id):
            known = self._research_output_role
            return tool_routing_mixin.CODING_TOOL_NAMES if known else frozenset()

    router = Router()
    router.set_function_call_state(_batch("ls", "/workspace/a"))

    async def go():
        # a call that ran would need a handler, which this dispatcher has not
        return [chunk async for chunk in router.process_tool_calls("t", "r", "a")]

    assert asyncio.run(go()) == []
    assert told == [("c0", True), ("c1", True)]
    assert asked == (["c0", "c1"] if Router._research_output_role else [])


@pytest.mark.invariant("INV-COD-44")
def test_the_operator_sets_how_many_calls_run_at_once():
    given = ["", "x", "0", "-3", "1", " 6 ", "8", "9", "4.5"]
    limits = [
        coding_together.limit({"CODING_CALLS_TOGETHER": value}) for value in given
    ]
    assert limits == [4, 4, 1, 1, 1, 6, 8, 8, 4]
    assert coding_together.limit({}) == 4
    assert v.CODING_TOGETHER_MAX == 8  # what the sandbox's route takes, too


@pytest.mark.invariant("INV-COD-44")
def test_the_model_is_told_how_to_get_reads_run_at_the_same_time():
    def told(mode, **coding):
        return coding_tool.instructions({"mode": mode, "steps": 50, **coding})

    for mode in ("build", "plan"):
        text = told(mode, together=4)
        assert "together in one reply: up to 4 neighbouring ones" in text
        assert "views of files and commands that only read" in text
    approve = told("approve", together=6)
    assert (
        "up to 6 neighbouring ones" in approve and "they are views of files." in approve
    )
    assert "commands that only read" not in approve
    # nothing is promised that does not happen
    for coding in ({}, {"together": 1}):
        assert "neighbouring" not in told("build", **coding)


# --- the group in the session's shell ------------------------------------------------------------


@pytest.fixture
def shells(tmp_path):
    """``shells()`` starts a session's shell as the guest's helper runs it, with a real bash; all
    of them work on one workspace."""
    started = []
    work = tmp_path / "work"
    (work / "sub" / "deep").mkdir(parents=True)
    (work / "a.txt").write_text("one\ntwo\nthree\n")
    (work / "sub" / "b.txt").write_text("bee\n")

    def start(**config):
        tmp = tmp_path / f"tmp{len(started)}"
        tmp.mkdir()
        shell = helper.Shell(
            {
                "workspace": str(work),
                "tmp": str(tmp),
                "shell": "/bin/bash",
                "env": {
                    "PATH": os.environ["PATH"],
                    "HOME": str(tmp),
                    "TERM": "dumb",
                    "GIT_PAGER": "cat",
                },
                "max_output_chars": 400,
                "output_file_bytes": 1 << 20,
                "output_files_bytes": 1 << 23,
                "background_commands": 4,
                "no_output_seconds": 10,
                "call_timeout_seconds": 20,
                "max_call_timeout_seconds": 30,
                **config,
            }
        )
        started.append(shell)
        return shell

    def hangs(*_):
        raise AssertionError("the helper waits for an end that never comes")

    before = signal.signal(signal.SIGALRM, hangs)
    signal.alarm(45)
    yield start
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)
    for shell in started:
        shell.kill_everything()


def _alone(shell, *calls):
    return [shell.run(_request(call), lambda text: None) for call in calls]


def _together(shell, *calls):
    """The answers to calls that run at the same time, in the order of the calls."""
    streamed, results, order = {}, {}, []

    def done(place, result):
        order.append(place)
        results[place] = result

    shell.run_together(
        [(place, _request(call)) for place, call in enumerate(calls)],
        lambda place, text: streamed.setdefault(place, []).append(text),
        done,
    )
    for place, result in results.items():
        # what a client was streamed, and then the rest, is the output that the model gets
        output = "".join(streamed.get(place, [])) + result["rest"]
        assert result["text"].startswith(output.strip("\n"))
        assert result["truncated"] or len(output) == result["output_chars"]
    _together.order = order
    return [results[place] for place in range(len(calls))]


def _request(call):
    call = {"command": call} if isinstance(call, str) else call
    read = coding_together.read_only(call["command"])
    return {"op": "terminal", "directory": read and read.directory, **call}


#: How long a call took, whom bash names when it complains itself (a subshell its script), and
#: the file that has a long output whole.
VARIES = re.compile(
    r" \[duration.*?\]|(?<!\S)(bash|\S*/\.pd-\S+: line 1): |\S+/pd-output/\d+\.txt"
)


def _facts(results):
    """The answers without what differs from one run to the next."""
    return [
        (
            VARIES.sub("", r["text"]),
            *(r[key] for key in ("outcome", "exit_code", "still_running", "truncated")),
            VARIES.sub("", r["rest"]),
        )
        for r in results
    ]


GROUPS = {
    "output, errors and exit codes": [
        "cat a.txt",
        "ls sub nothing",
        "grep nothing a.txt",
        "cat a.txt | wc -l; echo $?",
    ],
    "folders": [
        "cd sub && ls",
        "pwd; cat b.txt",
        "cd nowhere && pwd",
        "cd deep; pwd",
        "pwd; false",
    ],
    "what the shell was told before": ["f", "say it", "echo $kept $OUT", "echo $none"],
    "long output": ["seq 1 9000", "echo short", "seq 1 300"],
    "one that waits for the others": ["sleep 0.3; echo late", "echo early"],
}


@pytest.mark.invariant("INV-COD-44")
@pytest.mark.parametrize("name", GROUPS)
@pytest.mark.parametrize("options", ["", "set -u", "set -e"])
def test_calls_at_the_same_time_answer_and_leave_the_shell_as_one_after_another(
    shells, name, options
):
    calls = GROUPS[name]
    if options == "set -e" and name != "long output":
        calls = [f"{call} || true" for call in calls]  # nothing ends the shell
    before = f"kept=5; export OUT=6; f() {{ echo f-$kept; }}; alias say=echo; {options}"
    after = 'echo "$? $PWD $OLDPWD $kept $- $(jobs) $(ls -A "$HOME")"'
    first, second = shells(), shells()
    _alone(first, before)
    _alone(second, before)
    expected = [*_alone(first, *calls), *_alone(first, after)]
    found = [*_together(second, *calls), *_alone(second, after)]
    assert _facts(found) == _facts(expected)
    # nothing of the group stays but the outputs that its answers name
    left = {".pd-command-0", ".pd-state-0", "pd-output"}
    assert set(os.listdir(second.config["tmp"])) <= left


@pytest.mark.invariant("INV-COD-44")
def test_calls_of_a_group_really_run_at_the_same_time(shells):
    """Each waits for the other: one after another, neither would ever end."""
    shell = shells()
    _alone(shell, "mkfifo there back")
    first, second = _together(
        shell, "echo a >there; cat back", "cat there; echo b >back"
    )
    assert (first["exit_code"], second["exit_code"]) == (0, 0)
    assert first["text"].startswith("b\n") and second["text"].startswith("a\n")


@pytest.mark.invariant("INV-COD-44")
def test_an_answer_comes_when_its_command_ends_and_holds_what_was_written_last(
    shells, monkeypatch
):
    monkeypatch.setattr(helper, "LATE_SECONDS", 0.8)
    shell = shells()
    late = "(sleep 0.3; echo late) & echo now"
    results = _together(shell, "sleep 1.5; echo slow", late, "echo quick")
    assert _together.order[-1] == 0
    assert [r["text"].split("[")[0] for r in results] == [
        "slow\n",
        "now\nlate\n",
        "quick\n",
    ]


def _processes(marked):
    """The processes whose command line holds ``marked``."""
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/cmdline", "rb") as handle:
                    if marked in handle.read().split(b"\0"):
                        found.append(int(name))
            except OSError:
                continue
    return found


STOPPED = "it ran beside other calls; send it alone to let it go on]"


@pytest.mark.invariant("INV-COD-44")
def test_a_command_that_its_call_would_leave_running_is_stopped_and_the_others_end(
    shells,
):
    shell = shells(no_output_seconds=1.5)
    stubborn = "(trap '' TERM; echo begun; sleep 9.72; sleep 9.72)"
    silent, slow, timed, other = _together(
        shell,
        "echo begun; sleep 9.71 | cat",
        "for n in 1 2 3 4 5; do echo $n; sleep 0.3; done",
        {"command": stubborn, "timeout": 1},
        {"command": "sleep 1.8; echo patient", "timeout": 20},
    )
    # told to end, and killed when it goes on; bash 5.3 says of which command it tells the end
    work = shell.config["workspace"]
    assert re.sub(r"(?m)^Terminated .*", "Terminated", silent["text"]).startswith(
        f"begun\nTerminated\n[exit code: 143] [working directory: {work}] "
        f"[stopped after 1.5 s without new output: {STOPPED} ["
    )
    assert timed["text"].startswith(
        f"begun\n[exit code: 137] [stopped at the call's timeout of 1 s: {STOPPED} ["
    )
    for result, status in ((silent, 143), (timed, 137)):
        assert (result["outcome"], result["exit_code"]) == ("ok", status)
        assert result["still_running"] is False
    # one that goes on writing, and one that was given a time, are not cut short
    assert slow["text"].startswith("1\n2\n3\n4\n5\n[exit code: 0]")
    assert other["text"].startswith("patient\n[exit code: 0]")
    assert _processes(b"9.71") == _processes(b"9.72") == []
    assert _facts(_alone(shell, "echo $?"))[0][0].startswith("0\n[exit code: 0]")


@pytest.mark.invariant("INV-COD-44")
def test_git_leaves_no_lock_behind_when_it_is_stopped(shells):
    """git status holds the lock on the index while it reads the files, here through a filter
    that takes its time; every later commit would fail for a lock that is left."""
    shell = shells(call_timeout_seconds=1)
    _alone(
        shell,
        "git init -q . && echo 'a.txt filter=slow' >.gitattributes && git add . && "
        "git -c user.name=a -c user.email=a@b commit -qm x && "
        "git config filter.slow.clean 'touch held; sleep 9.74; cat' && touch a.txt",
    )
    looked, _ = _together(shell, "git status --short", "echo beside")
    assert looked["exit_code"] == 143
    work = shell.config["workspace"]
    assert "held" in os.listdir(work)
    assert "index.lock" not in os.listdir(os.path.join(work, ".git"))


@pytest.mark.invariant("INV-COD-44")
def test_a_shell_that_is_lost_with_a_group_is_told_and_replaced(shells):
    shell = shells()
    _alone(shell, "kept=5")
    lost = shell.pid
    threading.Timer(2, lambda: os.kill(lost, signal.SIGKILL)).start()
    quick, slow = _together(shell, "echo quick", "echo slow; sleep 9.73")
    assert quick["text"].startswith("quick\n[exit code: 0]")
    # The command's own shell may still say that its program was killed, before it goes itself.
    assert re.match(
        r"slow\n(?:[^\n]+: line 1: +\d+ Killed [^\n]*\n)?"
        r"\[exit code: 137\] \[working directory: ",
        slow["text"],
    )
    assert helper.TEXT_NEW_SHELL in slow["text"]
    assert _processes(b"9.73") == []
    # a call that answered before the loss could not say it: the next one does
    (after,) = _alone(shell, "echo $kept.")
    assert after["text"].startswith(
        f"{helper.TEXT_NEW_SHELL}\n{helper.TEXT_THIS}\n.\n[exit code: 0]"
    )
    # a shell that is gone when the group comes is replaced before it, and told by its first call
    os.kill(shell.pid, signal.SIGKILL)
    while shell.alive():
        time.sleep(0.02)
    first, second = _together(shell, "echo a", "echo b")
    assert first["text"].startswith(
        f"{helper.TEXT_NEW_SHELL}\n{helper.TEXT_THIS}\na\n[exit code: 0]"
    )
    assert second["text"].startswith("b\n[exit code: 0]")


@pytest.mark.invariant("INV-COD-44")
def test_a_group_tells_the_end_of_what_ran_before_it_once(shells):
    shell = shells(no_output_seconds=0.3)
    (before,) = _alone(shell, "sleep 0.6; echo done")
    assert before["still_running"] is True
    time.sleep(1.2)
    first, second = _together(shell, "echo a", "echo b")
    assert re.match(
        r"\[the command before this one has ended with exit code 0 after \S+ s; its last "
        r"output:\]\ndone\n\[the output of this command:\]\na\n\[exit code: 0\]",
        first["text"],
    )
    assert second["text"].startswith("b\n[exit code: 0]")
    assert _alone(shell, "echo c")[0]["text"].startswith("c\n[exit code: 0]")


@pytest.mark.invariant("INV-COD-44", "INV-COD-46")
def test_a_group_tells_of_the_commands_in_the_background_as_single_calls_do(shells):
    shell = shells(no_output_seconds=0.3)
    (before,) = _alone(shell, {"command": "sleep 2.6; echo done", "call": "act_slow"})
    assert before["still_running"] is True
    # what still runs goes on there, and the calls run in the shell that takes its place
    first, second = _together(shell, "echo a", "echo b")
    assert first["text"].startswith("a\n[exit code: 0]")
    assert "still runs" in first["text"] and "background command 1;" in first["text"]
    assert second["text"].startswith("b\n[exit code: 0]")
    running = "\n[running in the background: 1 (sleep 2.6; echo done), for "
    assert running in second["text"]
    # beside it they run at the same time, and its end is told once, whoever ends next
    slow, quick, last = _together(
        shell,
        {"command": "sleep 2.8; echo c", "timeout": 20},
        "echo d",
        {"command": "sleep 3.3; echo e", "timeout": 20},
    )
    assert [r["text"][:2] for r in (slow, quick, last)] == ["c\n", "d\n", "e\n"]
    assert running in quick["text"]
    ended = "\n[background command 1 (sleep 2.6; echo done) has ended with exit code 0 after "
    assert ended in slow["text"]
    assert "background" not in last["text"]
    facts = [r["background"] for r in (first, second, quick, slow, last)]
    assert [[f["state"] for f in told] for told in facts] == [
        ["running"], ["running"], ["running"], ["ended"], []
    ]  # fmt: skip
    assert {f["call"] for told in facts for f in told} == {"act_slow"}


@pytest.mark.invariant("INV-COD-44", "INV-COD-46")
def test_a_group_runs_at_the_same_time_also_beside_a_command_that_goes_on(shells):
    """The host gives a group the time of its longest call: one after another they would need
    the time of all."""
    shell = shells(no_output_seconds=0.3)
    (before,) = _alone(shell, "sleep 20")
    assert before["still_running"] is True
    began = time.monotonic()
    slow, middle, quick = _together(
        shell,
        {"command": "sleep 1.6; echo a", "timeout": 20},
        {"command": "sleep 1.3; echo b", "timeout": 20},
        "echo c",
    )
    assert time.monotonic() - began < 2.6
    assert _together.order == [2, 1, 0]
    assert [r["text"][:2] for r in (slow, middle, quick)] == ["a\n", "b\n", "c\n"]
    # that the command goes on beside them stands with the first call, as for calls alone; the
    # others say what runs
    moved = "[the command before this one still runs after "
    assert [moved in r["text"] for r in (slow, middle, quick)] == [True, False, False]
    for behind in (middle, quick):
        assert "\n[running in the background: 1 (sleep 20), for " in behind["text"]
    # and the shell is where the calls leave it
    assert _alone(shell, "echo $?")[0]["text"].startswith("0\n[exit code: 0]")


@pytest.mark.invariant("INV-COD-44", "INV-COD-46")
def test_a_group_is_not_run_when_the_command_before_it_finds_no_place(shells):
    """As single calls: one that runs is neither typed into nor stopped."""
    shell = shells(no_output_seconds=0.3, background_commands=1)
    _alone(shell, {"command": "sleep 20", "background": True}, "read said; echo $said")
    answers = _together(shell, "echo a", "echo b")
    assert [r["outcome"] for r in answers] == ["refused"] * 2
    for answer in answers:
        assert answer["text"].startswith(
            "[this command was not run: 1 commands run in the background, which is the most; "
        )
    (typed,) = _alone(shell, {"command": "hello", "is_input": True})
    assert typed["text"].startswith("hello\n[exit code: 0]")


@pytest.mark.invariant("INV-COD-44", "INV-COD-45")
def test_a_long_output_of_a_call_of_a_group_is_kept_whole_in_a_file_of_its_own(shells):
    shell = shells()
    answers = _together(shell, "seq 1 900", "echo short", "seq 5000 5900")
    files = [
        re.search(r"the whole output is in (\S+) \.\.\.", r["text"]) for r in answers
    ]
    assert files[1] is None
    for (first, last), found in (((1, 900), files[0]), ((5000, 5900), files[2])):
        whole = "".join(f"{n}\n" for n in range(first, last + 1))
        assert Path(found[1]).read_text() == whole


@pytest.mark.invariant("INV-COD-44")
def test_a_command_that_is_alone_among_views_keeps_the_rights_of_a_call_of_its_own(
    shells,
):
    shell = shells(no_output_seconds=0.3)
    (result,) = _together(shell, "sleep 0.8; echo done")
    assert result["still_running"] is True
    (rest,) = _alone(shell, "")
    assert rest["still_running"] is True or rest["text"].startswith("done\n")


@pytest.mark.invariant("INV-COD-44")
def test_a_group_leaves_no_descriptor_open(shells):
    shell = shells()
    _together(shell, "echo a", "echo b")
    before = sorted(os.listdir("/proc/self/fd"))
    for _ in range(3):
        _together(shell, "echo a", "sleep 0.1; echo b", "false", "seq 1 900")
    assert sorted(os.listdir("/proc/self/fd")) == before


# --- Core's part: one reply, its answers and its record -------------------------------------------

VIEW_A = ("file_editor", {"command": "view", "path": "/workspace/a.py"})
VIEW_B = ("file_editor", {"command": "view", "path": "/workspace/b.py"})
REPLY = [
    ("terminal", {"command": "ls"}),
    VIEW_A,
    ("terminal", {"command": "git diff"}),
    ("terminal", {"command": "make test"}),
    VIEW_B,
    ("terminal", {"command": "cat a.py"}),
]


def _named(tool, arguments):
    """An answer that names its call, with output that came before it for a command."""
    name = arguments.get("path") or arguments["command"]
    if tool == "terminal":
        yield {"type": "output", "data": f"out of {name}\n"}
    yield agent._result(f"answer to {name}")


def _calls(frames):
    """The frames of the calls: what each says, and of which Action."""
    return [(f["type"], f["action_id"]) for f in agent._coding_frames(frames)]


def _told(db, bundle):
    return [m.content for m in agent._tool_messages(db, bundle.thread.id)]


@pytest.mark.invariant("INV-COD-44", "INV-COD-05")
def test_reads_of_a_reply_go_to_the_session_together_and_everything_keeps_its_order(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_CALLS_TOGETHER", raising=False)
    double, bundle = sandbox(answer=_named), agent._bundle(db, make)
    frames, run, engine = agent._play(db, bundle, [("calls", REPLY), ("answer",)])
    assert agent._status(run) == "completed"
    names = [
        "ls",
        "/workspace/a.py",
        "git diff",
        "make test",
        "/workspace/b.py",
        "cat a.py",
    ]

    # two requests for the reads on either side of the test run, which has one of its own
    assert [[call.tool for call in group] for group in double.groups] == [
        ["terminal", "file_editor", "terminal"],
        ["file_editor", "terminal"],
    ]
    asked = [
        call.arguments.get("path") or call.arguments["command"] for call in double.calls
    ]
    assert asked == names
    # one token names every Action of a group, and Core admits them at once
    actions = db.query(Action).filter(Action.tool_name.in_(("terminal", "file_editor")))
    actions = {a.tool_call_id: a for a in actions}
    ids = [actions[f"call_0_{place}"].id for place in range(6)]
    first, second = double.groups
    for group, expected in ((first, ids[:3]), (second, ids[4:])):
        claims, admitted = group[0].claims, group[0].admitted
        assert claims["action_ids"] == admitted["action_ids"] == expected
        assert "action_id" not in claims and "action_id" not in admitted
        assert claims["sub"] == f"run_{run.id}"
        assert claims["exp"] - claims["iat"] == coding_tool.TOKEN_SECONDS
    assert double.calls[3].claims["action_id"] == ids[3]

    # the last call of a group answered first, and yet each call's frames and answer follow the
    # ones of the call before it
    output = {0, 2, 3, 5}
    assert _calls(frames) == [
        (kind, ids[place])
        for place in range(6)
        for kind in ("coding_call", "coding_output", "coding_result")
        if kind != "coding_output" or place in output
    ]
    assert _told(db, bundle) == [f"answer to {name}" for name in names]
    # and the record says of each call how many ran at once
    beside = [3, 3, 3, None, 2, 2]
    assert [db.get(Action, i).result.get("together") for i in ids] == beside
    assert [db.get(Action, i).status for i in ids] == ["completed"] * 6
    finished = [
        e.details
        for e in agent._events(db, run.id)
        if e.event_type == v.CODING_CALL_FINISHED
        and e.details["tool_name"] != v.CODING_CHECK
    ]
    assert [details.get("together") for details in finished] == beside


@pytest.mark.invariant("INV-COD-44", "INV-COD-46", "INV-COD-47", "INV-COD-48")
def test_a_group_shows_what_each_call_is_for_and_its_first_call_tells_of_a_new_session(
    db, make, sandbox, no_pause
):
    opened = {
        "session_opened": True,
        "guide": {"file": "AGENTS.md", "text": "Use tox."},
    }

    def answers(tool, arguments):
        new = arguments.get("note") == "look around"
        yield agent._result("found", **(opened if new else {}))

    sandbox(answer=answers)
    bundle = agent._bundle(db, make)
    look = {"command": "ls", "note": "look around"}
    view = {**VIEW_A[1], "note": "read the cart"}
    reply = ("calls", [("terminal", look), ("file_editor", view), VIEW_B])
    frames, run, engine = agent._play(db, bundle, [reply, reply, ("answer",)])

    frames = agent._coding_frames(frames)
    calls = [f.get("note") for f in frames if f["type"] == "coding_call"]
    assert calls == ["look around", "read the cart", None] * 2
    # the calls of the thread's first session are no news of it to each other; the next one is
    again = f"{coding_tool.TEXT_NEW_SESSION}\nfound"
    assert _told(db, bundle) == ["found"] * 3 + [again, "found", "found"]
    results = [f for f in frames if f["type"] == "coding_result"]
    assert [f.get("new_session") for f in results] == [None] * 3 + [True, None, None]
    # and what the repository tells agents came once, with the first
    assert ["guide" in f for f in results] == [True] + [False] * 5


@pytest.mark.invariant("INV-COD-44")
def test_the_operators_switch_runs_every_call_alone(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.setenv("CODING_CALLS_TOGETHER", "1")
    double, bundle = sandbox(answer=_named), agent._bundle(db, make)
    agent._play(db, bundle, [("calls", REPLY), ("answer",)])
    assert double.groups == [] and len(double.calls) == 6
    assert len(_told(db, bundle)) == 6


@pytest.mark.invariant("INV-COD-44")
def test_a_sandbox_of_an_older_release_gets_the_calls_one_after_another(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_CALLS_TOGETHER", raising=False)
    double, bundle = sandbox(answer=_named), agent._bundle(db, make)

    async def unknown(token, calls):
        raise coding_tool.CallsNotServed("no such route")
        yield

    monkeypatch.setattr(coding_tool, "stream_calls", unknown)
    frames, run, engine = agent._play(db, bundle, [("calls", REPLY[:3]), ("answer",)])
    assert agent._status(run) == "completed"
    assert _told(db, bundle) == [
        "answer to ls",
        "answer to /workspace/a.py",
        "answer to git diff",
    ]
    # each with a token of its own, as before
    ids = [call.claims["action_id"] for call in double.calls]
    assert len(set(ids)) == 3 and all(
        "action_ids" not in c.claims for c in double.calls
    )
    assert [i for kind, i in _calls(frames) if kind == "coding_result"] == ids


@pytest.mark.invariant("INV-COD-44")
def test_a_group_is_one_request_and_a_service_without_the_route_is_told_apart(
    monkeypatch,
):
    seen, answers = [], []

    def service(request):
        seen.append(request)
        return answers.pop(0)

    real = httpx.AsyncClient

    def client(**settings):
        assert settings["trust_env"] is False and settings["follow_redirects"] is False
        return real(transport=httpx.MockTransport(service), **settings)

    monkeypatch.setattr(coding_tool.httpx, "AsyncClient", client)
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox.test:8000/")
    calls = [
        coding_together.Member(tool, arguments, "c").request()
        for tool, arguments in (REPLY[0], VIEW_A)
    ]

    async def ask():
        return [message async for message in coding_tool.stream_calls("tok", calls)]

    lines = [{"type": "output", "call": 1, "data": "x"}, {"type": "result", "call": 1}]
    text = "\n".join(map(json.dumps, lines))
    answers.append(httpx.Response(200, text=text + "\n"))
    assert asyncio.run(ask()) == lines
    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == "http://sandbox.test:8000/ws/coding/calls"
    assert json.loads(request.content) == {"token": "tok", "calls": calls}
    # only a missing route says that nothing ran; every other refusal ends the calls
    answers.append(httpx.Response(404, json={"detail": "Not Found"}))
    with pytest.raises(coding_tool.CallsNotServed):
        asyncio.run(ask())
    for status in (403, 422, 500, 503):
        answers.append(httpx.Response(status))
        with pytest.raises(ValueError) as refused:
            asyncio.run(ask())
        assert not isinstance(refused.value, coding_tool.CallsNotServed)


@pytest.mark.invariant("INV-COD-44", "INV-COD-07")
def test_a_group_whose_session_breaks_off_keeps_the_answers_that_had_come(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_CALLS_TOGETHER", raising=False)

    def broken(calls):
        yield {**agent._result("third"), "call": 2}
        yield {"type": "output", "data": "half of the fir", "call": 0}
        yield {
            **agent._result("nobody's"),
            "call": 3,
        }  # and other places that no call has
        yield {**agent._result("nobody's"), "call": -2}
        yield {**agent._result("nobody's"), "call": True}
        yield agent._result("nobody's")
        raise httpx.ReadError("the sandbox is gone")

    double, bundle = sandbox(together=broken), agent._bundle(db, make)
    frames, run, engine = agent._play(db, bundle, [("calls", REPLY[:3]), ("answer",)])
    assert len(double.groups) == 1  # never tried again
    lost = coding_tool.TEXT_UNAVAILABLE
    assert _told(db, bundle) == [lost, lost, "third"]
    actions = db.query(Action).filter(Action.tool_call_id.isnot(None))
    found = {a.tool_call_id: (a.status, a.result["outcome"]) for a in actions}
    assert found == {
        "call_0_0": ("failed", "failed"),
        "call_0_1": ("failed", "failed"),
        "call_0_2": ("completed", "ok"),
    }


@pytest.mark.invariant("INV-COD-44")
def test_a_run_that_ends_during_a_group_gets_no_more_of_its_answers(
    db, make, sandbox, no_pause, monkeypatch
):
    monkeypatch.delenv("CODING_CALLS_TOGETHER", raising=False)
    double, bundle = sandbox(answer=_named), agent._bundle(db, make)

    seen = []

    def cancel(frame):
        seen.append(frame)
        if frame["type"] == "coding_result":
            agent._set(db, Run, bundle.run.id, status=StatusEnum.cancelled)

    with pytest.raises(asyncio.CancelledError):
        agent._play(db, bundle, [("calls", REPLY[:3]), ("answer",)], on_frame=cancel)
    db.expire_all()
    assert agent._status(db.get(Run, bundle.run.id)) == "cancelled"
    # the call that was being answered, and nothing of the two behind it
    kinds = [kind for kind, _ in _calls(seen)]
    assert kinds == ["coding_call", "coding_output", "coding_result"]
    assert len(_told(db, bundle)) <= 1 and len(double.groups) == 1


@pytest.mark.invariant("INV-COD-44", "INV-COD-07")
def test_calls_that_a_lost_worker_left_open_together_are_never_executed_again(
    db, make, sandbox, no_pause
):
    bundle = agent._bundle(db, make)
    lost = asyncio.run(open_session(bundle.run.id, budget=200)).session
    left = [
        agent._open_action(bundle, lost, "terminal", f"call_{n}", processing=n == 0).id
        for n in range(3)
    ]
    agent._set(
        db,
        agent.RunExecutionEpoch,
        lost.epoch_id,
        last_seen_at=int(time.time()) - agent.lease.stall_seconds() - 5,
    )
    frames, run, engine = agent._play(db, bundle, [("answer",)])
    assert sandbox.default.calls == []
    rows = [db.get(Action, action_id) for action_id in left]
    assert [row.status for row in rows] == ["failed"] * 3
    assert rows[0].result == {
        "outcome": "unknown",
        "detail": safe_errors.ACTION_OUTCOME_UNKNOWN,
    }


@pytest.mark.invariant("INV-COD-44")
def test_how_many_calls_ran_at_once_is_kept_only_as_a_number_within_its_bounds():
    def kept(value):
        action = SimpleNamespace(
            tool_name="terminal",
            turn_index=1,
            result={"outcome": "ok", "together": value},
        )
        return hooks.coding_call_facts(action).get("together")

    assert [kept(value) for value in (2, 8)] == [2, 8]
    assert [kept(value) for value in (1, 9, 0, -2, True, "3", 2.0, None)] == [None] * 8


# --- one admission for a group -------------------------------------------------------------------


def _group_claims(bundle, action_ids, **extra):
    claims = agent._claims(bundle.run.id, bundle.session.epoch_id, None, **extra)
    del claims["action_id"]
    return {**claims, "action_ids": action_ids}


def _opened(bundle, *operations):
    return [
        agent._open_action(
            bundle,
            bundle.session,
            "file_editor" if operation in ("view", "create") else "terminal",
            f"call_{operation}_{n}",
            operation=operation,
        ).id
        for n, operation in enumerate(operations)
    ]


@pytest.mark.invariant("INV-COD-44", "INV-COD-05")
@pytest.mark.invariant("PI-16")
def test_a_group_is_admitted_as_a_whole_or_not_at_all(db, make):
    bundle = agent._admission_bundle(db, make)
    reads = _opened(bundle, *["view", "command"] * 5)
    admitted = agent._admit(_group_claims(bundle, reads[:8]))
    assert admitted == {
        "owner_id": bundle.owner.id,
        "thread_id": bundle.thread.id,
        "run_id": bundle.run.id,
        "attempt_id": bundle.session.epoch_id,
        "action_ids": reads[:8],
        "mode": "build",
        "environment": "standard",
        "egress": {"network": "none"},
    }
    assert agent._admit(_group_claims(bundle, reads[:2]))["action_ids"] == reads[:2]

    denied = ("denied", 403)
    other = agent._admission_bundle(db, make)
    (elsewhere,) = _opened(other, "view")
    typed, reset, created = _opened(bundle, "input", "reset", "create")
    (over,) = _opened(bundle, "command")
    agent._set(db, Action, over, status="completed")
    a, b = reads[:2]
    for named in (
        [a],  # one call has a token of its own kind
        reads[:9],  # more than any operator allows
        [a, b, a],
        [a, "act_unknown"],
        [a, elsewhere],
        [a, over],
        [a, typed],
        [a, reset],
        [created, a],
        [a, ""],
        [a, 7],
        [a, {"b": 1}],
        [a, "x" * 65],
        f"{a},{b}",
        {a: b},
        None,
        [],
    ):
        assert agent._admit(_group_claims(bundle, named)) == denied, named
    both = {**_group_claims(bundle, [a, b]), "action_id": a}
    assert agent._admit(both) == denied
    # one call goes on as before, whatever its operation
    single = agent._claims(bundle.run.id, bundle.session.epoch_id, typed)
    assert agent._admit(single)["action_id"] == typed


@pytest.mark.invariant("INV-COD-44", "INV-COD-27")
def test_no_group_carries_a_command_past_the_owner_who_has_to_approve_it(db, make):
    bundle = agent._admission_bundle(db, make, mode="approve")
    (command,) = _opened(bundle, "command")
    # the rows come in the order of their random ids: the command stands between two views
    views = _opened(bundle, "view")
    while not min(views) < command < max(views):
        views = _opened(bundle, *["view"] * (len(views) + 1)) + views
    first, second = min(views), max(views)
    assert agent._admit(_group_claims(bundle, [first, second]))["mode"] == "build"
    refused = _group_claims(bundle, [first, second, command])
    assert agent._admit(refused) == ("denied", 403)


@pytest.mark.invariant("INV-COD-44", "INV-COD-05")
def test_a_group_of_an_attempt_that_is_over_runs_nothing_and_closes_its_session(
    db, make
):
    bundle = agent._admission_bundle(db, make)
    reads = _opened(bundle, "view", "command")
    claims = _group_claims(bundle, reads)
    agent._set(db, Run, bundle.run.id, status=StatusEnum.cancelled)
    kind, closed = agent._admit(claims)
    assert (kind, closed["reason"]) == ("closed", "cancelled")


@pytest.mark.invariant("INV-COD-44")
def test_the_sandbox_takes_only_an_answer_that_names_an_action_for_each_call(
    monkeypatch,
):
    answers = []

    class Client:
        async def post(self, path, **kwargs):
            return httpx.Response(200, json=answers.pop(0))

    @contextlib.asynccontextmanager
    async def connection():
        yield Client()

    monkeypatch.setattr(core_artifacts, "_connection", connection)
    base = {
        "owner_id": "owner_a",
        "thread_id": "thread_a",
        "run_id": "run_a",
        "attempt_id": "att_1",
        "mode": "plan",
        "environment": "standard",
        "egress": {"network": "none"},
    }

    def admit(calls, **answer):
        answers.append({**base, **answer})
        more = {"calls": calls} if calls > 1 else {}
        return asyncio.run(core_artifacts.admit_coding_call("token", **more))

    admitted = admit(3, action_ids=["act_1", "act_2", "act_3"])
    assert admitted["action_id"] == "act_1"
    assert admitted["action_ids"] == ("act_1", "act_2", "act_3")
    assert "action_ids" not in admit(1, action_id="act_1")
    for calls, answer in (
        (2, {"action_ids": ["act_1", "act_2", "act_3"]}),
        (3, {"action_ids": ["act_1", "act_2"]}),
        (2, {"action_ids": ["act_1", 2]}),
        (2, {"action_ids": ["act_1", ""]}),
        (2, {"action_ids": "ab"}),
        (2, {"action_id": "act_1"}),
        (1, {"action_ids": ["act_1", "act_2"]}),
    ):
        with pytest.raises(RuntimeError):
            admit(calls, **answer)


# --- the sandbox service and its route -----------------------------------------------------------


def _ask(coding, service, admission, *calls):
    """The service's answer to a group: (output by place, results by place, their order)."""
    output, results, order = {}, {}, []

    async def on_output(place, text):
        output[place] = output.get(place, "") + text

    async def on_result(place, result):
        assert place not in results
        order.append(place)
        results[place] = result

    asked = [
        {"directory": None, **call} if "tool" in call else {"tool": "terminal", **call}
        for call in calls
    ]
    admission = replace(
        admission, action_ids=tuple(f"act_{place}" for place in range(len(calls)))
    )
    coding.run(service.call_together(admission, asked, on_output, on_result))
    return output, [results[place] for place in range(len(calls))], order


def _run(command, **more):
    return {"tool": "terminal", "arguments": {"command": command, **more}}


def _look(path):
    return {"tool": "file_editor", "arguments": {"command": "view", "path": str(path)}}


@pytest.mark.invariant("INV-COD-44")
def test_the_service_runs_a_group_in_one_session_and_each_call_gets_its_own_answer(
    coding,
):
    service, admission = coding.default, agent._admission()
    tree = agent._tree(service, admission)
    made = {"command": "mkdir sub; mkfifo sub/x"}
    coding.run(service.call(admission, "terminal", made))
    # each of the two commands waits for the other
    output, results, order = _ask(
        coding,
        service,
        admission,
        {**_run("cd sub && cat x"), "directory": "sub"},
        _look(tree),
        _run("echo in >x; echo ${PWD##*/}; exit 3"),
    )
    assert order[0] == 1  # the editor answers a view at once
    assert [r["operation"] for r in results] == ["command", "view", "command"]
    assert [r["exit_code"] for r in results] == [0, None, 3]
    assert [r["outcome"] for r in results] == ["ok"] * 3
    assert output == {0: "in\n", 2: "sub\n"}
    assert results[1]["text"].endswith("/tree/sub/x\n")
    # the shell is where the calls leave it, and everything ran in the one session
    after = coding.run(service.call(admission, "terminal", {"command": "pwd"}))
    assert after["text"].startswith(f"{tree}/sub\n")
    (session,) = service.live_sessions()
    assert session.calls == 5
    assert [e[0] for e in service.events_seen] == ["coding_session_opened"]


@pytest.mark.invariant("INV-COD-44", "INV-COD-48")
def test_what_a_new_session_tells_comes_with_the_first_call_of_its_group(coding):
    """Whichever ends first, so that it stands where the same calls alone would have it."""
    service = coding.default
    guide = {"command": "echo 'Use tox.' >AGENTS.md"}
    coding.run(service.call(agent._admission(), "terminal", guide))
    coding.run(service.close_run("run_a", "run_ended"))
    calls = (_run("sleep 0.6; ls"), _run("pwd"))
    for new in (True, False):
        _, results, order = _ask(coding, service, agent._admission(run="run_b"), *calls)
        assert order == [1, 0]
        assert results[0]["session_opened"] is new
        assert [("guide" in result) for result in results] == [new, False]
        assert "session_opened" not in results[1]


@pytest.mark.invariant("INV-COD-44", "INV-COD-46")
def test_views_side_by_side_tell_once_that_a_command_in_the_background_has_ended(
    coding,
):
    service, admission = coding.default, agent._admission()
    slow = _run("sleep 2.3; (exit 3)", background=True)["arguments"]
    started = coding.run(service.call(admission, "terminal", slow))
    assert [told["state"] for told in started["background"]] == ["running"]
    time.sleep(1.2)
    view = _look(agent._tree(service, admission))
    _, results, _ = _ask(coding, service, admission, view, view)
    end = "[background command 1 (sleep 2.3; (exit 3)) has ended with exit code 3"
    assert [end in result["text"] for result in results] == [True, False]
    assert [told["exit_code"] for told in results[0]["background"]] == [3]


@pytest.mark.invariant("INV-COD-44", "INV-COD-06")
def test_a_slow_group_beside_a_command_that_runs_does_not_end_the_session(
    coding, monkeypatch
):
    """Three calls that each use up their time, beside a command of the call before: the host
    waits as long as for one of them, and nothing of the session is lost."""
    monkeypatch.setattr(coding_session, "CALL_GRACE_SECONDS", 2)
    service, admission = coding.default, agent._admission()
    slow = {"command": "echo here; sleep 30", "timeout": 1}
    before = coding.run(service.call(admission, "terminal", slow))
    assert before["still_running"] is True
    uses_it_up = _run("sleep 9", timeout=2)
    _, results, _ = _ask(coding, service, admission, *[uses_it_up] * 3)
    assert [result["outcome"] for result in results] == ["ok"] * 3
    stopped = "[stopped at the call's timeout of 2 s: it ran beside other calls; "
    assert [stopped in result["text"] for result in results] == [True] * 3
    after = coding.run(service.call(admission, "terminal", {"command": "echo on"}))
    assert after["text"].startswith("on\n")
    assert after["session_opened"] is False
    assert [e[0] for e in service.events_seen] == ["coding_session_opened"]


@pytest.mark.invariant("INV-COD-44", "INV-COD-42")
def test_a_group_as_a_runs_first_calls_notes_the_state_that_the_run_found(coding):
    """What only looks can still change something (git starts programs that a repository names),
    and a Run answers for all that it changed."""
    service = coding.default
    made = {"command": "echo x >made"}
    coding.run(service.call(agent._admission(), "terminal", made))
    coding.run(service.close_run("run_a", "run_ended"))

    def found(run, **more):
        admission = agent._admission(run=run, **more)
        _ask(coding, service, admission, _run("ls"), _run("pwd"))
        coding.run(service.close_run(run, "run_ended"))
        return service.store.found_state(admission.owner_id, admission.thread_id, run)

    assert found("run_p", mode="plan") is None  # nothing can change there
    assert len(found("run_b")) == 1


@pytest.mark.invariant("INV-COD-44")
def test_a_group_is_refused_as_a_whole_when_one_of_its_calls_is_no_look(coding):
    service, admission = coding.default, agent._admission()
    tree = agent._tree(service, admission)
    edit = {"command": "create", "path": str(tree / "new"), "file_text": "x"}
    for other in (
        {"tool": "file_editor", "arguments": edit},
        _run("ls", is_input=True),
        _run("", reset=True),
        _run("ls", background=True),
        _run("", background_id=1),
        {"tool": "terminal", "arguments": {}},
        {"tool": "file_editor", "arguments": {"command": "view"}},
    ):
        _, results, order = _ask(coding, service, admission, _run("touch made"), other)
        assert order == [0, 1]
        assert {r["text"] for r in results} == {coding_service.TEXT_PARAMETER}
        assert {r["outcome"] for r in results} == {"refused"}
    assert service.live_sessions() == []  # nothing was opened for it
    assert not tree.exists()


@pytest.mark.invariant("INV-COD-44")
def test_a_group_that_no_session_can_take_is_told_why_for_each_call(
    coding, monkeypatch
):
    service = coding.default
    calls = (_run("ls"), _run("pwd"))

    def answers(admission):
        _, results, _ = _ask(coding, service, admission, *calls)
        assert results[0] == results[1]
        return results[0]["outcome"], results[0]["text"]

    unavailable = ("failed", coding_service.TEXT_UNAVAILABLE)
    assert answers(agent._admission(environment="other")) == unavailable
    assert answers(agent._admission(mode="approve")) == unavailable
    # an explorer only reads, without a network and without git
    explorer = dict(run="run_x", parent_run_id="run_a")
    for more in ({"mode": "build"}, {"network": "allowlist"}, {"git": "fetch"}):
        found = answers(agent._admission(**{"mode": "plan", **explorer, **more}))
        assert found == unavailable
    monkeypatch.setattr(type(service), "ready", False, raising=False)
    assert answers(agent._admission()) == unavailable
    monkeypatch.undo()
    # another Run works in the workspace
    view = agent._view(service, agent._admission())
    coding.run(service.call(agent._admission(), "file_editor", view))
    busy = answers(agent._admission(run="run_b", attempt="att_9"))
    assert busy == ("refused", coding_session.TEXT_IN_USE)


@pytest.mark.invariant("INV-COD-44", "PI-16")
def test_a_group_that_waited_for_a_session_that_has_ended_runs_nothing(coding):
    service, admission = coding.default, agent._admission(action_ids=("act_1", "act_2"))
    coding.run(service.call(admission, "terminal", {"command": "true"}))
    (session,) = service.live_sessions()
    results = {}

    async def nothing(place, text):
        raise AssertionError(text)

    async def on_result(place, result):
        results[place] = result["outcome"], result["text"]

    async def go():
        calls = [{**_run(command), "directory": None} for command in ("ls", "pwd")]
        async with session.lock:
            waiting = asyncio.ensure_future(
                service.call_together(admission, calls, nothing, on_result)
            )
            await asyncio.sleep(0.05)
            session.closed_reason = "cancelled"
        await waiting

    coding.run(go())
    assert results == dict.fromkeys((0, 1), ("failed", coding_service.TEXT_ENDED))
    session.closed_reason = None  # its real end is the fixture's


@pytest.mark.invariant("INV-COD-44", "INV-COD-07")
def test_a_session_that_dies_during_a_group_ends_every_call_that_is_open(coding):
    service, admission = coding.default, agent._admission()
    _, results, _ = _ask(
        coding,
        service,
        admission,
        _look(agent._tree(service, admission)),
        _run("kill -9 $PPID; sleep 5"),
        _run("sleep 5"),
    )
    assert results[0]["outcome"] == "ok"  # it had answered
    for result in results[1:]:
        assert (result["outcome"], result["exit_code"]) == ("failed", None)
        assert result["text"] == coding_service.TEXT_UNAVAILABLE
    assert service.live_sessions() == []
    # the next call opens a new one
    again = coding.run(service.call(admission, "terminal", {"command": "echo on"}))
    assert again["text"].startswith("on\n")


@pytest.mark.invariant("INV-COD-44")
def test_what_the_guest_says_of_a_group_is_bounded_for_each_call():
    said = [
        {"type": "output", "data": "a" * 7, "call": 0},
        {"type": "output", "data": "b" * 20, "call": 1},
        {"type": "output", "data": "a" * 7, "call": 0},
        {"type": "output", "data": 5, "call": 1},
        {"type": "output", "data": "x", "call": 2},
        {"type": "output", "data": "x"},
        {"type": "output", "data": "x", "call": [0]},
        {"type": "output", "data": "x", "call": True},
        {"type": "result", "text": "second", "call": 1},
        {"type": "result", "text": "again", "call": 1},
        {"type": "output", "data": "late", "call": 1},
        {"type": "result", "text": "of an older request", "call": 0, "id": 0},
        {"type": "result", "text": "first", "call": 0},
    ]
    channel = coding_session.HelperChannel(SimpleNamespace())
    lines = iter(said)

    async def read(deadline):
        return {"id": 1, **next(lines)}

    async def write(data):
        return None

    channel._read, channel._write = read, write

    async def go():
        request = {"op": "together", "calls": []}
        return [
            (place, message.get("data") or message["text"])
            async for place, message in channel.exchange(
                request, calls=(0, 1), timeout=5, limit=10
            )
        ]

    assert asyncio.run(go()) == [
        (0, "a" * 7),
        (1, "b" * 10),
        (0, "a" * 3),
        (1, "second"),
        (0, "first"),
    ]


class _Service:
    """The service behind the route: it answers the last call first, and leaves one out."""

    ready = True

    def __init__(self, leaves_out=(), fails=False):
        self.asked, self.closed = [], []
        self.leaves_out, self.fails = leaves_out, fails

    async def call_together(self, admission, calls, on_output, on_result):
        self.asked.append((admission, calls))
        for place in reversed(range(len(calls))):
            if place not in self.leaves_out:
                await on_output(place, f"out {place}\n")
                await on_result(place, {"outcome": "ok", "text": f"answer {place}"})
        if self.fails:
            raise RuntimeError("/srv/secret: the guest died")

    async def close_run(self, run_id, reason, *, attempt_id=None):
        self.closed.append((run_id, reason, attempt_id))


@pytest.fixture
def route(monkeypatch):
    """The sandbox's route: ``route(service, admission)`` posts calls and gives the answer."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sandbox.routers import coding as routes

    app = FastAPI()
    app.include_router(routes.coding_router, prefix="/ws")
    client = TestClient(app)
    asked = []

    def post(service, *calls, admission=None, **body):
        async def admit(token, **more):
            asked.append((token, more))
            if isinstance(admission, Exception):
                raise admission
            return admission or dict(vars(agent._admission()))

        monkeypatch.setattr(routes, "service", lambda: service)
        monkeypatch.setattr(routes, "admit_coding_call", admit)
        answer = client.post(
            "/ws/coding/calls",
            content=json.dumps({"token": "t", "calls": calls, **body}),
        )
        lines = [json.loads(line) for line in answer.text.splitlines() if line]
        return answer.status_code, lines

    post.asked, post.unavailable = asked, routes.TEXT_UNAVAILABLE
    return post


@pytest.mark.invariant("INV-COD-44")
def test_the_route_admits_a_group_once_and_names_the_call_in_every_line(route):
    service = _Service()
    calls = [{**_run("cd a && ls"), "directory": "a"}, _look("/workspace/b")]
    status, lines = route(service, *calls)
    assert status == 200
    assert route.asked == [("t", {"calls": 2})]
    ((admission, taken),) = service.asked
    assert taken == [calls[0], {**calls[1], "directory": None}]
    assert (admission.owner_id, admission.attempt_id) == ("owner_a", "att_1")
    assert lines == [
        {"type": "output", "call": 1, "data": "out 1\n"},
        {"type": "result", "call": 1, "outcome": "ok", "text": "answer 1"},
        {"type": "output", "call": 0, "data": "out 0\n"},
        {"type": "result", "call": 0, "outcome": "ok", "text": "answer 0"},
    ]


@pytest.mark.invariant("INV-COD-44")
def test_the_route_answers_every_call_whatever_becomes_of_the_service(route):
    def told(service):
        status, lines = route(service, _run("ls"), _run("pwd"), _run("id"))
        assert status == 200 and "/srv/secret" not in json.dumps(lines)
        found = {li["call"]: li["text"] for li in lines if li["type"] == "result"}
        assert len(found) == sum(li["type"] == "result" for li in lines) == 3
        return [found[place] for place in range(3)]

    lost = route.unavailable
    assert told(_Service(leaves_out=(0, 2))) == [lost, "answer 1", lost]
    assert told(_Service(leaves_out=(1,), fails=True)) == ["answer 0", lost, "answer 2"]
    assert told(None) == [lost] * 3
    assert told(SimpleNamespace(ready=False)) == [lost] * 3


@pytest.mark.invariant("INV-COD-44")
def test_the_route_runs_nothing_of_a_group_that_is_not_whole_or_not_admitted(route):
    service, one = _Service(), _run("ls")
    for calls in (
        [],
        [one],
        [one] * 9,
        [one, _run("ls") | {"tool": "check"}],
        [one, 5],
    ):
        assert route(service, *calls)[0] == 422
    assert route(service, one, {**one, "directory": "d" * 4097})[0] == 422
    assert route(service, one, one, token="")[0] == 422
    assert route(service, one, _run("x" * (4 * 1024 * 1024)))[0] == 413
    assert route.asked == []  # Core was not even asked
    assert route(service, one, one, admission=RuntimeError("no answer"))[0] == 503
    superseded = core_artifacts.CodingRefusal(
        run_id="run_a", attempt_id="att_0", reason="attempt_superseded"
    )
    assert route(service, one, one, admission=superseded)[0] == 403
    assert service.closed == [("run_a", "attempt_superseded", "att_0")]
    assert service.asked == []
    assert route(service, *[one] * 8)[0] == 200


# --- Core and the sandbox service with nothing in the place of either -----------------------------


@pytest.fixture
def joined(coding, monkeypatch):
    """Core's client, the sandbox's route and service with a real shell, and Core's admission,
    joined in memory: what one side hands to the other is what the other gets. Every double
    above stands on one side of this seam, so it can't see a value that is lost on the way.
    """
    from fastapi import FastAPI
    from sandbox.routers import coding as routes

    monkeypatch.setenv("SANDBOX_AUTH_SECRET", agent.SECRET)
    monkeypatch.setenv("SANDBOX_SERVER_URL", "http://sandbox.test")
    monkeypatch.delenv("CODING_CALLS_TOGETHER", raising=False)
    monkeypatch.setattr(coding_tool, "notify_sessions_closed", lambda *a, **kw: None)
    monkeypatch.setattr(routes, "service", lambda: coding.default)
    app, real, passed = FastAPI(), httpx.AsyncClient, []
    app.include_router(routes.coding_router, prefix="/ws")

    def core(request):
        token = json.loads(request.content)["token"]
        claims = agent.jwt.decode(token, agent.SECRET, algorithms=["HS256"])
        return httpx.Response(200, json=agent._admit(claims))

    @contextlib.asynccontextmanager
    async def connection():
        transport = httpx.MockTransport(core)
        async with real(transport=transport, base_url="http://core") as client:
            yield client

    async def serve(path, body):
        transport = httpx.ASGITransport(app=app)
        async with real(transport=transport, base_url="http://sandbox.test") as client:
            return await client.post(path, content=body)

    async def sandbox_host(request):
        # the service lives in a loop of its own, as in a process of its own
        passed.append(request.url.path)
        served = serve(request.url.path, request.content)
        answer = await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(served, coding.loop)
        )
        return httpx.Response(answer.status_code, content=answer.content)

    monkeypatch.setattr(core_artifacts, "_connection", connection)
    monkeypatch.setattr(
        coding_tool.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(sandbox_host), **kw),
    )
    host = threading.Thread(target=coding.loop.run_forever)
    host.start()
    yield passed
    coding.loop.call_soon_threadsafe(coding.loop.stop)
    host.join()


@pytest.mark.invariant("INV-COD-27", "INV-COD-46")
def test_a_yes_that_comes_after_the_session_has_closed_runs_nothing_in_another_folder(
    db, make, coding, joined, no_pause, monkeypatch
):
    service = coding.default
    bundle = agent._bundle(db, make, mode="approve")
    tree = agent._tree(
        service, agent._admission(bundle.owner.id, bundle.thread.id, bundle.run.id)
    )
    late = "rm -rf ./*"

    def decide(frame):
        if frame["command"] == late:  # the owner comes back when the session has closed
            (session,) = service.live_sessions()
            idle = session.last_call_at + service.settings.idle_seconds + 1
            closed = service.sweep(now=idle)
            asyncio.run_coroutine_threadsafe(closed, coding.loop).result(30)
            assert session.closed_reason == "idle"
        return "approve"

    # the first two in one reply, so the model wrote the second before it read anything
    prepare = "mkdir build && touch mine build/old && cd build"
    then = ["pwd; ls -1", "cd build && rm -rf ./*"]
    script = [
        ("calls", [("terminal", {"command": command}) for command in (prepare, late)])
    ] + [("call", "terminal", {"command": command}) for command in then]
    _, _, waiting = agent._approve_play(db, bundle, script, decide, monkeypatch)
    assert [wait.frame["command"] for wait in waiting] == [prepare, late, *then]
    _, refused, looked, _ = _told(db, bundle)[:4]
    assert refused.startswith(coding_tool.TEXT_NEW_SESSION)
    assert "This command was not run" in refused
    # nothing was removed where the new shell stands, and then only what was meant
    assert looked.startswith(f"{tree}\nbuild\nmine\n[exit code: 0]")
    assert sorted(path.name for path in tree.rglob("*")) == ["build", "mine"]


@pytest.mark.invariant("INV-COD-44", "INV-COD-05", "INV-COD-07")
def test_a_run_of_core_gets_its_group_from_the_sandbox_itself(db, make, coding, joined):
    service, bundle = coding.default, agent._bundle(db, make)
    tree = agent._tree(
        service, agent._admission(bundle.owner.id, bundle.thread.id, bundle.run.id)
    )
    reads = [
        ("terminal", {"command": "echo one"}),
        ("file_editor", {"command": "view", "path": str(tree)}),
        ("terminal", {"command": "cat nowhere"}),
    ]
    _, run, _ = agent._play(
        db, bundle, [("calls", reads), ("calls", reads[:1]), ("answer",)]
    )
    assert agent._status(run) == "completed", run.last_error
    # the group, the call alone, and the platform's question what has changed
    assert joined == ["/ws/coding/calls", "/ws/coding/call", "/ws/coding/call"]
    one, folder, missing, alone = _told(db, bundle)
    for told in (one, alone):
        assert told.startswith("one\n[exit code: 0]")
    assert "No such file" in missing and "[exit code: 1]" in missing
    assert folder == helper.TEXT_EMPTY_FOLDER
    actions = db.query(Action).filter(Action.tool_name.in_(("terminal", "file_editor")))
    assert {agent._status(action) for action in actions} == {"completed"}
