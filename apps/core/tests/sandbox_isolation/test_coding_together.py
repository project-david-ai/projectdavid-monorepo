"""Calls of one reply that run at the same time, in the real gVisor runtime (spec 016, INV-COD-44).

Which calls Core lets run beside each other, and what a group answers, is proven offline in
``tests/invariants/test_coding_together.py``. These probes show what depends on the runtime: that
the commands of a group each have a terminal of their own there, really run at the same time,
answer as they would alone, and leave nothing behind when one of them has to be stopped.
"""

from __future__ import annotations

import re
from dataclasses import replace

from .test_coding_sessions import (  # noqa: F401 - ``coding`` is the fixture
    OWNER,
    _admission,
    _lines,
    coding,
)


def _together(coding, admission, *calls) -> list[dict]:  # noqa: F811
    """The answers to a group: each call a command, with the folder of its ``cd``, or a view."""
    results: dict[int, dict] = {}

    async def on_output(_place, _text):
        return None

    async def on_result(place, result):
        results[place] = result

    # Core admits a group with an Action for each of its calls.
    admission = replace(
        admission, action_ids=tuple(f"act_probe_{place}" for place in range(len(calls)))
    )
    asked = [
        (
            call
            if isinstance(call, dict)
            else {"tool": "terminal", "arguments": {"command": call}, "directory": None}
        )
        for call in calls
    ]
    coding.run(coding.service.call_together(admission, asked, on_output, on_result))
    return [results[place] for place in range(len(calls))]


def _in(folder: str, command: str) -> dict:
    return {"tool": "terminal", "arguments": {"command": command}, "directory": folder}


def _view(path: str) -> dict:
    return {"tool": "file_editor", "arguments": {"command": "view", "path": path}}


def test_the_calls_of_a_group_run_at_the_same_time_gvisor(coding):  # noqa: F811
    admission = _admission("thread_together")
    made = "mkdir sub; echo bee > sub/b.txt; mkfifo /tmp/there /tmp/back; kept=5"
    before = coding.terminal(admission, f"{made}; ls -A /tmp")
    # the first two wait for each other: one after another, neither would end
    first, second, view, fourth, last = _together(
        coding,
        admission,
        "echo a >/tmp/there; cat /tmp/back",
        "cat /tmp/there; echo b >/tmp/back",
        _view("/workspace/sub/b.txt"),
        _in("sub", "cd sub && cat b.txt; echo $kept"),
        "pwd; exit 7",
    )
    assert (first["exit_code"], _lines(first)) == (0, ["b"]), first
    assert (second["exit_code"], _lines(second)) == (0, ["a"]), second
    assert view["text"].strip().endswith("bee"), view
    assert _lines(fourth) == ["bee", "5"], fourth
    assert (last["exit_code"], _lines(last)) == (7, ["/workspace/sub"]), last
    # the shell is where they would have left it one after another, and nothing else is left
    after = coding.terminal(admission, 'echo "$? $PWD $kept"; ls -A /tmp')
    assert _lines(after) == ["7 /workspace/sub 5", *_lines(before)], after


def test_a_command_of_a_group_that_does_not_end_is_stopped_gvisor(coding):  # noqa: F811
    admission = _admission("thread_stopped")
    silent, quick = _together(
        coding, admission, "echo begun; sleep 301 | cat", "echo ok"
    )
    assert (silent["exit_code"], silent["still_running"]) == (143, False), silent
    assert silent["text"].startswith(
        "begun\nTerminated\n[exit code: 143] [working directory: /workspace] "
        "[stopped after 5 s without"
    )
    assert (quick["exit_code"], _lines(quick)) == (0, ["ok"])
    left = coding.terminal(admission, "cat /proc/[0-9]*/comm | sort | uniq -c")
    assert "sleep" not in left["text"], left


def test_a_group_answers_as_the_same_calls_do_alone_gvisor(coding):  # noqa: F811
    admission = _admission("thread_same", mode="plan")
    build = _admission("thread_same", run="2")
    coding.terminal(
        build,
        "git init -q . && git config user.email a@b.invalid && git config user.name A && "
        "seq 1 4000 > numbers && mkdir -p src && for n in 1 2 3; do "
        'printf "def f$n():\\n    return $n\\n" > src/m$n.py; done && git add . && '
        "git commit -qm first && echo '# more' >> src/m1.py",
    )
    coding.run(coding.service.close_run(build.run_id, "run_ended"))
    calls = [
        "git log --oneline | wc -l; git status --short",
        "git diff",
        "rg -n 'def f' src | sort",
        "sed -n '1,3p' src/m2.py; ls -la src | wc -l",
        "find . -name '*.py' -not -path './.git/*' | sort | xargs cat",
        "cat numbers",
        "grep -c 9 numbers; grep nothing numbers",
        "ls nowhere",
    ]

    def told(results):
        return [
            (
                re.sub(r" \[duration[^]]*\]", "", r["text"]),
                r["exit_code"],
                r["truncated"],
            )
            for r in results
        ]

    alone = told([coding.terminal(admission, call) for call in calls])
    assert told(_together(coding, admission, *calls)) == alone
    assert [code for _text, code, _cut in alone] == [0, 0, 0, 0, 0, 0, 1, 2]
