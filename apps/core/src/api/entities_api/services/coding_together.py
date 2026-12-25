"""Which calls of one reply may run at the same time (spec 016 T122; coding-tools.md, section 11).

A reply of the model may hold several calls. They run in the order the model gave them, because
they share one shell and one workspace: a ``cd``, an edit or a test run may be what the next call
depends on. A call that only reads leaves nothing behind that another could depend on, so two or
more of them in a row run at the same time (INV-COD-44):

- a ``view`` of the file editor;
- a ``terminal`` command that this module proves to read only.

The proof reads the command as a small part of the shell's language: plain words, quotes, pipes,
``&&``, ``||``, ``;`` and new lines, one ``cd`` at the front, output that goes nowhere but to the
call, and programs from a short list with none of the options that write or start something.
Whatever it does not know (a variable, a substitution, a redirection to a file, another program)
is not proven, and the call runs alone in its place, as every call did before. Neither the model
nor a client can say that a call only reads.

A wrong proof could change the order in which two calls take effect and nothing else: a call of a
group has the session, the mode and the limits of any other call, plan mode's workspace cannot be
written, and a command of an approve-mode Run always waits for its owner alone (INV-COD-27).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import (
    Any,
    AsyncGenerator,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from src.api.entities_api.harness import vocabulary as v
from src.api.entities_api.services import coding_approval, coding_tool

#: How many calls run at once (``CODING_CALLS_TOGETHER``); 1 runs every call alone.
DEFAULT_TOGETHER = 4
MAX_TOGETHER = v.CODING_TOGETHER_MAX

#: A longer command is not read: it runs alone.
MAX_COMMAND_CHARS = 4000


def limit(environ: Mapping[str, str] | None = None) -> int:
    """How many calls may run at once, within 1 and 8 (the default when not valid)."""
    raw = (os.environ if environ is None else environ).get("CODING_CALLS_TOGETHER")
    try:
        value = int(str(raw).strip()) if raw is not None else DEFAULT_TOGETHER
    except ValueError:
        value = DEFAULT_TOGETHER
    return min(max(value, 1), MAX_TOGETHER)


# -- the groups of a reply ---------------------------------------------------------------------


@dataclass(frozen=True)
class Member:
    """A call that runs beside others, as Core sends it to the session."""

    tool: str
    arguments: Mapping[str, Any]
    call_id: str
    #: The folder that a command's leading ``cd`` names: the shell is in it after the group, as
    #: it would be after the command.
    directory: Optional[str] = None

    def request(self) -> Dict[str, Any]:
        """The call as the sandbox service gets it."""
        return {
            "tool": self.tool,
            "arguments": dict(self.arguments),
            "directory": self.directory,
        }


class Answers:
    """The session's answers to a group, each call's own: what another call says meanwhile is
    kept until its turn comes."""

    def __init__(
        self, messages: AsyncGenerator[Dict[str, Any], None], calls: int
    ) -> None:
        self._messages = messages
        self._kept: List[List[Dict[str, Any]]] = [[] for _ in range(calls)]

    async def of(self, place: int) -> AsyncGenerator[Dict[str, Any], None]:
        """The messages of the call at ``place``, until the session has no more."""
        kept = self._kept[place]
        while True:
            while kept:
                yield kept.pop(0)
            message = await anext(self._messages, None)
            if message is None:
                return
            call = message.get("call")
            if not isinstance(call, int) or isinstance(call, bool):
                continue
            if 0 <= call < len(self._kept):
                self._kept[call].append(message)


def groups(
    batch: Sequence[Mapping[str, Any]],
    coding: Optional[Mapping[str, Any]],
    arguments_of: Callable[[Any], Mapping[str, Any]],
) -> Dict[int, List[Member]]:
    """The groups of a reply's calls that run at the same time, by the place of each first call.

    A group is two or more neighbours that only read, at most ``coding["together"]`` of them
    (what the engine told the model); every other call keeps its place between them. A call
    without an id of its own runs alone: its result would not find its way back.
    """
    most = (coding or {}).get("together") or 1
    ids = Counter(call.get("id") for call in batch)
    found: Dict[int, List[Member]] = {}
    group: List[Member] = []
    for place, call in enumerate(batch):
        member = None
        if most > 1 and call.get("id") and ids[call["id"]] == 1:
            member = _member(call, arguments_of(call.get("arguments")), coding or {})
        if member is None or len(group) == most:
            group = []
        if member is None:
            continue
        group.append(member)
        if len(group) == 2:
            found[place - 1] = group
    return found


def _member(
    call: Mapping[str, Any], arguments: Mapping[str, Any], coding: Mapping[str, Any]
) -> Optional[Member]:
    """The call as a member of a group, or None for one that has to run alone."""
    tool = call.get("name")
    if tool not in coding_tool.CODING_TOOL_NAMES or coding_approval.asks(
        coding, coding_tool.operation(tool, arguments)
    ):
        return None
    command = arguments.get("command")
    if tool == coding_tool.FILE_EDITOR:
        view = command == "view" and isinstance(arguments.get("path"), str)
        return Member(tool, arguments, call["id"]) if view else None
    if (
        not isinstance(command, str)
        or arguments.get("is_input", False) is not False
        or arguments.get("reset", False) is not False
        or arguments.get("background", False) is not False
        or arguments.get("background_id") not in (None, 0)
        or type(arguments.get("timeout")) not in (int, float, type(None))
    ):
        return None
    read = read_only(command)
    return read and Member(tool, arguments, call["id"], read.directory)


# -- the proof that a command only reads -------------------------------------------------------


@dataclass(frozen=True)
class Read:
    """A command that only reads, and the folder of its leading ``cd``."""

    directory: Optional[str] = None


class _Unproven(Exception):
    """The command holds something whose effect this module does not know."""


@dataclass
class _Word:
    """One word of a command, without its quotes."""

    text: str = ""
    #: The shell makes other words of it (a pattern, braces, a home folder).
    expands: bool = False
    #: It holds ``$?``, the status of the command before it.
    status: bool = False


#: A simple command, a pipeline of them, and a command line of pipelines.
_Command = List[_Word]
_Pipeline = List[_Command]

_BREAKS = frozenset(" \t\n;&|<>()")
_PATTERN = frozenset("*?[{")
_OPERATOR = re.compile(r"&&|\|\||[;|\n]")
#: The redirections that write nothing: to and from the null device, and one stream into the
#: other.
_HARMLESS = re.compile(
    r"(?:(?:[012]?>|&>|0?<)[ \t]*/dev/null|[12]?>&[12])(?=[ \t\n;&|]|\Z)"
)
#: Control characters other than a tab and a new line.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
#: What makes a ``$`` inside double quotes more than a dollar sign.
_EXPANSION = re.compile(r"\$[A-Za-z0-9_@*#!$({\[-]")


def read_only(command: str) -> Optional[Read]:
    """The command when it is proven to read only, else None."""
    if len(command) > MAX_COMMAND_CHARS or _CONTROL.search(command):
        return None
    try:
        line = _parse(command)
    except _Unproven:
        return None
    directory: Optional[str] = None
    for place, pipeline in enumerate(line):
        for words in pipeline:
            name, arguments = words[0], words[1:]
            if place == 0 and any(word.status for word in words):
                # The status of the call before this one: the two are not independent.
                return None
            if name.text == "cd":
                # The shell stays where a ``cd`` leads, so only one at the very front, to a
                # folder that is spelled out, can be repeated for the calls that follow.
                if place or len(pipeline) > 1 or not _spelled_out(arguments):
                    return None
                directory = arguments[0].text
            elif not _READS.get(name.text, _never)(arguments):
                return None
    return Read(directory) if line else None


def _spelled_out(words: _Command) -> bool:
    """One folder, by its name: not ``-``, an option, a pattern or a home folder."""
    return (
        len(words) == 1
        and not words[0].expands
        and bool(words[0].text)
        and not words[0].text.startswith("-")
    )


def _parse(text: str) -> List[_Pipeline]:
    """The command as pipelines of simple commands; raises for anything but plain words."""
    line: List[_Pipeline] = [[[]]]
    operator = ""
    at = 0
    while at < len(text):
        command = line[-1][-1]
        harmless = _HARMLESS.match(text, at)
        found = _OPERATOR.match(text, at)
        if text[at] in " \t":
            at += 1
        elif text.startswith("\\\n", at):
            at += 2
        elif text[at] == "#":
            end = text.find("\n", at)
            at = len(text) if end < 0 else end
        elif harmless:
            at = harmless.end()
        elif found:
            at = found.end()
            if not command:
                if found.group() == "\n":
                    continue  # an empty line, or a command that goes on in the next
                raise _Unproven
            operator = found.group()
            if operator == "|":
                line[-1].append([])
            else:
                line.append([[]])
        elif text[at] in _BREAKS:
            raise _Unproven
        else:
            word, at = _word(text, at)
            command.append(word)
    if not line[-1][-1]:
        if operator in ("&&", "||", "|"):
            raise _Unproven
        line.pop()
    return line


def _word(text: str, at: int) -> Tuple[_Word, int]:
    """The word that begins at ``at``, and where it ends."""
    word = _Word()
    while at < len(text) and text[at] not in _BREAKS:
        character = text[at]
        if character == "'":
            end = text.find("'", at + 1)
            if end < 0:
                raise _Unproven
            word.text += text[at + 1 : end]
            at = end + 1
        elif character == '"':
            at = _double_quoted(text, at + 1, word)
        elif character == "\\":
            if at + 1 == len(text):
                raise _Unproven
            word.text += text[at + 1].replace("\n", "")
            at += 2
        elif text.startswith("$?", at):
            at = _status(at, word)
        elif character == "`" or (
            character == "$" and at + 1 < len(text) and text[at + 1] not in _BREAKS
        ):
            raise _Unproven
        else:
            if character in _PATTERN or (character == "~" and not word.text):
                word.expands = True
            word.text += character
            at += 1
    return word, at


def _double_quoted(text: str, at: int, word: _Word) -> int:
    """Add the text between double quotes to the word; the place after the closing quote."""
    while at < len(text):
        character = text[at]
        if character == '"':
            return at + 1
        if character == "\\" and text[at + 1 : at + 2] in ("$", "`", '"', "\\", "\n"):
            word.text += text[at + 1].replace("\n", "")
            at += 2
        elif text.startswith("$?", at):
            at = _status(at, word)
        elif character == "`" or _EXPANSION.match(text, at):
            raise _Unproven
        else:
            word.text += character
            at += 1
    raise _Unproven


def _status(at: int, word: _Word) -> int:
    """``$?``: a number, whichever it is."""
    word.text += "0"
    word.status = True
    return at + 2


# -- the programs that only read ---------------------------------------------------------------


def _always(_arguments: _Command) -> bool:
    return True


def _never(_arguments: _Command) -> bool:
    return False


def _spelled(arguments: _Command) -> Optional[List[str]]:
    """The arguments' texts; None when the shell makes others of one of them, since the name
    of a file could then be read as an option."""
    if any(word.expands for word in arguments):
        return None
    return [word.text for word in arguments]


def _without(*options: str) -> Callable[[_Command], bool]:
    """A program that only reads unless an argument begins with one of ``options``."""

    def rule(arguments: _Command) -> bool:
        texts = _spelled(arguments)
        return texts is not None and not any(t.startswith(options) for t in texts)

    return rule


def _matching(pattern: str) -> Callable[[_Command], bool]:
    """A program that only reads when no argument matches ``pattern``."""
    refused = re.compile(pattern)

    def rule(arguments: _Command) -> bool:
        texts = _spelled(arguments)
        return texts is not None and not any(refused.match(t) for t in texts)

    return rule


def _uniq(arguments: _Command) -> bool:
    """A second name is the file that uniq writes."""
    texts = _spelled(arguments)
    return texts is not None and (
        sum(1 for text in texts if text == "-" or not text.startswith("-")) <= 1
    )


_SED_OPTIONS = re.compile(r"-[nErsuz]+|--quiet|--silent")
_SED_ADDRESS = r"(?:\d+|\$|/(?:[^/\\\n]|\\.)*/)"
_SED_STEP = (
    rf"(?:{_SED_ADDRESS}(?:,(?:{_SED_ADDRESS}|\+\d+))?)?!?"
    r"(?:[pdq=]|s/(?:[^/\\\n]|\\.)*/(?:[^/\\\n]|\\.)*/[gpI0-9]*)"
)
#: Print, delete, quit, line numbers and replacements in what is printed; ``w`` and ``e`` (write
#: a file, run a command) are no part of it.
_SED_SCRIPT = re.compile(rf"[;\s]*(?:{_SED_STEP}[;\s]*)+")


def _sed(arguments: _Command) -> bool:
    texts = _spelled(arguments)
    if texts is None:
        return False
    scripts: List[str] = []
    files: List[str] = []
    rest = iter(texts)
    for text in rest:
        if re.fullmatch(r"-[nErsuz]*e", text):
            scripts.append(next(rest, ""))
        elif text.startswith("-"):
            if not _SED_OPTIONS.fullmatch(text):
                return False
        else:
            files.append(text)
    if not scripts:
        scripts = files[:1]
    return bool(scripts) and all(_SED_SCRIPT.fullmatch(script) for script in scripts)


#: git's commands that only read, each with what none of its arguments may be: ``--output``
#: writes a file, and ``--ext-diff`` and grep's ``-O`` (``--open-files-in-pager``) start a
#: program. git takes the first letters of a long option for the whole.
_GIT_READS = {
    **dict.fromkeys(
        (
            "blame",
            "cat-file",
            "describe",
            "diff",
            "log",
            "ls-files",
            "ls-tree",
            "merge-base",
            "rev-list",
            "rev-parse",
            "shortlog",
            "show",
            "show-ref",
            "status",
        ),
        re.compile(r"--(?:ext|ou)"),
    ),
    "grep": re.compile(r"--op|-[^-]*O"),
}
#: The forms that list, of git's commands that also change something.
_GIT_LISTS = {
    "branch": re.compile(
        r"-a|-r|-v|-vv|--all|--list|--no-color|--remotes|--show-current"
    ),
    "remote": re.compile(r"-v"),
    "stash": re.compile(r"list"),
    "tag": re.compile(r"-l|--list"),
}


def _git(arguments: _Command) -> bool:
    texts = _spelled(arguments)
    if texts is None:
        return False
    while texts[:1] == ["--no-pager"] or texts[:1] == ["-C"]:
        texts = texts[2 if texts[0] == "-C" else 1 :]
    if not texts:
        return False
    command, rest = texts[0], texts[1:]
    if command in _GIT_LISTS:
        listing = _GIT_LISTS[command]
        return (command != "stash" or bool(rest)) and all(
            listing.fullmatch(text) for text in rest
        )
    return command in _GIT_READS and not any(
        _GIT_READS[command].match(text) for text in rest
    )


def _xargs(arguments: _Command) -> bool:
    """xargs with a program that only reads whatever it is given."""
    at = 0
    while at < len(arguments) and arguments[at].text.startswith("-"):
        if arguments[at].text in ("-n", "-L", "-P", "-I"):
            at += 2
        elif re.fullmatch(r"-0|-r|-[nLP]\d+|-I.+", arguments[at].text):
            at += 1
        else:
            return False
    return at < len(arguments) and arguments[at].text in _PLAIN


#: Programs that only read, whatever their options.
_PLAIN = frozenset(
    {
        "basename",
        "cat",
        "cmp",
        "comm",
        "cut",
        "diff",
        "dirname",
        "du",
        "echo",
        "egrep",
        "false",
        "fgrep",
        "grep",
        "head",
        "id",
        "jq",
        "ls",
        "md5sum",
        "nl",
        "nproc",
        "od",
        "paste",
        "pwd",
        "readlink",
        "realpath",
        "rev",
        "sha1sum",
        "sha256sum",
        "stat",
        "strings",
        "tac",
        "test",
        "tr",
        "true",
        "type",
        "uname",
        "wc",
        "which",
        "whoami",
    }
)
#: Every program that a command may run, with the rule for its arguments.
_READS: Dict[str, Callable[[_Command], bool]] = {
    **{name: _always for name in _PLAIN},
    "find": _without("-delete", "-exec", "-fls", "-fprint", "-ok"),
    "git": _git,
    # ``printf -v`` sets a variable of the shell.
    "printf": _without("-v"),
    # ripgrep starts the programs that these two name.
    "rg": _without("--hostname-bin", "--pre"),
    "sed": _sed,
    # ``-o`` names the file to write, also at the end of other letters (``-uo``), and
    # ``--compress-program`` a program to start.
    "sort": _matching(r"-.*o"),
    # A tail that follows its file does not end.
    "tail": _matching(r"-[^-]*[fF]|--[fr]"),
    "uniq": _uniq,
    "xargs": _xargs,
}
