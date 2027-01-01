# src/api/entities_api/clients/native_tool_calls.py
"""Tool calls in the forms that models write of themselves, read into the one form of Core.

Every model is trained to write a call in marks of its own: DeepSeek in DSML, Kimi and GPT-OSS
between special tokens, Qwen and GLM as tags, Mistral behind ``[TOOL_CALLS]``. Its server is meant to
read them and to send the call as data. Where it does not, the marks stand in the reply's text.

The stream normaliser (``delta_normalizer``) stops in front of such a mark and asks ``NativeCalls``
what begins there:

* A whole call leaves as every other call does: its text as Core's ``<fc>`` protocol has it, then
  the call itself. Nothing of it leaves before it is whole.
* What is no call leaves as it was written, and the normaliser reads on behind its first sign.
* A call that was begun and cannot be read is neither run nor shown. It is counted, so that the
  engine can tell the model (INV-COD-39).

Which forms are read goes by the model's name, and none is read where a reply shows one: in a block
of code, fenced, indented or in ``<pre>``, or between backticks. Nothing here knows of a worker, a
route or a client.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from typing import Any, Generator, Mapping, Optional

logger = logging.getLogger(__name__)

#: A reader goes through the text once. It yields where it needs more than has come.
_Reading = Generator[None, None, Any]

#: How many signs of a heading (a channel, a function with its attributes) are read at most before
#: they are taken for the words that they are.
_HEADING = 300

#: The names that a call may have, and a parameter.
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:\-]{0,127}")
_WORD = re.compile(rf"[A-Za-z0-9_.:\-]{{0,{_HEADING}}}")

# --- which model writes which form ---------------------------------------------------------------

#: A family's forms, by what the names of its models hold. A model of two families (one that was
#: distilled from the other) may write the forms of both, and one of no known family any of them.
_FAMILIES = (
    ("deepseek", {"dsml", "deepseek"}),
    ("kimi|moonshot", {"kimi", "xtml"}),
    ("gpt-?oss", {"harmony"}),
    ("qwen|qwq", {"function_tags"}),
    ("nemotron|nvidia", {"function_tags", "toolcall"}),
    ("glm|zai-org", {"argument_tags"}),
    ("llama", {"python_tag", "parameters", "pythonic", "function_tags"}),
    (
        "mistral|ministral|mixtral|magistral|devstral|codestral|pixtral",
        {"mistral"},
    ),
    ("apriel|servicenow", {"tool_calls"}),
    ("phi", {"functools"}),
    ("gemma", {"gemma", "pythonic"}),
)
#: The forms that a model may begin while it still thinks, as its makers' own reader takes them.
_IN_THOUGHT = frozenset(
    {"dsml", "deepseek", "kimi", "xtml", "function_tags", "argument_tags", "mistral"}
)


def _forms_of(model: Any) -> tuple[frozenset, bool]:
    """The forms that a model may write, and whether its family is known."""
    name = str(model or "").lower()
    forms: set = set()
    for words, written in _FAMILIES:
        if re.search(rf"(?<![a-z])(?:{words})", name):
            forms |= written
    if forms:
        return frozenset(forms), True
    return frozenset().union(*(written for _, written in _FAMILIES)), False


# --- the marks -----------------------------------------------------------------------------------

#: The bars of DSML: its own sign, the plain one, and what stands there where a text lost the sign.
_BARS = ("\uff5c", "|", "?")
_DSML_OPEN = {f"<{bar}DSML{bar}": bar for bar in _BARS}
_DSML_CLOSE = {f"</{bar}DSML{bar}": bar for bar in _BARS}
#: The tags around DSML's calls, which changed with the versions.
_DSML_AROUND = {"function_calls", "tool_calls", "toolcalls", "tool", "calls"}
_DSML_ATTRIBUTE = re.compile(r'\s+(name|string)\s*=\s*"([^"]*)"')
#: A parameter without arguments that DeepSeek was seen to write: its tag never closes.
_DSML_EMPTY = re.compile(
    r'\s*parameter\s+name="arguments"\s*:\s*\{\s*\}\s*</(.)DSML\1\s*parameter\s*'
)

_TOKEN_OPEN = ("<|", "<\uff5c")
#: What stands between the words of a token's name: the sign that the tokeniser has there, or what
#: a model writes in its place.
_BETWEEN = re.compile(r"[\u2581_\\ ]+")
#: Tokens that only end something. Behind a call, or where the reply ends, they say nothing.
_ENDS = {
    "call",
    "end",
    "end_of_sentence",
    "end_of_text",
    "endoftext",
    "eom_id",
    "eot",
    "eot_id",
    "im_end",
    "observation",
    "python_end",
    "return",
    "tool_call_end",
    "tool_calls_end",
    "tool_calls_section_end",
}
#: The other tokens that are read, and the forms that they belong to.
_TOKENS = {
    "channel": {"harmony"},
    "close": {"xtml"},
    "message": {"harmony"},
    "open": {"xtml"},
    "python_start": {"pythonic"},
    "python_tag": {"python_tag"},
    "start": {"harmony"},
    "tool_call_begin": {"kimi", "deepseek"},
    "tool_calls": {"deepseek"},
    "tool_calls_begin": {"deepseek"},
    "tool_calls_section_begin": {"kimi"},
}
_TOKEN_NAMES = frozenset(_ENDS) | frozenset(_TOKENS)

#: What may begin a call, longest first where one begins like another.
_OPENERS = (
    "<fc>",
    "<tool_call>",
    "<function=",
    "<TOOLCALL>",
    "<tool_calls>",
    "<|tool_call>",
    "[TOOL_CALLS]",
    *_DSML_OPEN,
    *_DSML_CLOSE,
    *_TOKEN_OPEN,
)
#: And what may do so only where it opens the reply.
_OPENS_THE_REPLY = ("[", "{", "functools[", "to=functions.")
#: Closing tags that say nothing behind a call.
_CLOSES = (
    "</fc>",
    "</tool_call>",
    "</function>",
    "</TOOLCALL>",
    "</tool_calls>",
    "<tool_call|>",
)
#: Stands for the end of the reply among the marks that may follow another.
_THE_END = "\0"
#: What stands behind a mark that a reply only names, at the end of its last sentence.
_NAMED = re.compile(r"(?:^|[|\uff5c]>)[.,;:!?)\]]+$")


class _NoCall(Exception):
    """What begins here is no call: the text is given back as the words that it is."""


class _GiveBack(Exception):
    """The normaliser itself reads what follows, in ``state``."""

    def __init__(self, state: str) -> None:
        super().__init__(state)
        self.state = state


# --- values --------------------------------------------------------------------------------------


def repaired(text: str) -> str:
    """``text`` with the repairs that the call parser makes before it reads a call."""
    for mark, plain in zip("\u2018\u2019\u201c\u201d", "''\"\""):
        text = text.replace(mark, plain)
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _read_json(text: str) -> Any:
    """What ``text`` says in JSON, with the repairs of the call parser, or a ValueError.

    Nothing else is let through: no number that JSON has no word for, and no key that stands there
    twice, because nobody knows which of the two was meant.
    """

    def once(pairs: list) -> dict:
        read = dict(pairs)
        if len(read) != len(pairs):
            raise ValueError("a key stands there twice")
        return read

    def refuse(word: str) -> Any:
        raise ValueError(f"{word} is no number of JSON")

    try:
        return json.loads(text, object_pairs_hook=once, parse_constant=refuse)
    except ValueError:
        text = repaired(text)
        return json.loads(text, object_pairs_hook=once, parse_constant=refuse)


def _read_plain(text: str) -> Any:
    """What ``text`` says in JSON or as a literal of Python, or a ValueError."""
    try:
        return _read_json(text)
    except ValueError:
        words = {"true": True, "false": False, "none": None}
        if text.lower() in words:
            return words[text.lower()]
        if not text.startswith(("{", "[")):
            raise
        try:
            return ast.literal_eval(text)
        except (SyntaxError, TypeError, MemoryError) as exc:
            raise ValueError("no literal") from exc


#: The types of JSON Schema, as Python has them. True and False are no numbers.
_IS_OF: dict = {
    "array": list,
    "boolean": bool,
    "integer": int,
    "null": type(None),
    "number": (int, float),
    "object": dict,
}


def _is_of(value: Any, kind: str) -> bool:
    number = kind in ("integer", "number") and isinstance(value, bool)
    return not number and isinstance(value, _IS_OF.get(kind, ()))


def _types(schema: Any) -> set:
    """The types that a schema allows, with "?" where a part of it does not say its type."""
    if not isinstance(schema, Mapping):
        return {"?"}

    def listed(word: str) -> list:
        said = schema.get(word)
        return list(said) if isinstance(said, (list, tuple)) else []

    types = {
        kind for kind in listed("type") or [schema.get("type")] if isinstance(kind, str)
    }
    for part in listed("anyOf") + listed("oneOf"):
        types |= _types(part)
    if schema.get("nullable") is True:
        types.add("null")
    return types or {"?"}


def _as_declared(text: str, schema: Any) -> Any:
    """What a value says that was written without a type, by the type that its parameter has.

    One that may be a text is the text. One that does not fit stays as it was written, and the
    check of the arguments tells the model what is wrong with it (INV-AUT-24).
    """
    types = _types(schema)
    bare = text.strip()
    if "null" in types and bare in ("null", "None"):
        return None
    if "string" in types:
        return text
    if types == {"?"} and not bare.startswith(("{", "[")):
        return text
    try:
        value = _read_plain(bare)
    except (ValueError, RecursionError):
        return text
    if isinstance(value, float) and value.is_integer() and "number" not in types:
        value = int(value)
    if "?" in types and isinstance(value, (dict, list)):
        return value
    return value if any(_is_of(value, kind) for kind in types) else text


def _written(name: Any, arguments: Any) -> str:
    """The arguments of a call as JSON, or a ValueError where it is no call: where its name is no
    name of a function, or its arguments are no object that JSON can hold."""
    if isinstance(arguments, str):
        arguments = _read_json(arguments) if arguments.strip() else {}
    if not isinstance(arguments, dict):
        raise ValueError("the arguments are no object")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("no name of a function")
    written = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    written.encode("utf-8")
    return written


def call_text(name: Any, arguments: Any) -> str:
    """A call as Core's ``<fc>`` protocol has it between its tags, and "" where it is none."""
    try:
        written = _written(name, arguments)
    except (ValueError, TypeError, RecursionError):
        return ""
    # A "<" in a value must not read as the tag that ends the block.
    block = f'{{"name": {json.dumps(name)}, "arguments": {written}}}'
    return block.replace("<", "\\u003c")


def _call_in(value: Any) -> tuple:
    """The name and the arguments of a call that was written as one JSON object."""
    if not isinstance(value, dict):
        return None, None
    arguments = value.get("arguments", value.get("parameters", {}))
    return value.get("name"), arguments


# --- the text ------------------------------------------------------------------------------------


class _Text:
    """A reply's text from a mark on, as far as it has come, and how far it has been read.

    Its methods read on, and yield where they need more text than has come. So a mark that the
    stream cut in two is read like a whole one, and no part of a long argument is read again with
    every piece of it that comes. How the stream was cut changes nothing of what they find.
    """

    def __init__(self) -> None:
        self.whole = ""
        self.at = 0
        self.over = False  # the reply has ended: nothing more comes
        self.short = False  # it ended where more was needed

    @property
    def ended(self) -> bool:
        return self.over and self.at >= len(self.whole)

    def mark(self, *marks: str) -> _Reading:
        """Read the one of ``marks`` that stands here, and "" where none does."""
        longest_first = sorted(marks, key=len, reverse=True)
        while True:
            for mark in longest_first:
                here = self.whole[self.at : self.at + len(mark)]
                if here == mark:
                    self.at += len(mark)
                    return mark
                if len(here) < len(mark) and mark.startswith(here):
                    if not self.over:
                        break  # it may still become this one
                    self.short = True
            else:
                return ""
            yield

    def space(self) -> _Reading:
        """Read over white space."""
        while True:
            while self.at < len(self.whole) and self.whole[self.at].isspace():
                self.at += 1
            if self.at < len(self.whole) or self.over:
                return
            yield

    def word(self) -> _Reading:
        """Read a name, and "" where none stands here."""
        start = self.at
        while True:
            self.at = _WORD.match(self.whole, start).end()
            if self.at < len(self.whole) or self.at - start == _HEADING:
                return self.whole[start : self.at]
            if self.over:
                self.short = True
                return self.whole[start:]
            yield

    def until(self, *marks: str, most: Optional[int] = None) -> _Reading:
        """Read up to the first of ``marks`` and over it: the text before it, and the mark. The
        mark is "" where the reply ends first, and where more than ``most`` signs stand before it;
        then nothing is read."""
        start = searched = self.at
        longest = max(map(len, marks))
        while True:
            found = [
                (at, -len(mark), mark)
                for mark in marks
                if (at := self.whole.find(mark, searched)) >= 0
            ]
            at, _, mark = min(found, default=(len(self.whole) - longest + 1, 0, ""))
            if most is not None and at - start > most:
                return "", ""
            if mark:
                self.at = at + len(mark)
                return self.whole[start:at], mark
            if self.over:
                self.at, self.short = len(self.whole), True
                return self.whole[start:], ""
            searched = max(start, at)
            yield

    def stands(self, *marks: str) -> _Reading:
        """The one of ``marks`` that stands here behind white space. Nothing is read."""
        at = self.at
        yield from self.space()
        ended = self.ended
        found = yield from self.mark(*marks)
        self.at = at
        return _THE_END if ended and _THE_END in marks else found

    def enclosed(self, quotes: str = '"') -> _Reading:
        """Read what stands here in braces or brackets, whatever stands in its strings. "" where
        nothing of the kind stands here, or where the reply ends inside it."""
        start = at = self.at
        depth, quote = 0, ""
        while True:
            while at < len(self.whole):
                char = self.whole[at]
                at += 1
                if quote:
                    if char == "\\":
                        at += 1
                    elif char == quote:
                        quote = ""
                elif char in "{[(":
                    depth += 1
                elif char in "}])":
                    depth -= 1
                elif char in quotes:
                    quote = char
                if not depth:
                    if at - start < 2:
                        return ""
                    self.at = at
                    return self.whole[start:at]
            if self.over:
                self.at, self.short = len(self.whole), True
                return ""
            yield


class _Code:
    """Whether a mark stands in code as Markdown shows it: in a fenced or a ``<pre>`` block, at the
    beginning of a line that is indented like code, or between backticks in its line.

    Behind words in an indented line it is one of a call's, unless the block already showed one:
    some models call without a new line, also where their last line is indented. A line can be long
    and comes in pieces, so each piece is read once.
    """

    #: What a block begins or ends with stands at the beginning of a line.
    _BEGINNING = 200
    _QUOTES = re.compile(r"(?: {0,3}>)*")
    _ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:\s+|$)")
    _FENCE = re.compile(r"(`{3,}|~{3,})(.*)")
    #: With words behind it, as in "<pre> is a tag", it is only named.
    _PRE, _PRE_ENDS = re.compile(r"<pre(\s[^>]*)?(>(?! \S)|$)", re.I), "</pre>"
    #: A heading or a rule: no words go on behind it.
    _ENDS = re.compile(r"#{1,6}(\s|$)|([-*_=]\s*){3,}$")
    _TICKS = re.compile(r"`+|[^`]+")

    def __init__(self) -> None:
        # What ends the block that is open and the column at which that began, the columns at
        # which the list items around the line begin, whether something stands before the line,
        # whether its words go on in it, whether the indented block that it is in showed a mark, and
        # whether nothing but white space came since a call.
        self._open, self._from = "", 0
        self._items: list = []
        self._words = self._goes_on = self._shown = self._called = False
        self._begin()

    def _begin(self) -> None:
        """Begin a line."""
        self._line = self._last = ""  # its beginning, and the last signs of it
        self._pre_ended = False
        # How many backticks opened the code between them, how many were the last signs of the
        # line, and how many groups of them it has.
        self._opened = self._run = self._runs = 0

    def add(self, text: str) -> None:
        self._called = self._called and not text.strip()
        first, *lines = text.split("\n")
        self._go_on(first)
        for line in lines:
            self._end()
            self._go_on(line)

    def called(self) -> None:
        """A call was made here. It stands in its line like a word, and one that follows it at once
        is no example either."""
        self._go_on("call")
        self._called = True

    def _go_on(self, piece: str) -> None:
        if len(self._line) < self._BEGINNING:
            self._line += piece[: self._BEGINNING]
        last = self._last + piece.lower()
        self._pre_ended = self._pre_ended or self._PRE_ENDS in last
        self._last = last[1 - len(self._PRE_ENDS) :]
        for signs in self._TICKS.findall(piece):
            if signs[0] == "`":
                self._runs += not self._run
                self._run += len(signs)
            else:
                self._opened, self._run = self._between(), 0

    def _between(self) -> int:
        """How many backticks opened the code that the line is in, 0 where it is in none."""
        if not self._run:
            return self._opened
        return 0 if self._opened == self._run else self._opened or self._run

    def _end(self) -> None:
        """End the line, and begin the next."""
        begins, items, at, text = self._layout()
        if self._open:
            self._open = self._behind(at, text)
        elif not self._indented(begins):
            if items or text and not self._goes_on:
                # Else the words of the line before go on, wherever this one begins.
                around = [column for column in self._items if column <= begins]
                self._items = around + items
            self._open, self._from = self._behind(at, text), at
            self._words = self._words or bool(items or text)
            self._shown = self._shown and not (items or text)
            self._goes_on = bool(text) and not self._open and not self._ENDS.match(text)
        self._begin()

    def _layout(self) -> tuple[int, list, int, str]:
        """The column at which the line begins, those at which the list items in it do, and the
        column of what stands behind them, with that."""
        line = self._line[self._QUOTES.match(self._line).end() :].expandtabs(4)
        at = begins = len(line) - len(line.lstrip())
        items = []
        while item := self._ITEM.match(line, at):
            at = item.end()
            items.append(at)
        return begins, items, at, line[at:]

    def _indented(self, at: int) -> bool:
        """Whether a line that begins at this column is indented by four more than what it stands
        in, and no words go on in it. Nobody shows code without a word before it."""
        around = max((column for column in self._items if column <= at), default=0)
        return self._words and not self._goes_on and at - around >= 4

    def _behind(self, at: int, text: str) -> str:
        """What ends the block that is open behind the line, which has this text at this column."""
        if self._open == self._PRE_ENDS or not self._open and self._PRE.match(text):
            return "" if self._pre_ended else self._PRE_ENDS
        fence = self._FENCE.match(text)
        if self._open:
            closes = fence and fence[1].startswith(self._open) and not fence[2].strip()
            return "" if closes and at < self._from + 4 else self._open
        # three backticks may also stand around code in a line
        if not fence or (fence[1][0] == "`" and self._runs > 1):
            return ""
        return fence[1]

    def shows_a_mark(self) -> bool:
        """Whether the mark that comes next is only shown."""
        begins, _, at, text = self._layout()
        behind = self._behind(at, text)
        if self._open or behind:
            return bool(behind)
        if self._called:
            return False
        self._shown = self._indented(begins) and (self._shown or not text)
        return self._shown or bool(self._between())


# --- the readers ---------------------------------------------------------------------------------


class NativeCalls:
    """Reads what stands at the marks of models' own calls, in one reply.

    ``model`` is the model's name, and ``functions`` the parameters of each function that it was
    shown, by the function's name; None where nobody knows. They settle which forms are read, and
    of what type a value is that was written without one.
    """

    def __init__(
        self,
        run_id: str,
        model: Any = None,
        functions: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self._run_id = run_id
        self._functions = functions
        self._forms, self._known = _forms_of(model)
        self._code = {"content": _Code(), "reasoning": _Code()}
        self._events: list = []
        self._text = _Text()
        self._state = "content"  # what the normaliser reads on in, behind a call
        self._reading: Optional[_Reading] = None
        # Behind a mark that only a call has: where anything follows that, a call was begun.
        self._marked: Optional[int] = None

    # --- towards the normaliser ---

    def saw(self, event: Mapping[str, Any]) -> None:
        """Take note of an event of the reply: whether its text stands in code."""
        code = self._code.get(event["type"])
        if code is not None:
            code.add(event["content"])

    def met_a_call(self) -> None:
        """Take note that a call stands where the reply has come to, whoever read it."""
        self._around().called()

    def _around(self) -> _Code:
        """What stands before the mark that is read."""
        return self._code["reasoning" if self._state == "think" else "content"]

    def take(self, text: str, state: str, over: bool = False) -> tuple[list, str, str]:
        """Read on in ``text``, which begins at a mark or goes on with what was begun at one.

        ``state`` says where that is: ``native`` in the reply, ``native_in_think`` in its thoughts.
        ``over`` says that nothing follows. Returns the events, the text that is given back, and
        the state that it is to be read in; that is ``state`` itself as long as more text is needed.
        """
        if self._reading is None:
            self._text = _Text()
            self._state = "think" if state == "native_in_think" else "content"
            self._reading, self._marked = self._calls(), None
        held = self._text
        held.whole += text
        held.over = over
        back = self._state
        try:
            next(self._reading)
        except StopIteration:
            pass
        except _GiveBack as given:
            back = given.state
        except _NoCall:
            self._add("content" if back == "content" else "reasoning", held.whole[0])
            held.at = 1
        else:
            if self._marked is not None and not self._events:
                # An empty piece of a call, so that whoever reads on may stop in the middle of it.
                self._add("call_arguments", "")
            return self._drained(), "", state
        self._reading = None
        return self._drained(), held.whole[held.at :], back

    def _event(self, kind: str, content: Any) -> dict:
        return {"type": kind, "content": content, "run_id": self._run_id}

    def _add(self, kind: str, content: Any) -> None:
        self._events.append(self._event(kind, content))

    def _drained(self) -> list:
        events, self._events = self._events, []
        return events

    # --- what was read ---

    def _call(self, name: Any, arguments: Any) -> None:
        """A call as it was read. It is handed on if it is one, and else counted."""
        block = call_text(name, arguments)
        if not block:
            return self._lost()
        self._add("call_arguments", block)
        call = {"name": name, "arguments": _written(name, arguments)}
        self._add("tool_call", call)

    def _lost(self) -> None:
        """A call that was begun and that nobody can read."""
        logger.warning("A tool call in its model's own form could not be read.")
        self._add("unread_call", "")

    def _needs(self, *forms: str) -> None:
        """Go on only where the model writes one of ``forms``, and may do so here."""
        may = self._forms.intersection(forms)
        if self._state == "think":
            may = may & _IN_THOUGHT if self._known else may - may
        if not may:
            self._marked = None
            raise _NoCall

    def _shown(self, name: str) -> bool:
        """Whether the model was shown this function. A form without marks of its own is a call
        only where it names one."""
        return name in (self._functions or {})

    def _value(self, function: str, key: str, text: str) -> Any:
        """The value of a parameter that was written without its type."""
        declared = (self._functions or {}).get(function)
        declared = declared.get("properties") if isinstance(declared, Mapping) else None
        if not isinstance(declared, Mapping) or key not in declared:
            return text
        return _as_declared(text, declared[key])

    # --- what stands at a mark ---

    def _calls(self) -> _Reading:
        """Everything that stands here one behind another: calls, and the marks around them."""
        text, behind = self._text, False
        while True:
            here = text.at
            try:
                if behind:
                    yield from text.space()
                    if text.ended:
                        return
                reads_on = yield from self._next(behind)
            except _GiveBack:
                if not behind:
                    raise
                text.at = here
                return
            except _NoCall:
                # Where nothing was wrong with it and the reply ended in the middle of it, it is a
                # call that was begun; and behind a call, no less than the beginning of a mark.
                begun = self._marked is not None and text.whole[self._marked :].strip()
                begun = begun and not _NAMED.search(begun)
                if text.short and (behind or (begun and self._known)):
                    if begun:
                        self._lost()
                    text.at = len(text.whole)
                elif behind:
                    text.at = here
                else:
                    raise
                return
            if not reads_on:
                return
            behind = True

    def _next(self, behind: bool) -> _Reading:
        """Read the one thing that stands here. Returns whether calls may still follow it, and not
        words of the reply."""
        text, self._text.short = self._text, False
        mark = yield from text.mark(
            *_OPENERS, *(_CLOSES if behind else _OPENS_THE_REPLY)
        )
        if mark == "<fc>":
            return (yield from self._in_our_tags())
        if not behind and self._around().shows_a_mark():
            raise _NoCall
        if mark in _CLOSES:
            return True
        if mark not in ("", "[", "{", *_TOKEN_OPEN):
            self._marked = text.at
        if mark in _DSML_OPEN:
            return (yield from self._dsml(_DSML_OPEN[mark]))
        if mark in _DSML_CLOSE:
            self._needs("dsml")
            tag = yield from self._dsml_tag()
            if not behind:
                yield from self._ends_the_reply()
            return tag is not None
        if mark in _TOKEN_OPEN:
            return (yield from self._token(mark[1], behind))
        reader = {
            "<tool_call>": self._tool_call,
            "<function=": self._function_tags,
            "<TOOLCALL>": self._toolcall,
            "<tool_calls>": self._tool_calls,
            "<|tool_call>": self._gemma,
            "[TOOL_CALLS]": self._mistral,
            "functools[": self._functools,
            "[": self._bare_list,
            "{": self._bare_object,
            "to=functions.": self._recipient,
        }.get(mark)
        if reader is None:
            raise _NoCall
        yield from reader()
        return True

    def _in_our_tags(self) -> _Reading:
        """Behind ``<fc>``. The normaliser reads that block, unless a model put its own form there."""
        text = self._text
        inside = text.at
        yield from text.space()
        another = yield from text.mark("<fc>")
        if not another and text.whole[text.at : text.at + 1] in ("<", "["):
            try:
                yield from self._next(False)
                return True
            except (_NoCall, _GiveBack):
                pass
        text.at = inside
        raise _GiveBack("fc")

    def _ends_the_reply(self) -> _Reading:
        """Go on only where nothing but white space follows."""
        yield from self._text.space()
        if not self._text.ended:
            raise _NoCall

    def _arguments(self, name: str, closes: Any) -> _Reading:
        """Read the JSON object of a call's arguments and what ends the call, which ``closes``
        reads. Where the object is not whole, all up to that end is a call that is lost.
        """
        text = self._text
        yield from text.space()
        start = text.at
        if (yield from closes()):
            self._call(name, {})  # nothing stands there where a function takes nothing
            return
        written = yield from text.enclosed()
        if written:
            yield from text.space()
            text.short = False
            closed = yield from closes()
            if closed or text.short:
                # Some servers leave out the mark that ended the reply, or a part of it is missing.
                text.at = text.at if closed else len(text.whole)
                self._call(name, written)
                return
        text.at = start
        while True:
            # an end that stands in a string of the object is not told from its own
            _, mark = yield from text.until("<", "`")
            if not mark:
                break
            text.at -= 1
            if (yield from closes()):
                break
            text.at += 1
        self._lost()

    def _list(self) -> _Reading:
        """Read a JSON list of calls, or a single one."""
        written = yield from self._text.enclosed()
        try:
            calls = _read_json(written)
        except (ValueError, RecursionError):
            return self._lost()
        for call in calls if isinstance(calls, list) else [calls]:
            self._call(*_call_in(call))

    # --- special tokens ---

    def _token_name(self, bar: str, names: frozenset) -> _Reading:
        """The name of the token that stands here behind ``<|``, if it is one of ``names``."""
        text = self._text
        start = text.at
        while True:
            end = text.whole.find(f"{bar}>", start)
            name = text.whole[start:end] if end >= 0 else text.whole[start:]
            plain = _BETWEEN.sub("_", name.rstrip(bar) if end < 0 else name)
            if end >= 0:
                if plain not in names:
                    return ""
                text.at = end + 2
                return plain
            may = any(known.startswith(plain) for known in names)
            if text.over or not may:
                text.short = text.short or may
                return ""
            yield

    def _token(self, bar: str, behind: bool) -> _Reading:
        """Read a special token, and what it begins."""
        name = yield from self._token_name(bar, _TOKEN_NAMES)
        self._marked = 0
        if name in _ENDS:
            # GPT-OSS ends one message and begins the next, as where words stand before a call.
            goes_on = self._known and "harmony" in self._forms
            goes_on = goes_on and (yield from self._text.stands("<|start|>assistant"))
            if not behind and not goes_on:
                yield from self._ends_the_reply()
            return True
        if not name:
            self._marked = None
            raise _NoCall
        self._needs(*_TOKENS[name])
        if name in ("start", "channel", "message"):
            return (yield from self._harmony(name))
        if name in ("open", "close"):
            return (yield from self._xtml(name))
        if name == "python_tag":
            yield from self._python_tag()
        elif name == "python_start":
            yield from self._pythonic()
        elif name == "tool_call_begin":
            kimi = "deepseek" not in self._forms or (
                bar == "|" and "kimi" in self._forms
            )
            yield from (self._kimi() if kimi else self._deepseek())
        elif not (yield from self._text.stands(*_TOKEN_OPEN)):
            raise _NoCall  # the mark that begins all calls, and no call behind it
        return True

    def _closing_token(self, *names: str) -> Any:
        """A reader of one of these tokens, which stands here or does not."""

        def closes() -> _Reading:
            text = self._text
            at = text.at
            mark = yield from text.mark(*_TOKEN_OPEN)
            if mark and (yield from self._token_name(mark[1], frozenset(names))):
                return True
            text.at = at
            return False

        return closes

    def _kimi(self) -> _Reading:
        """``<|tool_call_begin|>functions.NAME:0<|tool_call_argument_begin|>{…}<|tool_call_end|>``."""
        text = self._text
        yield from text.space()
        heading = yield from text.word()
        yield from text.space()
        begins = self._closing_token("tool_call_argument_begin")
        if not (yield from begins()):
            if _NAME.match(heading) and text.ended:
                return self._lost()
            raise _NoCall
        name = heading.removeprefix("functions.")
        name = re.sub(r":\d+$", "", name)
        yield from self._arguments(
            name, self._closing_token("tool_call_end", "tool_calls_section_end")
        )

    def _deepseek(self) -> _Reading:
        """``<｜tool▁call▁begin｜>NAME<｜tool▁sep｜>{…}<｜tool▁call▁end｜>``, and the older way, where the
        word "function" stands before the mark and the name behind it, over a block of code.
        """
        text = self._text
        yield from text.space()
        name = yield from text.word()
        yield from text.space()
        if not (yield from self._closing_token("tool_sep")()):
            if _NAME.match(name) and text.ended:
                return self._lost()
            raise _NoCall
        yield from text.space()
        if name == "function" and not (yield from text.stands("{")):
            name = yield from text.word()
            yield from text.space()
            yield from text.mark("```json", "```")
        token = self._closing_token("tool_call_end", "tool_calls_end")

        def closes() -> _Reading:
            at = text.at
            yield from text.mark("```")
            yield from text.space()
            if (yield from token()):
                return True
            text.at = at
            return False

        yield from self._arguments(name, closes)

    def _python_tag(self) -> _Reading:
        """Llama: ``<|python_tag|>{"name": …, "parameters": {…}}``, and more behind a ``;``."""
        text = self._text
        yield from text.space()
        if not (yield from text.stands("{")):
            # a tool of Llama's own, which Core does not have: ``brave_search.call(query="…")``
            name = yield from text.word()
            if not name.endswith(".call") or not (yield from text.mark("(")):
                raise _NoCall
            yield from text.until("<|eom_id|>", "<|eot_id|>")
            return self._lost()
        yield from self._objects()

    def _objects(self) -> _Reading:
        """Read calls that stand one behind another, each an object, with a ``;`` between them."""
        text = self._text
        while True:
            yield from self._list()
            at = text.at
            yield from text.space()
            more = (yield from text.mark(";")) and (
                yield from text.stands("{", _THE_END)
            )
            if more != "{":
                text.at = text.at if more else at
                return
            yield from text.space()

    def _harmony(self, name: str) -> _Reading:
        """GPT-OSS: ``<|start|>assistant<|channel|>commentary to=functions.NAME
        <|constrain|>json<|message|>{…}<|call|>``. Its thoughts stand in the channel ``analysis``.
        """
        text, self._marked = self._text, None  # a message is no call yet
        if name == "message":
            if not self._known:
                raise _NoCall
            return False
        heading = ""
        if name == "start":
            heading = yield from text.mark("assistant")
            if not heading:
                raise _NoCall
        else:
            yield from text.space()
            channel = yield from text.mark("analysis", "commentary", "final")
            if not channel:
                raise _NoCall
            heading = f"<|channel|>{channel}"
        rest, mark = yield from text.until("<|message|>", most=_HEADING)
        if not mark and not text.ended:
            raise _NoCall
        heading += rest
        to = re.search(r"(?<!\S)to=([\w.:\-]+)", heading)
        if not mark:
            if to:
                self._lost()
            return True  # a heading, and nothing came under it
        if to:
            yield from self._arguments(
                to[1].removeprefix("functions."),
                self._closing_token("call", "end", "return"),
            )
            return True
        if not re.search(r"<\|channel\|>\s*analysis", heading):
            return False  # the words of the reply follow
        yield from self._thoughts(
            "<|end|>", "<|return|>", "<|call|>", "<|start|>", "<|channel|>"
        )
        return True

    def _recipient(self) -> _Reading:
        """GPT-OSS, where the words that begin its message stood in the prompt: ``to=functions.NAME
        <|channel|>commentary json<|message|>{…}<|call|>``."""
        self._needs("harmony")
        text = self._text
        name = yield from text.word()
        if not name or not (yield from text.stands("<|channel|>")):
            raise _NoCall
        heading, mark = yield from text.until("<|message|>", most=_HEADING)
        if not mark or "commentary" not in heading:
            raise _NoCall
        yield from self._arguments(name, self._closing_token("call", "end", "return"))

    def _thoughts(self, *marks: str) -> _Reading:
        """Hand on thoughts as they come, up to the first of ``marks``. One that begins something
        else is left where it stands."""
        text = self._text
        longest = max(map(len, marks))
        while True:
            at = min(
                (at for mark in marks if (at := text.whole.find(mark, text.at)) >= 0),
                default=-1,
            )
            # the signs at the end of what came may be the beginning of a mark
            far = at if at >= 0 else len(text.whole) - (0 if text.over else longest - 1)
            if far > text.at:
                self._add("reasoning", text.whole[text.at : far])
                text.at = far
            if at >= 0 or text.over:
                return
            yield

    def _xtml(self, name: str) -> _Reading:
        """Kimi K3: ``<|open|>call tool="NAME" index="1"<|sep|>`` and its arguments, each an element
        of its own. The reply and the thoughts stand in elements too."""
        opens = name == "open"
        element, attributes = yield from self._xtml_tag()
        if element == "call" and opens:
            yield from self._xtml_call(attributes)
            return True
        if element == "think" and opens:
            yield from self._thoughts("<|close|>", "<|open|>")
            return True
        if element in ("tools", "call"):
            return True
        if element in ("response", "message", "think"):
            return not opens
        raise _NoCall

    def _xtml_tag(self) -> _Reading:
        """An element's name and attributes, read behind ``<|open|>`` or ``<|close|>``."""
        text = self._text
        yield from text.space()
        element, self._marked = (yield from text.word()), None
        known = ("tools", "call", "argument", "response", "message", "think")
        if element not in known:
            raise _NoCall
        self._marked = text.at if element in ("tools", "call") else None
        rest, mark = yield from text.until("<|sep|>", most=_HEADING)
        if not mark or not re.fullmatch(r'(?:\s+\w+="[^"]*")*\s*', rest):
            raise _NoCall
        attributes = {
            key: value.replace("&quot;", '"').replace("&amp;", "&")
            for key, value in re.findall(r'(\w+)="([^"]*)"', rest)
        }
        return element, attributes

    def _xtml_call(self, attributes: Mapping[str, str]) -> _Reading:
        text = self._text
        arguments: dict = {}
        first = whole = True
        while True:
            yield from text.space()
            if text.ended:
                return self._lost()
            at = text.at
            mark = yield from text.mark("<|open|>", "<|close|>")
            if first and not mark:
                raise _NoCall  # words behind a tag: the reply speaks of it
            first = False
            try:
                if not mark:
                    raise _NoCall
                element, said = yield from self._xtml_tag()
            except _NoCall:
                # words where an argument or the end is due: all up to the end is the lost call
                text.at = at
                yield from text.until("<|close|>call<|sep|>")
                return self._lost()
            if mark == "<|close|>":
                if element != "call":
                    text.at, whole = at, False
                break
            if element != "argument" or "key" not in said:
                whole = False
                continue
            value = yield from self._xtml_value()
            if value is None:
                return self._lost()
            if said.get("type", "string") != "string":
                try:
                    value = _read_json(value)
                except (ValueError, RecursionError):
                    pass  # it stays the text that it is
            whole = whole and said["key"] not in arguments
            arguments[said["key"]] = value
        self._call(attributes.get("tool"), arguments if whole else None)

    def _xtml_value(self) -> _Reading:
        """The text of an argument up to its end, or None where the reply ends first."""
        text = self._text
        start = text.at
        while True:
            _, mark = yield from text.until("<|close|>")
            if not mark:
                return None
            end, behind = text.at - len(mark), text.at
            yield from text.space()
            if (yield from text.mark("argument")):
                yield from text.space()
                if (yield from text.mark("<|sep|>")) and (
                    yield from text.stands("<|open|>", "<|close|>")
                ):
                    return text.whole[start:end]
            text.at = behind

    # --- DSML ---

    def _dsml_tag(self) -> _Reading:
        """The name and the attributes of a tag, read behind ``<｜DSML｜``, or None where none is."""
        text = self._text
        yield from text.space()
        name = yield from text.word()
        if name.lower() not in (*_DSML_AROUND, "invoke", "parameter"):
            return None
        rest, mark = yield from text.until(">", most=_HEADING)
        if not mark:
            return None
        said = dict(_DSML_ATTRIBUTE.findall(rest))
        if _DSML_ATTRIBUTE.sub("", rest).strip():
            # no tag as it is written, except for the one that was seen
            return ("empty", {}) if _DSML_EMPTY.fullmatch(name + rest) else None
        return name.lower(), said

    def _dsml(self, bar: str) -> _Reading:
        """DeepSeek: ``<｜DSML｜invoke name="NAME"><｜DSML｜parameter name="k" string="true">v
        </｜DSML｜parameter></｜DSML｜invoke>``, with or without a tag around the calls."""
        self._needs("dsml")
        text = self._text
        opens, closes = f"<{bar}DSML{bar}", f"</{bar}DSML{bar}"
        tag = yield from self._dsml_tag()
        if tag is None or tag[0] == "empty":
            raise _NoCall
        kind, said = tag
        if kind in _DSML_AROUND:
            if not (yield from text.stands(opens, closes)):
                raise _NoCall
            return True
        name, arguments, first = said.get("name"), {}, True
        # A model also writes the call itself as a parameter, and its arguments as JSON in it.
        written = yield from text.stands("{", opens, closes)
        if written == "{":
            yield from text.space()
            arguments, first = (yield from text.enclosed()), False
        while arguments is not None:
            yield from text.space()
            at = text.at
            mark = yield from text.mark(opens, closes)
            if first and not mark and not text.ended:
                raise _NoCall  # words behind a tag: the reply speaks of it
            tag = (yield from self._dsml_tag()) if mark else None
            what, said = tag or ("", {})
            if mark == closes and what == kind:
                break
            if mark == closes and what in _DSML_AROUND:
                text.at, arguments = at, None  # the call was never closed
                break
            key, first = said.get("name"), False
            if (mark, what) == (opens, "empty"):
                continue
            if (
                (mark, what) == (opens, "parameter")
                and written != "{"
                and key not in arguments
            ):
                value = yield from self._dsml_value(opens, closes)
                arguments = self._dsml_with(name, arguments, key, value, said)
            else:
                arguments = None
            if arguments is None:
                # What stands inside a broken call is not run either: all up to its end is lost.
                yield from self._dsml_to_the_end(closes, kind)
        self._call(name, self._unwrapped(name, arguments))
        return True

    def _dsml_with(
        self, name: Any, arguments: dict, key: Any, value: Any, said: Mapping[str, str]
    ) -> Optional[dict]:
        """``arguments`` with one more, or None where its value cannot be read."""
        if value is None or not key or not _NAME.fullmatch(key):
            return None
        literal = said.get("string", "").lower()
        if literal == "false":
            try:
                value = _read_json(value)
            except (ValueError, RecursionError):
                return None
        elif not literal:
            value = self._value(name, key, value)
        elif literal != "true":
            return None
        return {**arguments, key: value}

    def _dsml_value(self, opens: str, closes: str) -> _Reading:
        """The text of a parameter. Its closing tag counts where another tag follows, for a value
        may hold one in its own text. None where the reply ends first."""
        text = self._text
        start = text.at
        while True:
            _, mark = yield from text.until(opens, closes)
            if not mark:
                return None
            end, behind = text.at - len(mark), text.at
            tag = yield from self._dsml_tag()
            if tag and tag[0] == "parameter":
                if mark == opens:
                    text.at = end  # the next one begins, and this one was never closed
                    return text.whole[start:end]
                if (yield from text.stands(opens, closes, "</fc>", _THE_END)):
                    return text.whole[start:end]
            text.at = behind

    def _dsml_to_the_end(self, closes: str, kind: str) -> _Reading:
        while True:
            _, mark = yield from self._text.until(closes)
            if not mark:
                return
            tag = yield from self._dsml_tag()
            if tag and tag[0] == kind:
                return

    def _unwrapped(self, name: Any, arguments: Any) -> Any:
        """The arguments of a call that a model put together into one named ``arguments``."""
        if not isinstance(arguments, dict) or len(arguments) != 1:
            return arguments
        (key, value), *_ = arguments.items()
        declared = (self._functions or {}).get(name)
        known = isinstance(declared, Mapping)
        properties = (declared.get("properties") or {}) if known else {}
        if key in properties or not (key == "arguments" or key == "input" and known):
            return arguments
        if isinstance(value, str):
            try:
                value = _read_json(value)
            except (ValueError, RecursionError):
                return arguments
        return value if isinstance(value, dict) else arguments

    # --- tags ---

    def _tool_call(self) -> _Reading:
        """Behind ``<tool_call>``: a JSON object, which the normaliser reads, or tags."""
        text = self._text
        inside = text.at
        kind = yield from text.stands("{", "<function=")
        if kind == "{" and self._state == "content":
            text.at = inside
            raise _GiveBack("tool_call_xml")
        if kind == "<function=":
            yield from text.space()
            yield from text.mark("<function=")
            yield from self._function_tags()
            return
        # GLM: the name stands right behind the tag
        self._needs("argument_tags")
        yield from text.mark("\n")
        name = yield from text.word()
        ends = yield from text.stands("<arg_key>", "</tool_call>")
        sure = self._known or ends == "<arg_key>" or self._shown(name)
        if not name or not sure or not ends:
            if name and sure and text.ended:
                return self._lost()
            raise _NoCall
        yield from self._argument_tags(name)

    def _function_tags(self) -> _Reading:
        """Qwen and Nemotron: ``<function=NAME><parameter=KEY>\\nVALUE\\n</parameter></function>``.
        Llama writes the arguments as JSON between the same tags."""
        self._needs("function_tags")
        text = self._text
        if self._state == "think" and not text.whole.startswith("<tool_call>"):
            raise _NoCall  # a thought about the form: a call has the outer tag there
        name = yield from text.word()
        if not name or not (yield from text.mark(">")):
            raise _NoCall
        kind = yield from text.stands("<parameter=", "</function>", "{")
        if not kind:
            raise _NoCall
        yield from text.space()
        if kind == "{":

            def closes() -> _Reading:
                return bool((yield from text.mark("</function>")))

            yield from self._arguments(name, closes)
            return
        arguments: Optional[dict] = {}
        while True:
            yield from text.space()
            mark = yield from text.mark("<parameter=", "</function>", "</tool_call>")
            if mark != "<parameter=":
                break
            key, end = yield from text.until(">", most=_HEADING)
            if not end:
                mark = ""
                break
            value = yield from self._tagged_value()
            if value is None:
                return self._lost()
            key = key.strip()
            if arguments is not None and key and key not in arguments:
                arguments[key] = self._value(name, key, value)
            else:
                arguments = None
        if not mark:
            # words between the parameters, or the end of the reply
            yield from text.until("</function>")
            arguments = None
        self._call(name, arguments)

    def _tagged_value(self) -> _Reading:
        """The text of a parameter of Qwen's, without the line breaks that are markup."""
        text = self._text
        start = text.at
        follow = {
            "</parameter>": ("<parameter=", "</function>", "</tool_call>"),
            "</function>": ("</tool_call>", "<tool_call>", "<function=", _THE_END),
        }
        while True:
            _, mark = yield from text.until("<parameter=", *follow)
            if not mark:
                return None
            end = text.at - len(mark)
            if mark == "<parameter=" or (yield from text.stands(*follow[mark])):
                break
        if mark != "</parameter>":
            text.at = end  # it was never closed
        value = text.whole[start:end]
        value = value.removeprefix("\n")
        return value.removesuffix("\n")

    def _argument_tags(self, name: str) -> _Reading:
        """GLM: ``<arg_key>KEY</arg_key><arg_value>VALUE</arg_value>``, up to ``</tool_call>``."""
        text = self._text
        arguments: Optional[dict] = {}
        while True:
            yield from text.space()
            mark = yield from text.mark("<arg_key>", "</tool_call>")
            if mark != "<arg_key>":
                break
            key, end = yield from text.until("</arg_key>")
            yield from text.space()
            value = None
            if end and (yield from text.mark("<arg_value>")):
                start = text.at
                while True:
                    _, end = yield from text.until("</arg_value>")
                    if not end:
                        return self._lost()
                    stop = text.at - len(end)
                    if (yield from text.stands("<arg_key>", "</tool_call>")):
                        break
                value = text.whole[start:stop]
            if value is None:
                mark = ""
                break
            key = key.strip()
            if arguments is not None and key and key not in arguments:
                arguments[key] = self._value(name, key, value)
            else:
                arguments = None
        if not mark:
            yield from text.until("</tool_call>")
            arguments = None
        self._call(name, arguments)

    # --- lists and names ---

    def _toolcall(self) -> _Reading:
        """Nemotron Nano: ``<TOOLCALL>[{…}]</TOOLCALL>``."""
        yield from self._listed("toolcall")

    def _tool_calls(self) -> _Reading:
        """Apriel: ``<tool_calls>[{…}]</tool_calls>``."""
        yield from self._listed("tool_calls")

    def _listed(self, form: str) -> _Reading:
        self._needs(form)
        if not (yield from self._text.stands("[")):
            raise _NoCall
        yield from self._text.space()
        yield from self._list()

    def _functools(self) -> _Reading:
        """Phi: ``functools[{…}]``."""
        self._needs("functools")
        if not (yield from self._text.stands("{")):
            raise _NoCall
        self._text.at -= 1
        yield from self._list()

    def _mistral(self) -> _Reading:
        """Mistral: ``[TOOL_CALLS]`` and a list of calls, or a name and its arguments."""
        self._needs("mistral")
        text = self._text
        kind = yield from text.stands("[", "{")
        yield from text.space()
        if kind:
            yield from self._list()
            return
        name = yield from text.word()
        if name and (yield from text.mark("[CALL_ID]")):
            yield from text.word()
        if name:
            yield from text.mark("[ARGS]")
        if not name or not (yield from text.stands("{")):
            raise _NoCall
        yield from text.space()
        written = yield from text.enclosed()
        self._call(name, written or None)

    def _bare_list(self) -> _Reading:
        """A reply that opens with a list of calls: in JSON, or as Llama 4 writes them in Python.
        Nothing marks it as one, so it is read only where it names a function that was shown.
        """
        text = self._text
        begins = text.at - 1
        if (yield from text.stands("{")):
            yield from text.space()
            if not (yield from self._names_a_function("arguments", "parameters")):
                raise _NoCall
            text.at = begins
            yield from self._list()
            return
        self._needs("pythonic")
        yield from text.space()
        name = yield from text.word()
        if not self._shown(name) or not (yield from text.mark("(")):
            raise _NoCall
        text.at = begins
        yield from self._pythonic(marked=False)

    def _bare_object(self) -> _Reading:
        """A reply that opens with an object. Llama writes a call there, with ``parameters``; any
        other is for the normaliser to judge."""
        text = self._text
        begins = text.at = text.at - 1
        if "parameters" in self._forms:
            if (yield from self._names_a_function("parameters")):
                text.at = begins
                written = yield from text.enclosed()
                if self._is_llamas(written):
                    text.at = begins
                    yield from self._objects()
                    return
                if not written and '"properties"' not in text.whole[begins:]:
                    return self._lost()  # the reply ended in the middle of a call
            text.at = begins
        raise _GiveBack("naked_json")

    def _names_a_function(self, *keys: str) -> _Reading:
        """Whether an object that stands here begins as a call of a function that was shown."""
        text = self._text
        for mark in ("{", '"'):
            if not (yield from text.mark(mark)):
                return False
            yield from text.space()
        if (yield from text.mark("type")):
            for mark in ('"', ":", '"', "function", '"', ",", '"'):
                if not (yield from text.mark(mark)):
                    return False
                yield from text.space()
        for mark in ("name", '"', ":", '"'):
            if not (yield from text.mark(mark)):
                return False
            yield from text.space()
        name = yield from text.word()
        if not self._shown(name):
            return False
        for mark in ('"', ",", '"'):
            if not (yield from text.mark(mark)):
                return False
            yield from text.space()
        return bool((yield from text.mark(*keys)))

    @staticmethod
    def _is_llamas(written: str) -> bool:
        """Whether an object is a call with ``parameters``, and not the declaration of a function."""
        try:
            value = _read_json(written)
        except (ValueError, RecursionError):
            return False
        if not isinstance(value, dict) or set(value) - {"name", "parameters", "type"}:
            return False
        given = value.get("parameters")
        declares = (
            isinstance(given, dict)
            and given.get("type") == "object"
            and isinstance(given.get("properties"), dict)
        )
        return isinstance(given, dict) and not declares

    def _pythonic(self, marked: bool = True) -> _Reading:
        """Llama 4: ``[NAME(key="value", other=3), …]``. Without the marks around it, one that
        cannot be read is a call only where the reply ends with it: ``[NAME(x)](link)`` is none.
        """
        text = self._text
        if not (yield from text.stands("[")):
            raise _NoCall
        yield from text.space()
        written = yield from text.enclosed("\"'")
        if not written:
            return self._lost()
        calls = self._python_calls(written)
        if None in calls and not marked:
            yield from self._ends_the_reply()
        for call in calls:
            self._call(*(call or (None, None)))

    def _python_calls(self, written: str) -> list:
        """The names and arguments of the calls in a list, with None for what is no call."""
        try:
            listed = ast.parse(written, mode="eval").body.elts
        except (SyntaxError, ValueError, AttributeError, MemoryError, RecursionError):
            return [None]
        calls: list = []
        for call in listed:
            try:
                if not isinstance(call, ast.Call) or call.args:
                    raise ValueError("no call with named arguments")
                arguments = {
                    part.arg: self._python_value(part.value) for part in call.keywords
                }
                if None in arguments:
                    raise ValueError("an argument without a name")
                calls.append((ast.unparse(call.func), arguments))
            except (ValueError, TypeError, MemoryError, RecursionError):
                calls.append(None)
        return calls

    def _python_value(self, node: ast.expr) -> Any:
        """The value of an argument: a literal, where JSON's words count as well."""
        words = {"true": True, "false": False, "null": None}
        if isinstance(node, ast.Name) and node.id in words:
            return words[node.id]
        if isinstance(node, ast.List):
            return [self._python_value(item) for item in node.elts]
        if isinstance(node, ast.Dict):
            keys = [ast.literal_eval(key) for key in node.keys if key is not None]
            return dict(zip(keys, map(self._python_value, node.values), strict=True))
        return ast.literal_eval(node)

    def _gemma(self) -> _Reading:
        """Gemma 4: ``<|tool_call>call:NAME{key:<|"|>text<|"|>,other:3}<tool_call|>``."""
        self._needs("gemma")
        text = self._text
        if not (yield from text.mark("call:")):
            raise _NoCall
        name = yield from text.word()
        if not name or not (yield from text.stands("{")):
            raise _NoCall
        quote = '<|"|>'
        start = text.at
        while True:
            _, mark = yield from text.until("<tool_call|>")
            if not mark:
                return self._lost()
            written = text.whole[start : text.at - len(mark)]
            if written.count(quote) % 2 == 0:
                break  # outside a text
        parts = written.split(quote)
        for index, part in enumerate(parts):
            if index % 2:
                parts[index] = json.dumps(part, ensure_ascii=False)
            else:
                parts[index] = re.sub(
                    r"([{,]\s*)([^\s{}\[\],:\"]+)\s*:", r'\1"\2":', part
                )
        self._call(name, "".join(parts))
