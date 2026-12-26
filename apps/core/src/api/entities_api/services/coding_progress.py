"""A coding Run that goes in circles is stopped, and no other (spec 016, INV-COD-54).

A turn with calls brings nothing new when each of them was made before in its Run with the same
result, and the model can still read that earlier result: since the last change of a file that had
not been made before, since the newest message of the owner, and not left out or summarised to
save room. After ``REMIND`` such turns in a row the model is told; after ``STOP`` no further call
is sent and the Run fails with ``safe_errors.TASK_LOOPING``. One turn with anything new begins the
count again, so a Run that moves on is never stopped by this, however long it takes and whatever
it costs: nothing here reads a clock or a price.

Waiting is counted on its own, for a long build or test run is waited for with the same call
again and again. A line that no command had printed yet is something new; the same lines again
are not. A wait that brings nothing (no output, only lines printed before, or a look after a
``sleep`` that shows what it showed) neither adds to nor
ends the count of repeated calls. The model is told after ``WAIT_REMIND`` of them since anything
new, and the Run is stopped after ``WAIT_STOP``.

A call is the same whatever the model writes in its note or gives as its timeout, and with or
without a ``sleep`` before it. A change of the task list counts neither way.

It reads the thread's messages and nothing else, so a worker that takes a Run over, and a client
that answers a call of its own, count alike. What a model writes beside its calls is not compared.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_condensation as condensation
from src.api.entities_api.services import coding_tool
from src.api.entities_api.utilities.safe_errors import TASK_LOOPING, SafeError

#: Turns in a row with nothing new after which the model is told, and again at each multiple.
REMIND = 5
#: Turns in a row with nothing new after which the Run is stopped.
STOP = 15
#: The same for turns that only waited, counted since anything new.
WAIT_REMIND = 10
WAIT_STOP = 40
#: How much of a repeated call the line that ends a Run shows.
SHOWN = 200

#: What the newest result says to the model once it repeats itself.
NOTE = (
    "[the last {turns} steps made only calls that had been made before, with the same results: do "
    "not make them again. Try another way, or reply without a tool call and say what is in the "
    "way. After {stop} such steps in a row the task is stopped.]"
)
#: The same once it has waited for a while.
WAIT_NOTE = (
    "[you have waited {turns} times and nothing new has come. If the command only needs more time, "
    "wait with a longer timeout; if it hangs, stop it with reset and try another way. After {stop} "
    "such waits the task is stopped.]"
)
#: What stands below the reply of a Run that was stopped, for its owner.
STOPPED = (
    "Stopped: the last {turns} steps made only calls that had been made before, with the same "
    "results, so more steps would not have helped.{call} The files are kept. Say what to try next, "
    "or continue the task."
)
WAITED = (
    "Stopped: the task waited {turns} times and nothing new came, so what it waited for seemed to "
    "hang.{call} The files are kept. Say what to try next, or continue the task."
)
REPEATED = " The call repeated last: {call}."

#: What differs between two runs of one command and says nothing new: how long it took, when it
#: was, where something lay in memory, and the names that are made up for temporary files and for
#: the whole text of a long output.
_VOLATILE = re.compile(
    r"\bduration_ms:? [0-9.]+"
    r"|\b[0-9]+(?:\.[0-9]+)?\s?(?:ms|s|sec|secs|seconds?|minutes?|min)\b"
    r"|\b[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:[.,][0-9]+)?)?"
    r"(?:Z|[+-][0-9]{2}:?[0-9]{2})?"
    r"|\b[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:[.,][0-9]+)?\b"
    r"|\b0x[0-9a-fA-F]{6,}\b"
    r"|(?<=pytest-)[0-9]+"
    r"|(?<=pd-output/)[0-9]+"
    r"|(?<=/tmp/tmp)\.?[A-Za-z0-9_]{6,}"
)
#: How the sandbox says that a command had not finished when its call returned. A call that got
#: no output begins with it.
_RUNNING = "[still running after "
#: The sandbox's own line where it left out the middle of a long output.
_OMITTED = re.compile(r"\[\.\.\. [0-9,]+ characters omitted.*\]")
_SLEEPS = re.compile(r"\bsleep\s+[0-9.]")

#: What of a call's arguments says nothing of what it does: the model's words for whoever follows
#: the work, and how long the call may take.
_ASIDE = ("note", "timeout")
#: A pause in a command: it changes when the command looks, not what it looks at.
_PAUSE = re.compile(r"\bsleep\s+[0-9.]+[smhd]?\s*(?:;|&&|\n)?")

#: What a call brought: nothing that was not there, time for a command, or something new; or, of
#: a change of the task list, which is no part of the work, nothing either way.
_SAME, _WAIT, _NEW, _ASIDE_CALL = range(4)


class Looping(SafeError):
    """A coding Run that goes in circles: no further call is sent (INV-COD-54)."""

    def __init__(self, turns: int, call: str, waited: bool = False) -> None:
        super().__init__(TASK_LOOPING)
        self.turns, self.call, self.waited = turns, call, waited

    def line(self) -> str:
        """What the Run's owner reads below its last reply."""
        call = REPEATED.format(call=self.call) if self.call else ""
        return (WAITED if self.waited else STOPPED).format(turns=self.turns, call=call)

    def details(self) -> str:
        """What is kept with the Run that failed."""
        if self.waited:
            return f"{self.turns} steps only waited, and nothing new came of them."
        return (
            f"{self.turns} turns in a row made only calls that had been made, with the same "
            "results."
        )


@dataclass(frozen=True)
class Progress:
    """How a Run has moved up to its newest turn of calls: the turns in a row that only repeated
    calls, the waits that brought nothing since anything new, what its model is told after each
    turn (by the id of the turn's message), and the call that was repeated last."""

    turns: int = 0
    waits: int = 0
    after: Mapping[str, str] = field(default_factory=dict)
    call: str = ""

    def stop(self) -> Optional[Looping]:
        """Why no further call is sent, or None."""
        if self.turns >= STOP:
            return Looping(self.turns, self.call)
        if self.waits >= WAIT_STOP:
            return Looping(self.waits, self.call, waited=True)
        return None


def note(turns: int) -> Optional[str]:
    """What the result of a turn says after ``turns`` in a row with nothing new, or None."""
    if not turns or turns % REMIND:
        return None
    return NOTE.format(turns=turns, stop=STOP)


def wait_note(waits: int) -> Optional[str]:
    """The same after ``waits`` turns that only waited."""
    if not waits or waits % WAIT_REMIND:
        return None
    return WAIT_NOTE.format(turns=waits, stop=WAIT_STOP)


def read(
    conversation: condensation.Conversation,
    turns: Mapping[str, Any],
    memo: Optional[Dict[str, Any]] = None,
) -> Progress:
    """The Run's progress: ``turns`` holds the ids of its messages of calls. ``memo`` keeps what
    was made of each result, by its message's id, so that a long Run is not read anew each time.
    """
    memo = {} if memo is None else memo
    items = conversation.items
    # What stands at or before this position is not before the model in its own words any more.
    unseen = max(
        conversation.covered,
        conversation.position.get(conversation.state.mask_id, -1),
    )
    seen: Dict[str, int] = {}  # a call with its result: where its newest answer stands
    changes: Set[str] = set()  # the calls that changed a file, with their results
    asked: Set[str] = set()  # the calls, whatever came of them
    printed: Dict[str, int] = {}  # a line a command printed: where it was shown last
    after: Dict[str, str] = {}
    count, waits, repeated = 0, 0, ""
    for position, item in enumerate(items):
        if item.steering:  # the owner said something new
            seen.clear()
            changes.clear()
            asked.clear()
            printed.clear()
            count, waits, repeated = 0, 0, ""
            continue
        if item.id not in turns:
            continue
        answers = _answers(items, position)
        calls = condensation.calls_of(item.payload)
        if not calls or _platforms(item.payload, answers):
            continue
        brought, shown = [], ""
        end = position + len(answers)
        for (tool, arguments), answer in zip(calls, _in_order(item.payload, answers)):
            # An explorer's report is a model's own words and never the same twice: a task that
            # was given to explorers before is the same, whatever came of it.
            result = "" if tool == v.CODING_EXPLORE else _result(answer, memo)
            key, call = _key(tool, arguments, result), _key(tool, arguments, "")
            said = _content(answer)
            lines = _lines(tool, answer, memo)
            if _awaits(tool, arguments) and _RUNNING in said:
                # A wait for a command that still runs: a line not printed before is new.
                kind = _NEW if _says_new(lines, printed, unseen) else _WAIT
            elif coding_tool.changes_a_file(tool, arguments):
                kind = _SAME
                if key not in changes:
                    # The files are not what they were: everything may be asked anew.
                    changes.add(key)
                    seen.clear()
                    asked.clear()
                    printed.clear()
                    kind = _NEW
            elif _sleeps(tool, arguments) and said.startswith(_RUNNING):
                # A nap that has not ended yet: of a command made before, it is a wait.
                kind = _WAIT if call in asked else _NEW
            elif (earlier := seen.get(key)) is None or earlier <= unseen:
                kind = _ASIDE_CALL if tool == coding_tool.TASK_TRACKER else _NEW
            else:
                kind = _WAIT if _sleeps(tool, arguments) else _SAME
            brought.append(kind)
            seen[key] = end
            asked.add(call)
            printed.update(dict.fromkeys(lines, end))
            shown = shown or _shown(tool, arguments)
        if _NEW in brought:
            count, waits, repeated = 0, 0, ""
            continue
        if all(kind == _ASIDE_CALL for kind in brought):
            continue
        if _SAME in brought:
            count += 1
            line = note(count)
        else:
            waits += 1
            line = wait_note(waits)
        repeated = shown
        if line:
            after[item.id] = line
    return Progress(count, waits, after, repeated)


def _answers(items: List[condensation.Item], position: int) -> List[condensation.Item]:
    """The tool messages that follow a message of calls: ``Conversation`` puts every answer
    directly behind its call."""
    answers = []
    for item in items[position + 1 :]:
        if item.role != "tool":
            break
        answers.append(item)
    return answers


def _platforms(payload: Mapping[str, Any], answers: List[condensation.Item]) -> bool:
    """Whether the call is one that the platform made itself: its reading of the change before
    "done" or, in a thread of an earlier release, its run of the tests."""
    ids = _call_ids(payload) + [a.payload.get("tool_call_id") for a in answers]
    return any(str(i or "").startswith(condensation.PLATFORM_CALL) for i in ids)


def _call_ids(payload: Mapping[str, Any]) -> List[Any]:
    calls = payload.get("tool_calls") or ()
    return [call.get("id") for call in calls if isinstance(call, dict)]


def _in_order(
    payload: Mapping[str, Any], answers: List[condensation.Item]
) -> List[Optional[condensation.Item]]:
    """The answers in the order of the calls; None for a call without one."""
    ids = _call_ids(payload)
    by_id = {answer.payload.get("tool_call_id"): answer for answer in answers}
    if ids and all(i in by_id for i in ids):
        return [by_id[i] for i in ids]
    # Calls that were written as text have no ids: the answers come in their order.
    wanted = len(condensation.calls_of(payload))
    return (list(answers) + [None] * wanted)[:wanted]


def _content(answer: Optional[condensation.Item]) -> str:
    """What a result says."""
    if answer is None:
        return ""
    content = answer.payload.get("content")
    if isinstance(content, str):
        return content
    return json.dumps(content, sort_keys=True, default=str)


def _result(answer: Optional[condensation.Item], memo: Dict[str, str]) -> str:
    """What a result says, without what differs between two runs of one command."""
    if answer is None:
        return ""
    found = memo.get(answer.id)
    if found is None:
        found = memo[answer.id] = _digest(_VOLATILE.sub("#", _content(answer)))
    return found


def _lines(
    tool: Any, answer: Optional[condensation.Item], memo: Dict[str, Any]
) -> Tuple[str, ...]:
    """The lines a command printed, as far as its result shows them: without the sandbox's
    facts below a command that still runs and without what differs between two runs."""
    if tool != coding_tool.TERMINAL or answer is None:
        return ()
    found = memo.get(f"lines of {answer.id}")
    if found is None:
        said = _content(answer)
        if _RUNNING in said:
            said = said[: said.rfind(_RUNNING)]
        lines = (_VOLATILE.sub("#", line).strip() for line in said.split("\n"))
        found = memo[f"lines of {answer.id}"] = tuple(
            line for line in lines if line and not _OMITTED.fullmatch(line)
        )
    return found


def _says_new(lines: Tuple[str, ...], printed: Mapping[str, int], unseen: int) -> bool:
    """Whether a wait printed a line that no command had printed where the model can read it.
    A wait may begin and end within a line: a part of a known line is known there."""
    for n, line in enumerate(lines):
        if printed.get(line, -1) > unseen:
            continue
        known = [old for old, at in printed.items() if at > unseen]
        if n == 0 and any(old.endswith(line) for old in known):
            continue
        if n == len(lines) - 1 and any(old.startswith(line) for old in known):
            continue
        return True
    return False


def _awaits(tool: Any, arguments: Mapping[str, Any]) -> bool:
    """Whether a call sends nothing and only waits for a command that runs."""
    if tool != coding_tool.TERMINAL or arguments.get("reset"):
        return False
    command = arguments.get("command")
    return command is None or (isinstance(command, str) and not command.strip())


def _sleeps(tool: Any, arguments: Mapping[str, Any]) -> bool:
    """Whether a command lets time pass before it looks."""
    command = arguments.get("command")
    return (
        tool == coding_tool.TERMINAL
        and isinstance(command, str)
        and _SLEEPS.search(command) is not None
    )


def _key(tool: Any, arguments: Mapping[str, Any], result: str) -> str:
    """One call with what came of it: what it asks for, without the words beside it and without
    its pauses."""
    asked = {name: value for name, value in arguments.items() if name not in _ASIDE}
    command = asked.get("command")
    if tool == coding_tool.TERMINAL and isinstance(command, str):
        asked["command"] = _PAUSE.sub("", command).strip(" ;&\n")
    return _digest(
        f"{tool}\0{json.dumps(asked, sort_keys=True, default=str)}\0{result}"
    )


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _shown(tool: Any, arguments: Mapping[str, Any]) -> str:
    """The call as the owner is shown it: the tool and what it was asked, on one short line.
    Nothing for a call that asks nothing, as a wait."""
    asked: Tuple[Any, ...] = tuple(
        arguments.get(name) for name in ("command", "path", "query", "url")
    )
    said = " ".join(part for part in asked if isinstance(part, str))
    if not said.strip():
        return ""
    line = " ".join(f"{tool} {said}".split()).replace("`", "'")
    return f"`{line[:SHOWN]}{'…' if len(line) > SHOWN else ''}`"
