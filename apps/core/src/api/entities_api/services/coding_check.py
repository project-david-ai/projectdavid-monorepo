"""What the check of a coding Run's work means for the Run (spec 016, contracts/work-check.md).

A Run that may change its workspace ends as completed only after the project's own tests ran on
what it made of it, and on what the Runs before it left without a check that passed (INV-COD-41).
The program that runs them is the sandbox's: it finds the test command in the project's files, runs
the tests on the work and, where one fails, on the state that the thread began with, and says what
happened (``check_guest.py``). Here is decided what follows: the Run ends, the model is sent back to
its work and told why, or, after ``RETURNS`` times, the Run ends as failed with a fixed text that
begins with "Not verified" (INV-COD-42).

Nothing here takes the model's word for a result. Its reply is read for two lines only, in which it
gives a reason where a test cannot decide; they excuse what they name and nothing else, and the
owner is shown them (INV-COD-43). Nothing that the tests said is stored with the Run's Actions or
its ledger (INV-COD-10): the thread has it, as it has every tool's answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional

from projectdavid_common.validation import StatusEnum

from src.api.entities_api.harness.recorder import status_text
from src.api.entities_api.services import coding_tool
from src.api.entities_api.utilities import safe_errors

#: The operations of the check's two calls, as their Actions keep them.
PLAN = coding_tool.PLAN_CHECK
RUN = coding_tool.CHECK
#: How often a Run is sent back to its work by the check before it ends as not verified; and one
#: that changed nothing itself, which its owner may only have asked something.
RETURNS = 5
RETURNS_IDLE = 1
#: How often the platform runs the tests for one end of a Run when it got no answer or could not
#: start them, which no reply of the model's changes, and how long it waits before the next try.
TRIES = 2
WAIT_SECONDS = 5
#: The outcomes of a call that was not carried out. A call whose outcome nobody knows counts as one
#: that may have changed the workspace.
NEVER_RAN = ("refused", "declined", "expired")
#: What a client is shown when the project has no test command, or when nothing has to run.
NO_COMMAND = "# no test command was found"
NOT_AGAIN = "# nothing was done since the last check of the platform"
COMMENT = "  # the platform checks the work"
#: What the platform's call is for, for whoever follows the work. The model is not sent the call,
#: only what it found (``coding_condensation.PLATFORM_CALL``).
NOTE = "Check that the work passes the project's tests"
SHOWN = 5

#: How much of the project's tests a passed check saw, as the client reads it in the frame that ends
#: the Run and in the check's record: all of those that ran, each counted and none left out; only a
#: part of them; none that was counted, for the command only ended well; or none, because only
#: documentation changed.
ALL, PART, UNCOUNTED, DOCUMENTATION = "all", "part", "uncounted", "documentation"
#: What stands first in the line below the reply of a Run whose check passed.
FIRST_WORDS = {
    ALL: "Checked by the platform",
    PART: "Checked in part by the platform",
    UNCOUNTED: "Run by the platform",
    DOCUMENTATION: "Checked by the platform",
}

#: The results of tests that would come out the same until something is done.
STANDING = (
    safe_errors.UNVERIFIED_FAILURES,
    safe_errors.UNVERIFIED_NO_NEW_TEST,
    safe_errors.UNVERIFIED_CHANGED_TESTS,
    safe_errors.UNVERIFIED_NOT_RUN,
)

#: The two lines in which a reply gives a reason, however they are marked up.
_LINE = r"^[\s>*_`#-]*{}[*_`]*[ \t]*[:\uff1a][*_` \t]*(\S.*)$"
_REASONS = {
    "no_new_test": re.compile(_LINE.format("no new tests?"), re.I | re.M),
    "changed_tests": re.compile(_LINE.format("changed tests?"), re.I | re.M),
}
#: A reason has to say something, in any language: a "none" or "n/a" is none, and neither is a list of
#: the files.
_SAYS = 8
_FILES = re.compile(r"`[^`]*`|(?a:[\w.@-]*[/\\][\w./\\@:\[\]-]*|\b[\w-]+\.\w+\b)")


def reasons(reply: str) -> Dict[str, bool]:
    """Which of the two reasons the reply gives."""
    given = {}
    for name, line in _REASONS.items():
        given[name] = any(
            sum(map(str.isalnum, _FILES.sub("", said))) >= _SAYS
            for said in line.findall(reply)
        )
    return given


@dataclass(frozen=True)
class Past:
    """What the Run's stored Actions say of the checks before this one."""

    #: A call that can change the workspace was made: without one there is nothing to check.
    worked: bool = False
    #: How often the check has sent the Run back to its work.
    returned: int = 0
    #: The tests of the last check brought the session to a limit: the next one leaves the whole
    #: suites out.
    ended: bool = False
    #: Why the last check did not pass, when nothing was done since then that can change it.
    stands: str = ""
    #: The first Run before this one whose work no check has passed: it is this one's to prove too.
    from_run: Optional[str] = None
    #: A check was made in this Run already.
    checked: bool = False
    #: Which state of the work the last check saw, if it passed.
    passed: str = ""
    #: How much of the tests that check saw.
    level: str = ALL
    #: Why the last check of this Run did not pass, "" where its owner did not let it run; None
    #: where it passed or none was made.
    unmet: Optional[str] = None
    #: A call that can change the workspace was made since the last check of this Run.
    since: bool = False
    #: The change of this Run was read once (``coding_review``): it is not read again.
    reviewed: bool = False


def past(run_id: str) -> Past:
    """What was done and checked so far: from the stored Actions, so that a new worker goes on
    counting, and the next Run of the thread goes on where one ended without a check that passed.
    """
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Run

    with SessionLocal() as db:
        run, found = db.get(Run, run_id), Past()
        for earlier in _open_before(db, run) if run is not None else ():
            left = _after_calls(db, earlier.id, found)
            # the owner may have named another test command since then
            same = _command(earlier) == _command(run)
            found = Past(
                stands=left.stands if same else "",
                passed=left.passed if same else "",
                level=left.level if same else ALL,
                from_run=found.from_run or (earlier.id if left.worked else None),
            )
        return _after_calls(db, run_id, found)


def _open_before(db: Any, run: Any) -> List[Any]:
    """The Runs of the thread, the oldest first, that could change its workspace and that came after
    the last one that ended as completed: what that one left has passed its check. The others have
    all ended, for a thread has one Run at a time."""
    from src.api.entities_api.models.models import Run

    before = (
        db.query(Run.id)
        .filter(
            Run.user_id == run.user_id,
            Run.thread_id == run.thread_id,
            Run.id != run.id,
        )
        .order_by(Run.created_at.desc())
    )
    left: List[Any] = []
    for (earlier_id,) in before.all():
        earlier = db.get(Run, earlier_id)
        declared = coding_tool.run_declaration(earlier) or {}
        if declared.get("mode") not in coding_tool.WRITE_MODES:
            continue
        if status_text(earlier.status) == StatusEnum.completed.value:
            break
        left.append(earlier)
    return left[::-1]


def _command(run: Any) -> Any:
    return (coding_tool.run_declaration(run) or {}).get("test_command")


def _after_calls(db: Any, run_id: str, found: Past) -> Past:
    """What the Run's own calls add to what was before it."""
    from src.api.entities_api.models.models import Action

    rows = (
        db.query(Action.function_args, Action.result)
        .filter(
            Action.run_id == run_id,
            Action.tool_name.in_(coding_tool.CODING_TOOL_NAMES),
        )
        .order_by(Action.turn_index, Action.triggered_at)
        .all()
    )
    for arguments, result in rows:
        operation = arguments.get("operation") if isinstance(arguments, dict) else None
        facts = result if isinstance(result, dict) else {}
        if operation == RUN and arguments.get("review") is True:
            # The reading of the change is no check of it: nothing that a check counts moves.
            found = replace(found, reviewed=True)
        elif operation == RUN:
            found = _after(found, facts, arguments.get("ahead") is True)
        elif operation != "view" and facts.get("outcome") not in NEVER_RAN:
            found = replace(found, worked=True, stands="", since=True)
    return found


def _after(found: Past, result: Mapping[str, Any], ahead: bool = False) -> Past:
    """One check's result added to what was before it; ``ahead``: no reply had asked for it."""
    kept = result.get("check")
    kept = kept if isinstance(kept, dict) else {}
    error, passed = kept.get("error"), kept.get("passed") is True
    return replace(
        found,
        # one that the platform made ahead of the end takes no try from the Run, nor does one that
        # it repeats for a fault of its own
        returned=found.returned
        + (
            not passed
            and not ahead
            and kept.get("ahead") is not True
            and kept.get("again") is not True
        ),
        ended=kept.get("ended") is True,
        stands=error if error in STANDING else "",
        checked=True,
        passed=str(kept.get("mark") or "") if passed else "",
        level=str(kept.get("checked") or ALL) if passed else ALL,
        unmet=None if passed else str(error or ""),
        since=False,
    )


def unproven(found: Past, stopped: bool = False) -> str:
    """What the owner reads below a Run that ended before anything showed that its work is right,
    for the last words of its model may claim more; "" where nothing is left to say. The Run's
    steps ran out, or it was ``stopped`` for going in circles (INV-COD-54).
    """
    if not found.worked:
        return ""
    steps = "the steps of this task"
    if found.unmet:
        why = found.unmet.removeprefix(safe_errors.UNVERIFIED)
        said = "the task was stopped" if stopped else f"{steps} are used up"
        said += ", and the last check of its work did not pass"
        said += f": {why}" if why else "."
        if found.since:
            said += " What was done after that check has not been checked."
    elif found.since or not found.checked or found.unmet == "":
        said = "the task was stopped" if stopped else f"{steps} ran out"
        said += " before the finished work was checked."
    else:
        return ""
    return f"Not verified by the platform: {said}"


def command_of(facts: Mapping[str, Any]) -> str:
    """The command that a client is shown, and that the model finds in its thread."""
    commands = [str(command) for command in facts.get("commands") or ()]
    return " && ".join(commands) + COMMENT if commands else NO_COMMAND


# -- what the check found ------------------------------------------------------------------------


#: What is said first where the Run changed nothing and the check is about what it found there.
EARLIER_WORK = (
    "Nothing was changed in answer to the last message, but the workspace holds earlier work that "
    "no check has passed."
)


@dataclass(frozen=True)
class Problem:
    """One thing that keeps the work from being done."""

    #: The fixed text with which the Run ends when it is never put right.
    error: str
    #: What is so, for the owner and the model.
    fact: str
    #: What the model can do about it.
    advice: str


@dataclass(frozen=True)
class Verdict:
    """What follows from a check."""

    problems: tuple[Problem, ...] = ()
    #: What ran and what it showed, in sentences that stand below the final reply.
    told: str = ""
    #: The output of the new failures, for the model.
    output: str = ""
    #: What the check's Action keeps for the next one.
    kept: Optional[Dict[str, Any]] = None
    #: A new attempt of the model changes nothing: the owner said no, or the check cannot run.
    final: bool = False
    #: How much of the tests a passed check saw.
    checked: str = ALL
    #: A fault of the platform's own cut the check short: another try of it may show the result,
    #: and nothing that the model does would.
    platform: bool = False

    @property
    def passed(self) -> bool:
        return not self.problems

    @property
    def error(self) -> str:
        return self.problems[0].error if self.problems else ""

    def ahead(self) -> str:
        """What the model reads of a check that no reply of its own has asked for."""
        begin = "The steps of this task run out soon, so the platform checked the work as it is"
        if self.passed:
            return (
                f"{begin}. The check passed. {self.told} If the task needs nothing more, reply now, "
                "without a tool call."
            )
        return self._found(
            f"{begin} and found:",
            "Put this right with the steps that are left, finish the task, and reply without a tool "
            "call: the check runs again then, and without a passing one the task ends as not "
            "verified.",
        )

    def _found(self, begin: str, go_on: str) -> str:
        lines = [begin]
        lines += [f"- {problem.fact} {problem.advice}" for problem in self.problems]
        if self.told:
            lines += ["", self.told]
        if self.output:
            lines += ["", self.output]
        return "\n".join([*lines, "", go_on])

    def answer(self, tries: int, own: bool = True) -> str:
        """What the model reads as the answer of the check, which it has had ``tries`` times.
        Without a change of its ``own`` in this Run it is not told to make one: its owner may have
        asked for something else than the work that is still open."""
        if self.passed:
            return f"The check of the platform passed. {self.told}"
        if not own:
            return self._found(
                f"{EARLIER_WORK} The platform checked it and found:",
                "If the user wants that work finished, go on with it, and reply without a tool call "
                "when it is done: the check runs again then. If the user asked for something that "
                "needs no change, change nothing and give your reply again: the task ends then, and "
                "the user is told that the earlier work is not verified.",
            )
        return self._found(
            "The task is not done yet. The platform checked the work and found:",
            "Go on with the task, and reply without a tool call when it is done: the check runs "
            f"again then. This was try {tries} of {RETURNS + 1}; without a passing one the task ends "
            "as not verified.",
        )

    def line(self, own: bool = True) -> str:
        """What stands below the reply that ends the Run, for the owner."""
        if self.passed:
            return f"{FIRST_WORDS[self.checked]}: {self.told}"
        facts = ["" if own else EARLIER_WORK, *(p.fact for p in self.problems)]
        said = " ".join(filter(None, [*facts, self.told]))
        return f"Not verified by the platform: {said}"


def again(verdict: Verdict) -> str:
    """What the model reads of a try that the platform's own fault cut short and that it repeats."""
    return f"{verdict.problems[0].fact} The platform runs them once more: nothing is to be done."


def standing(found: Past, given: Mapping[str, bool]) -> Optional[Verdict]:
    """The result of the last check, where nothing was done since then that can change it and the
    reply gives no reason either: the tests would only show it again."""
    if not found.stands or any(given.values()):
        return None
    what = found.stands.removeprefix(safe_errors.UNVERIFIED)
    fact = f"Nothing was done since the last check, so its result stands: {what}"
    return Verdict(
        problems=(Problem(found.stands, fact, "Its answer says what to do."),),
        kept={"passed": False, "error": found.stands},
    )


def proven(found: Past, plan: Mapping[str, Any]) -> bool:
    """Whether the last check has passed and the work is still what it saw: the tests would only
    show it again."""
    return bool(found.passed) and found.passed == plan.get("mark")


def verdict_of(
    result: Mapping[str, Any], given: Mapping[str, bool], ended: bool = False
) -> Verdict:
    """What follows from the session's answer to the run of the tests; ``ended`` when the one
    before it ended the session, so that this one left the whole suites out."""
    if result.get("outcome") == "refused":
        return _refused(result)
    if "check" not in result:
        return SESSION_ENDED if result.get("at_limit") is True else NO_RESULT
    return judge(result["check"], given, ended)


def _refused(result: Mapping[str, Any]) -> Verdict:
    """The sandbox did not take the call, for a reason in fixed words of its own."""
    why = f"The project's tests were not run. {result.get('text') or ''}".strip()
    problem = Problem(safe_errors.UNVERIFIED_NOT_RUN, why, "")
    return Verdict(problems=(problem,), kept={"passed": False})


def judge(facts: Any, given: Mapping[str, bool], ended: bool = False) -> Verdict:
    """What follows from the facts of a check, with the reasons that the reply gives."""
    if not isinstance(facts, Mapping) or facts.get("unavailable") is not False:
        return CANNOT_RUN
    suites = [
        suite for suite in facts.get("suites") or () if isinstance(suite, Mapping)
    ]
    stopped = _stopped(suites)
    # where all that is missing is a pytest that the project's Python does not have, installing it
    # is the owner's part, and further tries of the model would be paid for nothing
    missing = [_without_pytest(suite) for suite in suites if suite.get("unrun_all")]
    problems = [
        *_moved(facts),
        *(problem for suite in suites for problem in _new_failures(suite)),
        *stopped,
        *_silent(facts, suites),
        *(() if given.get("changed_tests") else _earlier_tests(suites)),
        # where a run stopped, nobody saw whether the tests of this task show it, and where the
        # project's own tests cannot run here, no test of this task would change the result
        *(
            ()
            if given.get("no_new_test") or stopped or missing
            else _no_test_of_its_own(facts, suites)
        ),
    ]
    if not problems and not any(_showed(suite) for suite in suites):
        # also where the reply says why a command's tests are gone: nothing has looked at the work
        problems = [NOTHING_RAN]
    # for the next check: why this one did not pass, or which state of the work has passed
    kept = {"error": problems[0].error} if problems else {}
    checked = ALL
    if not problems:
        checked = _how_much(facts, suites)
        # the record says it where the check did not see all: a client takes none for all
        kept = {} if checked == ALL else {"checked": checked}
        if facts.get("mark"):
            kept["mark"] = facts["mark"]
    said = {problem.fact for problem in problems}
    told = [text for text in _told(facts, suites, given, ended) if text not in said]
    return Verdict(
        problems=tuple(problems),
        told=" ".join(told),
        output=str(facts.get("output") or "").strip(),
        kept={"passed": not problems, **kept},
        checked=checked,
        final=bool(problems) and all(problem in missing for problem in problems),
    )


def _seen(suite: Mapping[str, Any]) -> str:
    """How much of one command's tests a passed check saw; nothing for a command that had none
    to run."""
    whole = suite.get("whole")
    if _believed(suite):
        return UNCOUNTED
    if _counted(whole) and whole.get("complete"):
        # earlier tests that the check could not run to their end were not all held against it
        earlier = [suite.get("replaced") or {}, suite.get("before") or {}]
        unseen = suite.get("unseen_count")
        unseen = unseen or any(ran.get("complete") is False for ran in earlier)
        unseen = unseen or suite.get("unloaded")
        unseen = unseen or suite.get("unrun")
        return PART if unseen else ALL
    ran = whole is not None or suite.get("near") or suite.get("before")
    return PART if ran or suite.get("left_out") else ""


def _how_much(facts: Mapping[str, Any], suites: List[Mapping[str, Any]]) -> str:
    """How much of the project's tests a passed check saw."""
    seen = {_seen(suite) for suite in suites} - {""}
    # nothing has looked at what the tests of a removed command were there for
    if facts.get("more") or any(suite.get("removed") for suite in suites):
        seen.add(PART)
    return seen.pop() if len(seen) == 1 else PART


def _names(names: Iterable[Any], count: int = 0) -> str:
    """A few names, and how many more there are; as they are marked in a text."""
    known = [str(name).replace("`", "'") for name in names]
    more = max(count, len(known)) - len(known[:SHOWN])
    said = ", ".join(f"`{name}`" for name in known[:SHOWN])
    return said + (f" and {more:,} more" if more and said else "")


def _tests(count: int) -> str:
    return "1 test" if count == 1 else f"{count:,} tests"


def _shown(suite: Mapping[str, Any]) -> str:
    folder = suite.get("directory")
    return f"`{suite.get('command')}`" + (f" in `{folder}`" if folder else "")


def _last(suite: Mapping[str, Any]) -> Mapping[str, Any]:
    """What the widest run of the command's tests showed."""
    return suite.get("whole") or suite.get("before") or suite.get("near") or {}


def _counted(ran: Any) -> bool:
    return (
        isinstance(ran, Mapping)
        and ran.get("counted") is True
        and ran.get("passed", 0) + ran.get("failed", 0) > 0
    )


def _believed(suite: Mapping[str, Any]) -> bool:
    """Whether a command that ends well and says nothing of its tests is taken at its word: when
    the project had it before the Run, or its owner named it, but no runner that always says how
    many ran (``counts``). That one was stopped before it could. Where the Run changed what the
    command does, its word counts only if the one before it ended well too."""
    ran = [suite[name] for name in ("before", "whole") if suite.get(name)]
    return (
        bool(ran)
        and all(run.get("code") == 0 and not run.get("counted") for run in ran)
        and suite.get("declared") != "run"
        and suite.get("counts") is not True
    )


def _showed(suite: Mapping[str, Any]) -> bool:
    """Whether the command showed tests that ran; where Python's own runner stood in for pytest,
    tests of the project's."""
    if suite.get("unrun_all"):
        return False
    return _believed(suite) or any(
        _counted(suite.get(name)) for name in ("whole", "before", "near")
    )


def _moved(facts: Mapping[str, Any]) -> List[Problem]:
    if not facts.get("moved"):
        return []
    return [
        Problem(
            safe_errors.UNVERIFIED_MOVED,
            "Files of the workspace changed while the tests ran, so the result does not count.",
            "Stop what still writes to the workspace, or wait for it, also in the background.",
        )
    ]


def _new_failures(suite: Mapping[str, Any]) -> List[Problem]:
    count = suite.get("new_count") or 0
    if not count:
        return []
    if suite.get("new"):
        verb = "fails, which it" if count == 1 else "fail, which they"
        fact = f"{_tests(count)} {verb} did not before this task: {_names(suite['new'], count)}."
    elif suite.get("shared"):
        fact = (
            f"More tests of {_shown(suite)} fail than before this task, and they share their "
            "names with ones that failed then."
        )
    else:
        code = _last(suite).get("code")
        how = (
            f"ends with exit code {code}"
            if code
            else "stops before its tests are through"
        )
        fact = f"{_shown(suite)} {how}, which it did not before this task."
    advice = (
        "Repair the work. Only where the task itself asks for another behaviour, change the "
        "test and say why in your reply, in a line `Changed tests: <why>`."
    )
    if suite.get("before") and not suite.get("whole"):
        fact += " The tests ran as they were before it."
        advice = (
            "The work has to pass the earlier tests as well. Only where the task itself asks for "
            "that change, say why in your reply, in a line `Changed tests: <why>`."
        )
    return [Problem(safe_errors.UNVERIFIED_FAILURES, fact, advice)]


def _stopped(suites: List[Mapping[str, Any]]) -> List[Problem]:
    """The commands whose run stopped at a failure, with tests behind it that did not run."""
    return [
        Problem(
            safe_errors.UNVERIFIED_NOT_RUN,
            f"{_shown(suite)} stopped at a failure, so the tests behind it did not run.",
            "Repair what fails. Where it failed before this task too, take out of the recipe or "
            "script behind the command what stops it there, and say why in your reply, in a line "
            "`Changed tests: <why>`.",
        )
        for suite in suites
        if suite.get("stopped")
    ]


def _silent(facts: Mapping[str, Any], suites: List[Mapping[str, Any]]) -> List[Problem]:
    """The tests that this work needs and that could not be run."""
    if not facts.get("commands"):
        return [
            Problem(
                safe_errors.UNVERIFIED_NO_TESTS,
                "No way to run tests was found in this project.",
                "Add tests for the work, and declare how they run where the project's tools look "
                "for it: a test file that pytest finds, or the test script in package.json.",
            )
        ]
    asked = [suite for suite in suites if _last(suite)]
    silent = [
        suite for suite in asked if not _showed(suite) and not suite.get("new_count")
    ]
    needed = [suite for suite in silent if suite.get("concerned")]
    if not needed and len(silent) < len(asked):
        return []
    return [
        (
            _without_pytest(suite)
            if suite.get("unrun_all")
            else Problem(
                safe_errors.UNVERIFIED_NOT_RUN,
                f"{_shown(suite)} showed no test that ran{_how_it_ended(suite)}.",
                _last(suite).get("full")
                and "Stop what else runs in the session, or let the tests need less memory."
                or suite.get("unrun")  # Python's own runner stands in for pytest
                and "pytest is not installed here: write the tests of this task "
                "as `unittest.TestCase` classes, which run without it."
                or "Install or repair what it needs, so that the project's tests run.",
            )
        )
        for suite in (needed or silent)[:1]
    ]


def _without_pytest(suite: Mapping[str, Any]) -> Problem:
    """Where Python's own runner stood in for pytest and ran none of the project's test files."""
    return Problem(
        safe_errors.UNVERIFIED_NOT_RUN,
        f"{_shown(suite)} ran none of the project's test files: pytest is not installed in this "
        "project's Python.",
        "Only the project's owner can put this right, by installing pytest where the tests run.",
    )


NOTHING_RAN = Problem(
    safe_errors.UNVERIFIED_NOT_RUN,
    "None of the project's tests ran.",
    "Add tests near the change that run by themselves.",
)


def _how_it_ended(suite: Mapping[str, Any]) -> str:
    ran = _last(suite)
    if ran.get("full"):
        return f" until {NO_MEMORY}"
    if ran.get("code") is None:
        return " until its time was up"
    if ran["code"] == 0:
        return ": it ended well and did not say that one ran"
    ended = f": it ended with exit code {ran['code']}"
    if suite.get("unseen_count"):
        return ended
    return f"{ended}, and not only because of the change"


def _earlier_tests(suites: List[Mapping[str, Any]]) -> List[Problem]:
    problems = []
    for suite in suites:
        failed = (suite.get("replaced") or {}).get("failed") or []
        if not failed and not suite.get("removed"):
            continue
        fact = (
            "The earlier version of tests that this task changed or removed fails now: "
            f"{_names(failed)}."
        )
        advice = (
            "If the task asks for the new behaviour, say why in your reply, in a line "
            "`Changed tests: <why>`. If it does not, make the earlier tests pass."
        )
        if suite.get("removed"):
            fact = f"This task removed every test of {_shown(suite)}."
            if failed:
                fact += f" Run as they were, these fail now: {_names(failed)}."
            advice = (
                "If the task asks for that, say why in your reply, in a line "
                "`Changed tests: <why>`. If it does not, restore them."
            )
        problems.append(Problem(safe_errors.UNVERIFIED_CHANGED_TESTS, fact, advice))
    return problems


def _no_test_of_its_own(
    facts: Mapping[str, Any], suites: List[Mapping[str, Any]]
) -> List[Problem]:
    added = [suite["added"] for suite in suites if suite.get("added")]
    advice = (
        "Add a test that fails without the change and passes with it, for each requirement that a "
        "test can show. If none can, say why in your reply, in a line `No new test: <why>`."
    )
    if any(tests.get("fail_before") for tests in added):
        return []
    if not facts.get("tests"):
        stray = facts.get("stray")
        if stray and not facts.get("commands"):
            # there are tests, and what is missing is told already: how they run
            return []
        fact = (
            f"No test command of the project runs the tests of this task: {_names(stray)}."
            if stray
            else "No test was added or changed, so none shows that the change works."
        )
    elif added and not any(tests.get("fail_before") is not False for tests in added):
        files = [name for tests in added for name in tests.get("files") or ()]
        fact = (
            "None of the tests of this task was seen to fail without the change and to pass with it: "
            f"{_names(files)}."
        )
    else:
        return []
    return [Problem(safe_errors.UNVERIFIED_NO_NEW_TEST, fact, advice)]


# -- what is told of the runs --------------------------------------------------------------------


def _counts(ran: Mapping[str, Any]) -> str:
    numbers = [f"{ran.get('passed') or 0:,} passed"]
    numbers += [
        f"{ran[name]:,} {name}" for name in ("failed", "skipped") if ran.get(name)
    ]
    return ", ".join(numbers)


NO_MEMORY = "the session had no more memory for it"


def _numbers(ran: Mapping[str, Any]) -> str:
    """How many tests ran and how they did, and what kept the others from it."""
    if ran.get("complete"):
        return _counts(ran)
    up = NO_MEMORY if ran.get("full") else "its time was up"
    if ran.get("code") is not None:
        up = f"it broke off with exit code {ran['code']}"
    return f"{_counts(ran)} after {ran.get('seconds'):,} s, when {up}"


def _before_told(suite: Mapping[str, Any], given: Mapping[str, bool]) -> str:
    """What this work changed of the tests that were there, and how the earlier ones did."""
    changed = (
        f"This task changed tests or what they run with: {_names(suite['config'])}"
    )
    if given.get("changed_tests"):
        return f"{changed}. The reason is in the reply."
    before = suite.get("before")
    if not before:
        return f"{changed}."
    did = _numbers(before)
    if not _counted(before):
        did = f"{_shown(suite)} ended with exit code {before.get('code')}"
        if before.get("code") is None:
            did = "none was seen to run"
    return f"{changed}. With that as it was before: {did}."


def _suite_told(suite: Mapping[str, Any], ended: bool = False) -> str:
    name, whole, near = _shown(suite), suite.get("whole"), suite.get("near")
    if suite.get("before") and not whole:
        if suite.get("new_count"):  # there was no need for more
            return ""
        said = f"{name}: the time was up before all tests ran as this task leaves them."
        if _counted(near):
            said += f" Those near the change: {_numbers(near)}."
        return said
    if isinstance(whole, Mapping):
        if _believed(suite):
            return f"{name} ended well, without saying how many tests ran."
        if not _counted(whole):
            beside = (
                f" The tests near the change: {_numbers(near)}."
                if _counted(near)
                else ""
            )
            if suite.get("new_count"):  # what is new about it is said already
                return beside.strip()
            return f"{name} showed no test that ran{_how_it_ended(suite)}.{beside}"
        parts = whole.get("parts") or 1
        said = f"{name}: {_numbers(whole)}"
        said += "" if whole.get("complete") else "; the rest did not run"
        if parts > 1:
            said += f" (in {parts:,} parts: the session has too little memory for all at once)"
        return said + "."
    if _counted(near):
        why = ", because the session ended when they did" if ended else ""
        return (
            f"{name}, only the tests near the change: {_numbers(near)}. The others did not run"
            f"{why}."
        )
    return f"{name} did not run: the time was up." if suite.get("left_out") else ""


def _unseen_told(suite: Mapping[str, Any], count: int) -> str:
    """Failures that are held against nobody, because nobody saw whether they are new."""
    unseen = "the check could not see whether"
    if not suite.get("unseen"):
        code = _last(suite).get("code")
        return f"{_shown(suite)} ends with exit code {code}, and {unseen} it did before this task."
    fail, they = ("fails", "it") if count == 1 else ("fail", "they")
    names = _names(suite["unseen"], count)
    return f"{_tests(count)} {fail}, and {unseen} {they} did before this task: {names}."


def _for_a_reason(suite: Mapping[str, Any], given: Mapping[str, bool]) -> Iterable[str]:
    """The changes of tests that stand only on what the reply says about them."""
    failed = (suite.get("replaced") or {}).get("failed")
    if suite.get("removed"):
        yield (
            f"This task removed every test of {_shown(suite)}, for the reason in the reply."
        )
    elif failed:
        yield (
            "Tests that this task changed fail in their earlier version, for the reason in the "
            f"reply: {_names(failed)}."
        )
    if suite.get("config"):
        yield _before_told(suite, given)


def _told(
    facts: Mapping[str, Any],
    suites: List[Mapping[str, Any]],
    given: Mapping[str, bool],
    ended: bool = False,
) -> Iterable[str]:
    """What ran and what the owner should know of it, in short sentences."""
    reasoned = given.get("changed_tests")
    if reasoned:  # first, for the owner may not agree with the reason
        for suite in suites:
            yield from _for_a_reason(suite, given)
    if facts.get("ignored"):  # early: what the owner downloads is not what was checked
        yield (
            "A download of this work leaves out these files, which `.gitignore` covers: "
            f"{_names(facts['ignored'])}."
        )
    for suite in suites:
        yield from filter(None, [_suite_told(suite, ended)])
        if suite.get("unrun"):
            yield (
                "Python's own runner stood in for pytest, which is not installed in this "
                "project's Python, and did not run every test of: "
                f"{_names(suite['unrun'], suite.get('unrun_count') or 0)}."
            )
        old, flaky = suite.get("old_count") or 0, suite.get("flaky_count") or 0
        if old and suite.get("old"):
            yield f"{_tests(old)} failed before this task too: {_names(suite['old'], old)}."
        if suite.get("unloaded"):
            their = "its" if len(suite["unloaded"]) == 1 else "their"
            yield f"{_names(suite['unloaded'])} could not be loaded, so none of {their} tests ran."
        if suite.get("unseen_count"):
            yield _unseen_told(suite, suite["unseen_count"])
        if flaky and suite.get("flaky"):
            yield (
                f"{_tests(flaky)} failed and then passed when repeated: "
                f"{_names(suite['flaky'], flaky)}."
            )
        if suite.get("declared") == "run":
            yield "This task itself declared that command."
        if suite.get("config") and not reasoned:
            yield _before_told(suite, given)
        added = suite.get("added") or {}
        if added.get("fail_before"):
            files = _names(added.get("files") or ())
            yield (
                f"The tests of this task fail without the change: {files}."
                if facts.get("tests")
                else f"Tests of the project failed before this task and pass now: {files}."
            )
        replaced = suite.get("replaced") or {}
        if replaced.get("complete") is False and not replaced.get("failed"):
            yield (
                "It could not be seen whether the earlier version of the tests that this task "
                f"changed passes: {_names(replaced.get('files') or ())}."
            )
    shown = [(suite.get("added") or {}).get("fail_before") for suite in suites]
    if given.get("no_new_test") and not any(shown):
        yield "No new test shows the change, for the reason in the reply."
    elif facts.get("tests") and not any(shown) and False not in shown:
        yield (
            "It could not be seen whether the tests of this task fail without the change: "
            f"{_names(facts['tests'])}."
        )
    more = facts.get("more") or 0
    if more:
        were = "was" if more == 1 else "were"
        yield f"{more:,} more of this project's test commands {were} not run."
    if facts.get("gone"):
        yield f"This task removed tests: {_names(facts['gone'])}."
    if facts.get("apart") is False:
        yield (
            "What earlier tasks had changed is not kept any more, so this work was held against the "
            "state that the thread began with."
        )
    if facts.get("packages"):
        yield (
            "Installed packages were changed in the session, which no other machine has: "
            f"{_names(facts['packages'])}."
        )


#: What an earlier check showed, where only its result is known.
PASSED = "all of the project's tests that ran had passed on this state of the work."
ENDED_WELL = (
    "the project's test command had ended well on this state of the work, without saying how many "
    "tests ran."
)


def earlier(level: str) -> str:
    """What is told of an earlier check whose result alone is known."""
    return ENDED_WELL if level == UNCOUNTED else PASSED


#: Only files changed that say something and run nothing.
DOCUMENTS = Verdict(
    told="only documentation changed, so no tests were run.", checked=DOCUMENTATION
)
CANNOT_RUN = Verdict(
    problems=(
        Problem(
            safe_errors.UNVERIFIED_UNAVAILABLE,
            "The project's tests could not be started in this session.",
            "",
        ),
    ),
    kept={"passed": False},
    final=True,
    platform=True,
)
#: The tests ran, and nobody heard how they did: that is a fault of the platform's or the end of a
#: session, and says nothing of the work nor of what its tests need.
NO_RESULT = Verdict(
    problems=(
        Problem(
            safe_errors.UNVERIFIED_UNAVAILABLE,
            "The platform got no answer from the session that ran the project's tests, which says "
            "nothing of the work.",
            "If the session is new, install again what the tests need.",
        ),
    ),
    kept={"passed": False},
    platform=True,
)
SESSION_ENDED = Verdict(
    problems=(
        Problem(
            safe_errors.UNVERIFIED_ENDED,
            "The session ended while the project's tests ran, at one of its limits, most likely "
            "that of its memory.",
            "What was installed in it is gone: install again what the tests need. Next time only "
            "the tests near the change run.",
        ),
    ),
    kept={"passed": False, "ended": True},
)
NOT_APPROVED = Verdict(
    problems=(
        Problem(
            safe_errors.UNVERIFIED_NOT_APPROVED,
            "The test run was not approved.",
            "",
        ),
    ),
    kept={"passed": False},
    final=True,
)
