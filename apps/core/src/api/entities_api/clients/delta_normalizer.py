# src/api/entities_api/clients/delta_normalizer.py
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any, AsyncGenerator, Iterator, Mapping, Optional

from dotenv import load_dotenv

from src.api.entities_api.clients.call_faults import (
    AnswerFrames,
    BrokenAnswer,
    ProviderFault,
    UnreadCall,
    broke_off,
    finish_word,
    not_whole,
    server_words,
)
from src.api.entities_api.clients.native_tool_calls import (
    NativeCalls,
    call_text,
    repaired,
)
from src.api.entities_api.utilities.safe_errors import OutputLimitExceeded

load_dotenv()
logger = logging.getLogger(__name__)

# ── Rust accelerator ──────────────────────────────────────────────────────────
# delta_normalizer_rs replaces the legacy delta_normalizer_core C extension.
# Built with maturin: cd rust/delta_normalizer && maturin develop --release
# Falls back transparently to pure Python if the extension is not built.
try:
    import delta_normalizer_rs as _RS

    _RS_AVAILABLE = True
    logger.info("DeltaNormalizer: Rust accelerator loaded (delta_normalizer_rs)")

    _PY_STATE_TO_INT: dict[str, int] = {
        "content": _RS.ST_CONTENT,
        "think": _RS.ST_THINK,
        "plan": _RS.ST_PLAN,
        "decision": _RS.ST_DECISION,
        "fc": _RS.ST_FC,
        "tool_call_xml": _RS.ST_TOOL_CALL_XML,
        "tool_code_xml": _RS.ST_TOOL_CODE_XML,
        "md_json_block": _RS.ST_MD_JSON_BLOCK,
        "naked_json": _RS.ST_NAKED_JSON,
        "native": _RS.ST_NATIVE,
        "native_in_think": _RS.ST_NATIVE_IN_THINK,
    }
    _INT_TO_PY_STATE: dict[int, str] = {v: k for k, v in _PY_STATE_TO_INT.items()}

except (ImportError, AttributeError):  # not built, or built before these states
    _RS_AVAILABLE = False
    logger.warning(
        "DeltaNormalizer: Rust accelerator not found or too old — running pure Python. "
        "Build with:  cd rust/delta_normalizer && maturin develop --release"
    )


#: How a tool call begins that stands in a reply's words, where nobody reads it: in a block of code, or
#: in the words of a model that is to call as data. A bare JSON one, and those of models' own forms.
_CALL_IN_THE_WORDS = re.compile(
    r'\{\s*"name"\s*:\s*"[^"]+"\s*,\s*"arguments"\s*:'
    r"|<\|tool_call_argument_begin\|>|<\|channel\|>commentary[^{]*<\|message\|>\s*\{"
    r"|<｜tool▁call▁begin｜>|<｜DSML｜|<\|python_tag\|>|\[TOOL_CALLS\]|<function="
    r"|</arg_key>\s*<arg_value>|<\|open\|>call\s|<\|tool_call>call:"
)
#: A call's parameters written as tags, with what they hold.
_PARAMETER = re.compile(
    r"<(?:｜DSML｜\s*)?parameter\b[^<>]*>.*?</(?:｜DSML｜\s*)?parameter>"
    r"|<arg_(key|value)>.*?</arg_\1>"
    r"|<\|open\|>argument\s.*?<\|close\|>argument<\|sep\|>",
    re.DOTALL,
)
#: The other marks that a call is written with: tags, special tokens, code fences.
_CALL_MARKS = re.compile(r"```\w*|<\|(?:open|close)\|>\w+[^<>]*<\|sep\|>|<[^<>]*>")
#: A word. Chinese, Japanese and Korean stand without spaces, so each of their signs is one.
_SIGNS = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
_WORD = re.compile(rf"[{_SIGNS}]|[^\s{_SIGNS}]+")

#: The two keys of a call written as a bare JSON object, and how such a call usually begins.
_NAME_KEY = re.compile(r'"name"\s*:')
_ARGUMENTS_KEY = re.compile(r'"arguments"\s*:')
_BEGINS_AS_CALL = re.compile(r'\{\s*"name"\s*:\s*"[^"]+"\s*,\s*"arguments"\s*:\s*[{"]')
#: What opens a string in JSON, with the curly marks that the call parser reads as quotation marks.
_QUOTES = '"\u201c\u201d'
#: How many characters of a reply's opening block wait for its end at most, where it shows by then
#: what it is: a long answer must not leave its reader without a word until it is whole.
_HELD_AT_MOST = 2000


def _reads_as_call(block: str) -> bool:
    """Whether the block that opens a reply is a tool call.

    By the call parser's rule that is an object with a name and arguments. A block that cannot be
    read and has both keys is one too: a call that was meant must not pass for the reply.
    """
    plain = repaired(block)
    for text in (block, plain):
        try:
            value = json.loads(text)
        except ValueError:
            continue
        if not isinstance(value, dict):
            return False
        name = value.get("name")
        return (
            isinstance(name, str)
            and bool(name.strip())
            and isinstance(value.get("arguments"), (dict, str))
        )
    return bool(_NAME_KEY.search(plain) and _ARGUMENTS_KEY.search(plain))


class _OpeningBlock:
    """The block in braces that a reply opens with: a call written bare, or the reply itself.

    Some models write a call as a bare JSON object, and many a reply is nothing but an object,
    where JSON was asked for. Which it is shows when the object is whole, so it is held back until
    then. It passes on before that where the matter is settled: it is the reply where no string
    begins behind its brace or it grew long without ``arguments``, and it is a call where it grew
    long and began as one.
    """

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id
        self._held: list = []
        self._size = 0
        self._depth = 0
        self._quote = ""  # the mark that opened the string that the reader stands in
        self._escaped = False
        self._began = False  # a string began in it
        self._passing = ""  # the type of its pieces' events, once that is settled
        self._settled = False  # it is long, and was looked at

    def take(self, text: str) -> tuple[list, str, bool]:
        """Read on in ``text``: the events that follow, what stands behind the block, and whether
        the block is over."""
        for index, char in enumerate(text):
            if self._quote:
                if self._escaped:
                    self._escaped = False
                elif char == "\\":
                    self._escaped = True
                elif char == self._quote or (self._quote != '"' and char in _QUOTES):
                    self._quote = ""
            elif char in _QUOTES:
                self._quote = char
                self._began = True
            elif self._depth == 1 and not self._began and not char.isspace():
                # ``{name}`` and the like are no JSON object: words of the reply
                self._held.append(text[:index])
                self._passing = "content"
                return self._pass(), text[index:], True
            elif char == "{":
                self._depth += 1
            elif char == "}":
                self._depth -= 1
                if not self._depth:
                    self._held.append(text[: index + 1])
                    return self.end(), text[index + 1 :], True
        self._held.append(text)
        self._size += len(text)
        if not self._settled and self._size > _HELD_AT_MOST:
            self._settled = True
            head = repaired("".join(self._held))
            if not _ARGUMENTS_KEY.search(head):
                self._passing = "content"
            elif _BEGINS_AS_CALL.match(head):
                self._passing = "call_arguments"
        return (self._pass() if self._passing else []), "", False

    def end(self) -> list:
        """The events of what is held, once the block is whole or the reply ends in it."""
        if self._passing:
            return self._pass()
        block, self._held = "".join(self._held), []
        kind = "call_arguments" if _reads_as_call(block) else "content"
        return [self._event(kind, block)]

    def _pass(self) -> list:
        text, self._held = "".join(self._held), []
        return [self._event(self._passing, text)] if text else []

    def _event(self, kind: str, text: str) -> dict:
        return {"type": kind, "content": text, "run_id": self._run_id}


def _beside_its_values(text: str) -> str:
    """``text`` without what stands in braces or brackets. A value that never ends takes the rest."""
    kept, depth, quoted, escaped = [], 0, False, False
    for char in text:
        if not depth:
            if char in "{[":
                depth = 1
            else:
                kept.append(char)
        elif quoted:
            quoted = escaped or char != '"'
            escaped = not escaped and char == "\\"
        elif char == '"':
            quoted = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
    return "".join(kept)


class _CallsBegun:
    """The tool calls that a reply began, those that nobody can read among them.

    The same call can come twice, as data and in the text, and a worker runs it once. So calls with
    the same name and arguments count once, and the count is never above the number of calls that a
    worker finds in a reply of which it can read each one.
    """

    def __init__(self) -> None:
        self._calls: set = set()
        self._in_text: Counter = Counter()

    def __len__(self) -> int:
        return len(self._calls)

    def add(
        self, name: Any = None, arguments: Any = None, in_text: bool = False
    ) -> None:
        """One call as it came. One without a name or whose arguments are no JSON object is like
        no other."""
        call = self._what(name, arguments)
        self._calls.add(call)
        if in_text:
            self._in_text[call] += 1

    def came_in_text(self, name: Any, arguments: Any) -> bool:
        """Whether a call that came as data was handed on from the text already. Each call that
        stood there answers for one."""
        call = self._what(name, arguments)
        known = self._in_text[call] > 0
        self._in_text[call] -= known
        return known

    @staticmethod
    def _what(name: Any, arguments: Any) -> Any:
        try:
            if isinstance(arguments, str):
                arguments = json.loads(arguments.strip() or "{}")
        except ValueError:
            arguments = None
        return (
            (name, json.dumps(arguments, sort_keys=True))
            if name and isinstance(arguments, dict)
            else object()
        )


#: The states in which ``NativeCalls`` reads, and not the machine.
_NATIVE = ("native", "native_in_think")


class _ReplyText:
    """Reads the text of one reply: its words, its thoughts, and the calls that stand in it.

    The machine, in Rust where it is built and else in Python, knows the tags of Core's own
    protocol. It stops in front of what others read: a brace that opens the reply
    (``_OpeningBlock``), and a mark that a call in its model's own form may begin with
    (``NativeCalls``).
    """

    def __init__(self, run_id: str, begun: _CallsBegun, native: NativeCalls) -> None:
        self.state = "content"
        self.buffer = ""  # what waits for more text
        self.block = ""  # what a tagged block holds that is not closed yet
        self._run_id = run_id
        self._begun = begun
        self._native = native
        self._opening: Optional[_OpeningBlock] = None
        self._depth = 0
        self._spoke = False  # the reply has said something
        self.unread = 0  # calls that were left out, for nobody can read them

    def read(self, text: str) -> Iterator[dict]:
        """The events of the next piece of the text."""
        self.buffer += text
        yield from self._read(False)

    def end(self) -> Iterator[dict]:
        """The events of what waited for more, once the reply has ended: a call that was begun in
        its model's own form, and the block that the reply opened with, as far as they came.
        """
        yield from self._read(True)
        if self._opening:
            for event in self._opening.end():
                yield event

    @property
    def settled(self) -> bool:
        """Whether nothing of Core's protocol was left open."""
        return self.state == "content" and not self.buffer.startswith(("<", "`"))

    def _read(self, over: bool) -> Iterator[dict]:
        while self.buffer or (over and self.state in _NATIVE):
            if self.state == "naked_json":
                self._opening = self._opening or _OpeningBlock(self._run_id)
                events, self.buffer, closed = self._opening.take(self.buffer)
                if closed:
                    self._opening, self.state = None, "content"
            elif self.state in _NATIVE:
                events, self.buffer, self.state = self._native.take(
                    self.buffer, self.state, over
                )
                words = (e["content"] for e in events if e["type"] == "content")
                self._spoke = self._spoke or any(map(str.strip, words))
            else:
                events = self._machine()
                if self.state == "naked_json":
                    # A model's own form may open with a brace too, so its reader looks first.
                    self.state = "native"
                elif self.state not in _NATIVE:
                    yield from self._noted(events)
                    return
            yield from self._noted(events)

    def _machine(self) -> list:
        machine = (
            DeltaNormalizer._process_buffer_rs
            if _RS_AVAILABLE
            else DeltaNormalizer._process_buffer_py
        )
        events, self.buffer, self.state, self._depth, self._spoke, self.block = machine(
            self.buffer, self.state, self._depth, self._spoke, self.block, self._run_id
        )
        return events

    def _noted(self, events: list) -> Iterator[dict]:
        """The events to hand on, with the calls among them counted."""
        for event in events:
            kind = event["type"]
            if kind == "tool_call_raw_xml":
                event = self._in_tags(event["content"])
                kind = event["type"] if event else None
            if kind == "tool_call":
                self._begun.add(**event["content"], in_text=True)
                self._native.met_a_call()
            elif kind == "unread_call":
                self._lose()
                continue
            if event is not None:
                self._native.saw(event)
                yield event

    def _in_tags(self, block: str) -> Optional[dict]:
        """The call that a closed block holds. One that cannot be read is counted where it was
        meant as a call, and handed on to nobody."""
        parsed = DeltaNormalizer._extract_json(block)
        if parsed:
            arguments = parsed.get("arguments", {})
            if isinstance(arguments, dict):
                arguments = json.dumps(arguments)
            call = {"name": parsed.get("name"), "arguments": arguments}
            return {"type": "tool_call", "content": call, "run_id": self._run_id}
        logger.warning(
            "No tool call could be read from a tagged block of %d characters.",
            len(block),
        )
        if DeltaNormalizer._is_a_lost_call(block):
            self._lose()
        return None

    def _lose(self) -> None:
        self.unread += 1
        self._begun.add()
        self._native.met_a_call()


class DeltaNormalizer:
    FC_START, FC_END = "<fc>", "</fc>"
    TC_START, TC_END = "<tool_call>", "</tool_call>"
    TCODE_START, TCODE_END = "<tool_code>", "</tool_code>"
    MD_JSON_START = "```json"
    MD_END = "```"
    NAKED_JSON_START = "{"
    TH_START, TH_END = "<think>", "</think>"
    DEC_START, DEC_END = "<decision>", "</decision>"
    PLAN_START, PLAN_END = "<plan>", "</plan>"
    #: What a call in its model's own form may begin with. ``NativeCalls`` reads on from there, and
    #: gives back what is no call; Core's ``<fc>`` is among them for a model may put its form inside.
    NATIVE_OPENERS = (
        FC_START,
        TC_START,
        "<function=",
        "<TOOLCALL>",
        "<tool_calls>",
        "<|",
        "<｜",
        "</｜DSML｜",
        "</|DSML|",
        "<?DSML?",
        "</?DSML?",
    )
    MISTRAL_OPENER = "[TOOL_CALLS]"
    #: And what may do so only where it opens the reply.
    REPLY_OPENERS = ("[", "functools[", "to=functions.")
    CONTENT_TAGS = (
        (TCODE_START, "tool_code_xml"),
        (MD_JSON_START, "md_json_block"),
        (TH_START, "think"),
        (DEC_START, "decision"),
        (PLAN_START, "plan"),
    )

    @staticmethod
    def _extract_json(text: str) -> dict | None:
        """Find a complete tool call, respecting quoted braces and escapes."""

        decoder = json.JSONDecoder()
        start = text.find("{")

        while start >= 0:
            try:
                parsed, _ = decoder.raw_decode(text, start)
            except json.JSONDecodeError:
                pass
            else:
                if isinstance(parsed, dict):
                    name = parsed.get("name")
                    arguments = parsed.get("arguments")

                    if (
                        isinstance(name, str)
                        and name.strip()
                        and isinstance(arguments, dict)
                    ):
                        return parsed

                    if (
                        isinstance(name, str)
                        and name.strip()
                        and isinstance(arguments, str)
                    ):
                        try:
                            valid_arguments = json.loads(arguments)
                        except json.JSONDecodeError:
                            valid_arguments = None

                        if isinstance(valid_arguments, dict):
                            return parsed

            start = text.find("{", start + 1)

        return None

    @staticmethod
    def _is_a_lost_call(block: str, closed: bool = True) -> bool:
        """Whether a tagged block that cannot be read was meant as a call. A reply may also name
        the tags in its words, and what stands between or behind them is no call then.
        """
        if closed:
            return any(mark in block for mark in "{[<")
        return block.lstrip().startswith(("{", "[", "<"))

    @classmethod
    def _ends_with_a_call(cls, text: str) -> bool:
        """Whether a reply's words end with a call. One that goes on behind it speaks of it."""
        text = text.rpartition(cls.TH_END)[2].strip()
        text = text.removesuffix(cls.MD_END).rstrip()
        if not text.endswith(("}", "]", ">")):
            return False
        last = None
        for last in _CALL_IN_THE_WORDS.finditer(text):
            pass
        if last is None:
            return False
        mark, begins = last.group(), last.start()
        if mark == "<function=" and text.endswith("</function>"):
            return True  # an end that only a call has, whatever it holds
        if mark.endswith("{"):
            begins = last.end() - 1  # GPT-OSS: the brace that opens the arguments
        rest = _beside_its_values(_PARAMETER.sub(" ", text[begins:]))
        # a function's name, and the word "function" before it, at most
        return len(_WORD.findall(_CALL_MARKS.sub(" ", rest))) <= 2

    # ── The machine, in Rust and in Python ───────────────────────────────────
    @classmethod
    def _process_buffer_rs(
        cls,
        buffer: str,
        state: str,
        json_depth: int,
        has_emitted_text: bool,
        xml_tool_buffer: str,
        run_id: str,
    ):
        """Take ``buffer`` through the state machine, in Rust.

        Returns the events, what of the buffer waits for more text, and the other four as they
        are now. A closed block of a tool tag is a "tool_call_raw_xml" event: what it says is
        read here in Python. The machine leaves the buffer as it is where it stops for another
        reader, in the states "naked_json", "native" and "native_in_think".
        """
        events, buffer, state_int, json_depth, spoke, xml_tool_buffer = (
            _RS.process_buffer(
                buffer,
                _PY_STATE_TO_INT.get(state, _RS.ST_CONTENT),
                json_depth,
                int(has_emitted_text),
                xml_tool_buffer,
                run_id,
            )
        )
        state = _INT_TO_PY_STATE.get(state_int, "content")
        return events, buffer, state, json_depth, bool(spoke), xml_tool_buffer

    @classmethod
    def _first_mark(cls, text: str, *signs: str) -> int:
        """Where the first of ``signs`` stands, or Mistral's mark. A bracket that ends the text may
        be the beginning of that mark. -1 where there is none."""
        places = [text.find(sign) for sign in (*signs, cls.MISTRAL_OPENER)]
        for size in range(len(cls.MISTRAL_OPENER) - 1, 0, -1):
            if text.endswith(cls.MISTRAL_OPENER[:size]):
                places.append(len(text) - size)
                break
        return min((place for place in places if place >= 0), default=-1)

    @classmethod
    def _process_buffer_py(
        cls,
        buffer: str,
        state: str,
        json_depth: int,
        has_emitted_text: bool,
        xml_tool_buffer: str,
        run_id: str,
    ):
        """What ``_process_buffer_rs`` does, for where the extension is not built."""
        events: list = []

        def add(kind: str, text: str) -> None:
            events.append({"type": kind, "content": text, "run_id": run_id})

        while buffer:
            if state == "content":
                text = buffer.lstrip()
                if text and not has_emitted_text:
                    opens = text.startswith(cls.REPLY_OPENERS)
                    if opens or any(tag.startswith(text) for tag in cls.REPLY_OPENERS):
                        if text != buffer:
                            add("content", buffer[: -len(text)])
                            buffer = text
                        if opens:
                            state = "native"
                        break

                signs = ("<", "`") if has_emitted_text else ("<", "`", "{")
                cutoff = cls._first_mark(buffer, *signs)
                if cutoff:
                    words = buffer[:cutoff] if cutoff > 0 else buffer
                    has_emitted_text = has_emitted_text or bool(words.strip())
                    add("content", words)
                    buffer = buffer[len(words) :]
                    continue

                # What a brace opens that opens the reply is read as a whole block.
                if not has_emitted_text and buffer.startswith(cls.NAKED_JSON_START):
                    state = "naked_json"
                    break
                if buffer.startswith((*cls.NATIVE_OPENERS, cls.MISTRAL_OPENER)):
                    state = "native"
                    break

                tag, opened = next(
                    (pair for pair in cls.CONTENT_TAGS if buffer.startswith(pair[0])),
                    ("", state),
                )
                if tag:
                    state = opened
                    if state == "tool_code_xml":
                        xml_tool_buffer = ""
                    if tag == cls.MD_JSON_START:
                        # Markdown is display content, not a tool envelope.
                        has_emitted_text = True
                        add("content", tag)
                    buffer = buffer[len(tag) :]
                    continue

                tags = (tag for tag, _ in cls.CONTENT_TAGS)
                marks = (*tags, *cls.NATIVE_OPENERS, cls.MISTRAL_OPENER)
                if any(mark.startswith(buffer) for mark in marks):
                    break  # it may still become one
                has_emitted_text = has_emitted_text or bool(buffer[0].strip())
                add("content", buffer[0])
                buffer = buffer[1:]

            elif state in ("think", "plan", "decision"):
                end_tag, kind, marks = {
                    # a model may begin a call while it still thinks
                    "think": (
                        cls.TH_END,
                        "reasoning",
                        (*cls.NATIVE_OPENERS[1:], cls.MISTRAL_OPENER),
                    ),
                    "plan": (cls.PLAN_END, "plan", ()),
                    "decision": (cls.DEC_END, "decision", ()),
                }[state]
                cutoff = (
                    cls._first_mark(buffer, "<")
                    if state == "think"
                    else buffer.find("<")
                )
                if cutoff:
                    words = buffer[:cutoff] if cutoff > 0 else buffer
                    add(kind, words)
                    buffer = buffer[len(words) :]
                elif buffer.startswith(end_tag):
                    buffer = buffer[len(end_tag) :]
                    state = "content"
                elif marks and buffer.startswith(marks):
                    state = "native_in_think"
                    break
                elif any(mark.startswith(buffer) for mark in (end_tag, *marks)):
                    break
                else:
                    add(kind, buffer[0])
                    buffer = buffer[1:]

            elif state == "md_json_block":
                # Preserve both fences and their payload. Retain only a
                # possible partial closing delimiter between deltas.
                end = buffer.find(cls.MD_END)
                if end >= 0:
                    end += len(cls.MD_END)
                    add("content", buffer[:end])
                    buffer = buffer[end:]
                    state = "content"
                    continue
                keep = 0
                for size in range(1, len(cls.MD_END)):
                    if buffer.endswith(cls.MD_END[:size]):
                        keep = size
                if len(buffer) > keep:
                    add("content", buffer[: len(buffer) - keep])
                buffer = buffer[len(buffer) - keep :]
                break

            elif state in ("fc", "tool_call_xml", "tool_code_xml"):
                end_tag = {
                    "fc": cls.FC_END,
                    "tool_call_xml": cls.TC_END,
                    "tool_code_xml": cls.TCODE_END,
                }[state]
                if buffer.startswith(end_tag):
                    buffer = buffer[len(end_tag) :]
                    state = "content"
                    if xml_tool_buffer:
                        add("tool_call_raw_xml", xml_tool_buffer)
                        xml_tool_buffer = ""
                    continue
                if end_tag.startswith(buffer):
                    break
                # up to where the closing tag may begin, and over one sign that is none
                end = buffer.find(end_tag[0]) or 1
                piece = buffer[:end] if end > 0 else buffer
                xml_tool_buffer += piece
                add("call_arguments", piece)
                buffer = buffer[len(piece) :]

            else:
                break  # others read this state

        return events, buffer, state, json_depth, has_emitted_text, xml_tool_buffer

    # Raw Ergo is opt-in: these spellings in ordinary structured SSE content
    # are not evidence of control tokens. The caller must supply a decoded
    # raw assistant continuation with unambiguous control-token boundaries.
    _ERGO_TAGS = ("<ctrl0>", "<ctrl1>", "<ctrl2>", "<ctrl3>", "<ctrl4>", "<ctrl100>")
    _ERGO_CONTENT, _ERGO_REASONING, _ERGO_TOOL, _ERGO_DONE = range(4)

    @classmethod
    def _process_ergo_buffer_py(cls, buffer, state, quote, tool):
        """Return (events, residual, state, quote, tool); mirrors Rust ABI."""
        events = []
        pos = 0
        while pos < len(buffer):
            if state == cls._ERGO_DONE:
                if buffer[pos:].strip(" \t\r\n"):
                    raise ValueError("Ergo data after end of turn")
                pos = len(buffer)
                break
            if state == cls._ERGO_TOOL and quote:
                char = buffer[pos]
                tool += char
                pos += 1
                if quote == 2:
                    quote = 1
                elif char == "\\":
                    quote = 2
                elif char == '"':
                    quote = 0
                continue
            if buffer[pos] == "<":
                tail = buffer[pos:]
                tag = next((t for t in cls._ERGO_TAGS if tail.startswith(t)), None)
                if tag is None and any(t.startswith(tail) for t in cls._ERGO_TAGS):
                    break
                if tag is not None:
                    pos += len(tag)
                    if state == cls._ERGO_TOOL:
                        if tag != "<ctrl4>":
                            raise ValueError("Unexpected Ergo control in tool call")
                        events.append(("tool_call_raw_ergo", tool))
                        tool = ""
                        state = cls._ERGO_CONTENT
                    elif tag == "<ctrl0>":
                        pass
                    elif tag == "<ctrl1>":
                        state = cls._ERGO_REASONING
                    elif tag == "<ctrl2>":
                        state = cls._ERGO_CONTENT
                    elif tag == "<ctrl3>" and state == cls._ERGO_CONTENT:
                        state = cls._ERGO_TOOL
                    elif tag == "<ctrl100>" and state == cls._ERGO_CONTENT:
                        state = cls._ERGO_DONE
                    else:
                        raise ValueError("Unexpected Ergo control token")
                    continue
            if state == cls._ERGO_TOOL:
                char = buffer[pos]
                tool += char
                pos += 1
                if char == '"':
                    quote = 1
            else:
                end = buffer.find("<", pos + 1)
                if end == -1:
                    end = len(buffer)
                kind = "reasoning" if state == cls._ERGO_REASONING else "content"
                events.append((kind, buffer[pos:end]))
                pos = end
        return events, buffer[pos:], state, quote, tool

    @classmethod
    def _cut_off_arguments(cls, name: str, arguments: str) -> str:
        """The arguments of a call in a reply that its completion budget cut off.

        Kept when they are a complete JSON object, else ``{}``: such a call is never executed,
        it is recorded only so that the cut-off rule's text has a call to answer (spec 016,
        INV-COD-11), and a history must hold arguments that a provider can read back.
        """
        try:
            return cls._ergo_tool_payload(
                '{"name":' + json.dumps(name) + ',"arguments":' + arguments + "}"
            )["arguments"]
        except ValueError:
            return "{}"

    @staticmethod
    def _ergo_tool_payload(text):
        """Validate the complete envelope, not a JSON substring within it."""

        def unique_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate Ergo JSON key")
                result[key] = value
            return result

        def invalid_constant(_):
            raise ValueError("Invalid Ergo JSON constant")

        try:
            value = json.loads(
                text, object_pairs_hook=unique_pairs, parse_constant=invalid_constant
            )
            if (
                not isinstance(value, dict)
                or set(value) != {"name", "arguments"}
                or not isinstance(value["name"], str)
                or not value["name"].strip()
                or not isinstance(value["arguments"], dict)
            ):
                raise ValueError("Invalid Ergo tool envelope")
            return {
                "name": value["name"],
                "arguments": json.dumps(value["arguments"], allow_nan=False),
            }
        except (ValueError, TypeError, RecursionError):
            raise UnreadCall("Invalid Ergo tool envelope") from None

    @classmethod
    async def async_iter_ergo_raw(
        cls,
        raw_stream: AsyncGenerator[str, None],
        run_id: str,
        *,
        starts_in_reasoning: bool = True,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Normalize a raw Ergo continuation, never structured Bedrock SSE.

        The prompt normally opens reasoning. A raw source must retain the
        end-of-turn marker and distinguish actual controls from literal text.
        Calls are withheld until the entire raw turn validates.
        """
        if _RS_AVAILABLE:
            processor = getattr(_RS, "process_ergo_buffer", None)
            if processor is None:
                raise RuntimeError("Rust accelerator lacks raw Ergo support")
        else:
            processor = cls._process_ergo_buffer_py
        state = cls._ERGO_REASONING if starts_in_reasoning else cls._ERGO_CONTENT
        buffer, tool, quote = "", "", 0
        calls = []
        async for segment in raw_stream:
            if not isinstance(segment, str):
                raise ValueError("Raw Ergo requires a decoded text stream")
            events, buffer, state, quote, tool = processor(
                buffer + segment, state, quote, tool
            )
            for kind, value in events:
                if kind == "tool_call_raw_ergo":
                    calls.append(cls._ergo_tool_payload(value))
                    yield {"type": "call_arguments", "content": value, "run_id": run_id}
                else:
                    yield {"type": kind, "content": value, "run_id": run_id}
        if state != cls._ERGO_DONE or buffer or tool or quote:
            raise ValueError("Incomplete raw Ergo turn")
        for call in calls:
            yield {"type": "tool_call", "content": call, "run_id": run_id}
        yield {
            "type": "provider_finish",
            "reason": "tool_calls" if calls else "stop",
            "run_id": run_id,
        }

    @staticmethod
    def _pending_call(
        pending: dict, index: Any, call_id: Any, name: Any, *, numbered: bool
    ) -> dict:
        """The call that a fragment belongs to, among those that are under way.

        ``numbered``: by its number alone, as the protocol has it. Other servers number none of
        their calls, or give all of them the same number. There a fragment with a name begins a
        call of its own, unless its id says that it belongs to the one before it.
        """
        if numbered and index is None:
            index = 0
        same = next(
            (call for call in reversed(pending.values()) if call["index"] == index),
            None,
        )
        if same is not None and not numbered and name:
            known = same["id"]
            own = known != call_id if known and call_id else index is None
            same = None if own else same
        if same is None:
            same = {
                "index": index,
                "id": None,
                "function": {"name": "", "arguments": ""},
            }
            pending[len(pending)] = same
        return same

    @classmethod
    def _from_data(
        cls,
        data: dict,
        run_id: str,
        begun: _CallsBegun,
        *,
        strict: bool,
        cut_off: bool = False,
    ) -> Iterator[dict]:
        """The events of a call that came as data and is whole now.

        A server may send the call and leave its text in the reply. That is one call, so one that
        was handed on from the text is not handed on again.
        """
        name = data["function"]["name"]
        args = data["function"]["arguments"]
        if name or args.strip() not in ("", "{}"):
            begun.add(name, args)
        if not name or (not strict and begun.came_in_text(name, args)):
            return
        call = {"name": name, "arguments": args}
        if cut_off:
            call["arguments"] = cls._cut_off_arguments(name, args)
        if strict:
            call["id"] = data["id"]
        else:
            block = call_text(name, args)
            if block:
                yield {"type": "call_arguments", "content": block, "run_id": run_id}
        yield {"type": "tool_call", "content": call, "run_id": run_id}

    @classmethod
    async def async_iter_deltas(
        cls,
        raw_stream: AsyncGenerator[Any, None],
        run_id: str,
        *,
        strict_native_tool_calls: bool = False,
        native_only: bool = False,
        cut_off_calls: bool = False,
        cut_off_words: bool = False,
        model: Any = None,
        functions: Optional[Mapping[str, Any]] = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Normalise a provider's stream into Core's events, ending with ``provider_finish``.

        A call leaves as two events, whether it came as data or stands in the text: its
        ``call_arguments``, which are what Core's ``<fc>`` protocol has between its tags, and the
        ``tool_call`` itself. ``model`` and ``functions`` (the parameters of each function that the
        model was shown, by name) say which forms of a call the text may hold, and of what type
        the values in them are (``native_tool_calls``).

        ``cut_off_calls`` is a coding Run's (spec 016, INV-COD-11): a reply that its completion
        budget cut off (finish ``length``) with native tool calls under way hands the engine
        those calls, each with its arguments only when they are complete (else ``{}``), and
        the engine answers them with the cut-off rule's text instead of executing them. Without
        a call it ends like any other, and the engine reads the reason (INV-COD-39). A stream
        with strict native tool calls refuses such a reply for every other Run, unless
        ``cut_off_words`` is set: then the reply ends with the words that it has, as on every
        other stream, and one that was cut off in a call says so (``OutputLimitExceeded``).

        ``provider_finish`` also names the number of ``calls`` that the reply began, if any. A
        call that cannot be read appears nowhere else, so the engine compares (INV-COD-39), and
        ``unread`` is how many such calls were left out of the text. Its
        ``reason`` is Core's word (``finish_word``), and ``refusal`` where a coding Run's model
        declined in the field that a protocol has for it and said nothing else.
        """
        # Structured transports have already parsed model control tokens.
        strict_native_tool_calls = strict_native_tool_calls or native_only
        last_finish_reason = None
        sse_done = False
        malformed_frame = False
        declined = False
        begun = _CallsBegun()
        text = _ReplyText(run_id, begun, NativeCalls(run_id, model, functions))
        words = []
        pending_tool_calls: dict = {}

        answer = AnswerFrames(raw_stream)
        async for token in answer:
            is_dict = isinstance(token, dict)
            delta = {}
            finish_reason = None

            if native_only and not is_dict:
                raise BrokenAnswer("Invalid native inference frame")
            if is_dict:
                if token.get("_projectdavid_sse_malformed") is True:
                    malformed_frame = True
                    continue
                if token.get("_projectdavid_sse_done") is True:
                    if native_only and sse_done:
                        raise BrokenAnswer("Duplicate native transport termination")
                    sse_done = True
                    malformed_frame = malformed_frame or bool(
                        token.get("malformed_frame")
                    )
                    continue
                if token.get("error"):
                    error = token["error"]
                    if not isinstance(error, dict):
                        error = {"message": str(error)}

                    logger.error(
                        "PROVIDER_ERROR run=%s code=%r type=%r message=%r",
                        run_id,
                        server_words(error.get("code")),
                        server_words(error.get("type")),
                        server_words(error.get("message")),
                    )
                    raise (BrokenAnswer if answer.began else ProviderFault)(
                        "Provider returned an error in the inference stream"
                    )
                if native_only:
                    choices = token.get("choices")
                    if sse_done or not isinstance(choices, list):
                        raise BrokenAnswer("Invalid native inference choices")
                    if not choices:
                        # Usage-only frames are valid before transport DONE.
                        continue
                    if len(choices) != 1 or not isinstance(choices[0], dict):
                        raise BrokenAnswer("Invalid native inference choice")
                    delta = choices[0].get("delta", {})
                    finish_reason = choices[0].get("finish_reason")
                elif "done" in token or "message" in token or "response" in token:
                    if "message" in token:
                        delta = token.get("message", {})
                    else:
                        delta = {"content": token.get("response", "")}
                    if token.get("done"):
                        finish_reason = token.get("done_reason") or "stop"
                else:
                    choices = token.get("choices", [])
                    if not choices or not isinstance(choices, list):
                        continue
                    delta = choices[0].get("delta", {})
                    finish_reason = choices[0].get("finish_reason")
            else:
                if hasattr(token, "message"):
                    delta = getattr(token, "message", {})
                elif hasattr(token, "response"):
                    delta = {"content": getattr(token, "response", "")}
                if getattr(token, "done", False):
                    finish_reason = getattr(token, "done_reason", "stop")
            finish_reason = finish_word(finish_reason)

            # 1. Native API fields (reasoning, tool_calls)
            if native_only and (
                not is_dict
                or not isinstance(delta, dict)
                or last_finish_reason is not None
                or sse_done
            ):
                raise BrokenAnswer("Unexpected native inference frame")
            if finish_reason:
                last_finish_reason = finish_reason
            if isinstance(delta, dict):
                r_content = delta.get("reasoning_content") or delta.get("thinking")
                # Hyperbolic exposes reasoning as a separate text delta.
                if not r_content and "reasoning" in delta:
                    alias = delta["reasoning"]
                    if native_only or isinstance(alias, str):
                        r_content = alias
                t_calls = delta.get("tool_calls")
                seg = delta.get("content", "")
                declined = declined or bool(delta.get("refusal"))
            else:
                r_content = getattr(delta, "reasoning_content", None) or getattr(
                    delta, "thinking", None
                )
                if not r_content:
                    alias = getattr(delta, "reasoning", None)
                    if isinstance(alias, str):
                        r_content = alias
                t_calls = getattr(delta, "tool_calls", None)
                seg = getattr(delta, "content", "")

            if native_only and (
                (r_content is not None and not isinstance(r_content, str))
                or (seg is not None and not isinstance(seg, str))
                or (t_calls is not None and not isinstance(t_calls, list))
            ):
                raise BrokenAnswer("Invalid native inference delta")

            if r_content:
                yield {"type": "reasoning", "content": r_content, "run_id": run_id}

            if t_calls:
                for tc in t_calls:
                    if native_only and (
                        not isinstance(tc, dict)
                        or type(tc.get("index")) is not int  # noqa: E721
                        or tc["index"] < 0
                        or not isinstance(tc.get("function", {}), dict)
                        or tc.get("type", "function") != "function"
                    ):
                        raise BrokenAnswer("Invalid native tool delta")
                    if isinstance(tc, dict):
                        t_index = tc.get("index")
                        call_id = tc.get("id")
                        fn = tc.get("function", {})
                        fn_name = fn.get("name")
                        fn_args = fn.get("arguments", "")
                    else:
                        t_index = getattr(tc, "index", None)
                        call_id = getattr(tc, "id", None)
                        fn = getattr(tc, "function", None)
                        fn_name = getattr(fn, "name", None) if fn else None
                        fn_args = getattr(fn, "arguments", "") if fn else ""

                    if native_only and (
                        (
                            call_id is not None
                            and (not isinstance(call_id, str) or not call_id.strip())
                        )
                        or (fn_name is not None and not isinstance(fn_name, str))
                        or (
                            fn_args is not None and not isinstance(fn_args, (str, dict))
                        )
                    ):
                        raise BrokenAnswer("Invalid native tool fields")
                    if isinstance(fn_args, dict):
                        fn_args = json.dumps(fn_args)
                    elif fn_args is None:
                        fn_args = ""

                    tool_data = cls._pending_call(
                        pending_tool_calls,
                        t_index,
                        call_id,
                        fn_name,
                        numbered=strict_native_tool_calls,
                    )
                    if strict_native_tool_calls and call_id:
                        if (tool_data["id"] or call_id) != call_id:
                            raise BrokenAnswer(
                                "Native tool call changed its provider ID"
                            )
                    tool_data["id"] = call_id or tool_data["id"]
                    tool_data["function"]["name"] += fn_name or ""
                    tool_data["function"]["arguments"] += fn_args
                    for piece in (fn_name, fn_args):
                        if piece:
                            # Where calls may stand in the text as well, a call is handed on once
                            # it is whole. Its pieces say only that there is more of it.
                            yield {
                                "type": "call_arguments",
                                "content": piece if strict_native_tool_calls else "",
                                "run_id": run_id,
                            }

            if seg:
                words.append(seg)
                if native_only:
                    yield {"type": "content", "content": seg, "run_id": run_id}
                else:
                    # 2. The text: words, thoughts, and the calls that stand in it
                    for event in text.read(seg):
                        yield event

            # Where the text may hold the same calls, they are told apart once it is whole.
            hands_on = strict_native_tool_calls and not native_only
            if finish_reason == "tool_calls" and hands_on:
                for data in pending_tool_calls.values():
                    if not data["function"]["name"]:
                        raise BrokenAnswer(
                            "Native tool call is missing its function name"
                        )
                    for event in cls._from_data(data, run_id, begun, strict=True):
                        yield event
                pending_tool_calls.clear()
            elif (
                strict_native_tool_calls
                and pending_tool_calls
                and finish_reason
                and finish_reason != "tool_calls"
                and not (cut_off_calls and finish_reason == "length")
            ):
                if cut_off_words and finish_reason == "length":
                    raise OutputLimitExceeded()
                raise BrokenAnswer(
                    "Native tool call stream ended without tool_calls finish"
                )

        # What a reply that ends in the middle of something is, is told by what there is of it.
        for event in text.end():
            yield event

        # A transport [DONE] is not a model finish_reason. Only use it as a
        # compatibility fallback when the provider omitted the latter and the
        # normalizer has no incomplete protocol state. Never override length,
        # content_filter, error, or another explicit finish reason.
        effective_finish_reason = last_finish_reason
        # A reply with a frame that cannot be read is no whole one, whatever word for its end
        # its server has; one that already says it is none keeps its word, and so does
        # ``length``, which its model can be told of.
        if malformed_frame and (
            effective_finish_reason is None
            or not (
                broke_off(effective_finish_reason)
                or effective_finish_reason == "length"
            )
        ):
            effective_finish_reason = "malformed_sse"
        elif sse_done and last_finish_reason is None and text.settled:
            if not pending_tool_calls:
                effective_finish_reason = "stop"
            elif not strict_native_tool_calls:
                try:
                    complete = all(
                        data["function"]["name"].strip()
                        and isinstance(json.loads(data["function"]["arguments"]), dict)
                        for data in pending_tool_calls.values()
                    )
                except (ValueError, TypeError):
                    complete = False
                if complete:
                    effective_finish_reason = "tool_calls"
        if (
            declined
            and cut_off_calls
            and effective_finish_reason == "stop"
            and not (words or pending_tool_calls or begun)
        ):
            effective_finish_reason = "refusal"

        # A coding Run's reply that its completion budget cut off is handed over as far as it
        # came. Its native calls go to the engine, which answers each with the cut-off rule's
        # text and executes none (INV-COD-11); without a call the engine asks the model again
        # and tells it why (INV-COD-39). Any other Run's strict stream refuses a reply that was
        # cut off in a call, and ends with the words of any other where it was asked to.
        cut_off = bool(cut_off_calls and effective_finish_reason == "length")

        if native_only:
            # The managed transport emits DONE only after accounting finalization.
            # A complete batch must be validated before publishing any call.
            if not sse_done or malformed_frame:
                raise BrokenAnswer("Incomplete native inference stream")
            if not cut_off:
                whole = {"stop", "tool_calls", *(["length"] if cut_off_words else ())}
                if effective_finish_reason not in whole:
                    raise not_whole(effective_finish_reason)
                if bool(pending_tool_calls) != (
                    effective_finish_reason == "tool_calls"
                ):
                    raise BrokenAnswer("Native tool calls disagree with finish reason")

            validated = []
            seen_ids = set()
            for data in pending_tool_calls.values():
                name = data["function"]["name"]
                args = data["function"]["arguments"]
                call_id = data.get("id")
                if not name.strip() or not call_id or call_id in seen_ids:
                    raise BrokenAnswer("Invalid native tool identity")
                if cut_off:
                    validated_call = {
                        "name": name,
                        "arguments": cls._cut_off_arguments(name, args),
                    }
                else:
                    # Reuse the complete-envelope JSON validator, including rejection
                    # of duplicate keys, non-object arguments and nonfinite numbers.
                    validated_call = cls._ergo_tool_payload(
                        '{"name":' + json.dumps(name) + ',"arguments":' + args + "}"
                    )
                validated_call["id"] = call_id
                seen_ids.add(call_id)
                validated.append(validated_call)
            for call in validated:
                yield {"type": "tool_call", "content": call, "run_id": run_id}
            pending_tool_calls.clear()

        # ── Flush pending tool calls ──────────────────────────────────────────
        if pending_tool_calls:
            if strict_native_tool_calls and not cut_off:
                raise BrokenAnswer(
                    "Native tool call stream ended without tool_calls finish"
                )
            for data in pending_tool_calls.values():
                for event in cls._from_data(
                    data,
                    run_id,
                    begun,
                    strict=strict_native_tool_calls,
                    cut_off=cut_off,
                ):
                    yield event

        # ── Calls that are not whole ──────────────────────────────────────────
        if text.state in ("fc", "tool_call_xml", "tool_code_xml"):
            # The reply never closed this block. A worker closes it and tries to read it.
            block = text.block + text.buffer
            if parsed := cls._extract_json(block):
                begun.add(parsed["name"], parsed["arguments"])
            elif cls._is_a_lost_call(block, closed=False):
                begun.add()
        if not begun and cls._ends_with_a_call("".join(words)):
            begun.add()

        # ── What still waited for more text ───────────────────────────────────
        if text.buffer:
            kind = {
                "think": "reasoning",
                "plan": "plan",
                "decision": "decision",
                "fc": "call_arguments",
                "tool_call_xml": "call_arguments",
                "tool_code_xml": "call_arguments",
            }.get(text.state, "content")
            yield {"type": kind, "content": text.buffer, "run_id": run_id}

        logger.info(
            "PROVIDER_FINISH ▸ reason=%r sse_done=%s effective=%r run=%s",
            last_finish_reason,
            sse_done,
            effective_finish_reason,
            run_id,
        )
        yield {
            "type": "provider_finish",
            "reason": effective_finish_reason,
            "run_id": run_id,
            **({"calls": len(begun)} if begun else {}),
            **({"unread": text.unread} if text.unread else {}),
        }
