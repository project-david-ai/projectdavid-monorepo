# src/api/entities_api/clients/delta_normalizer.py
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, AsyncGenerator

from dotenv import load_dotenv
from projectdavid_common.utilities.logging_service import LoggingUtility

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

load_dotenv()
LOG = LoggingUtility()

# ── Rust accelerator ──────────────────────────────────────────────────────────
# delta_normalizer_rs replaces the legacy delta_normalizer_core C extension.
# Built with maturin: cd rust/delta_normalizer && maturin develop --release
# Falls back transparently to pure Python if the extension is not built.
try:
    import delta_normalizer_rs as _RS

    _RS_AVAILABLE = True
    LOG.info("DeltaNormalizer: Rust accelerator loaded (delta_normalizer_rs)")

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
        "kimi_router": _RS.ST_KIMI_ROUTER,
        "kimi_args": _RS.ST_KIMI_ARGS,
        "unicode_tool_router": _RS.ST_UNICODE_TOOL_ROUTER,
        "unicode_tool_parsing": _RS.ST_UNICODE_TOOL_PARSING,
        "unicode_tool_args": _RS.ST_UNICODE_TOOL_ARGS,
        "channel_reasoning": _RS.ST_CHANNEL_REASONING,
        "channel_tool_meta": _RS.ST_CHANNEL_TOOL_META,
        "channel_tool_payload": _RS.ST_CHANNEL_TOOL_PAYLOAD,
    }
    _INT_TO_PY_STATE: dict[int, str] = {v: k for k, v in _PY_STATE_TO_INT.items()}

except ImportError:
    _RS_AVAILABLE = False
    LOG.warning(
        "DeltaNormalizer: Rust accelerator not found — running pure Python. "
        "Build with:  cd rust/delta_normalizer && maturin develop --release"
    )


#: How a tool call begins that stands in a reply's words, where nobody reads it: a bare JSON one, and
#: those of open-weight models in forms of their own, which their server should have read.
_CALL_IN_THE_WORDS = re.compile(
    r'\{\s*"name"\s*:\s*"[^"]+"\s*,\s*"arguments"\s*:'
    r"|<\|tool_call_argument_begin\|>|<\|channel\|>commentary[^{]*<\|message\|>\s*\{"
    r"|<｜tool▁call▁begin｜>|<｜DSML｜|<\|python_tag\|>|\[TOOL_CALLS\]|<function="
)
#: A call's parameters written as tags, with what they hold.
_PARAMETER = re.compile(
    r"<(?:｜DSML｜)?parameter\b[^<>]*>.*?</(?:｜DSML｜)?parameter>", re.DOTALL
)
#: The other marks that a call is written with: tags, special tokens, code fences.
_CALL_MARKS = re.compile(r"```\w*|<[^<>]*>")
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


def _repaired(text: str) -> str:
    """``text`` with the repairs that the call parser makes before it reads a call."""
    for mark, plain in zip("\u2018\u2019\u201c\u201d", "''\"\""):
        text = text.replace(mark, plain)
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _reads_as_call(block: str) -> bool:
    """Whether the block that opens a reply is a tool call.

    By the call parser's rule that is an object with a name and arguments. A block that cannot be
    read and has both keys is one too: a call that was meant must not pass for the reply.
    """
    repaired = _repaired(block)
    for text in (block, repaired):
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
    return bool(_NAME_KEY.search(repaired) and _ARGUMENTS_KEY.search(repaired))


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
            head = _repaired("".join(self._held))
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

    def __len__(self) -> int:
        return len(self._calls)

    def add(self, name: Any = None, arguments: Any = None) -> None:
        """One call as it came. One without a name or whose arguments are no JSON object is like
        no other."""
        try:
            if isinstance(arguments, str):
                arguments = json.loads(arguments.strip() or "{}")
        except ValueError:
            arguments = None
        self._calls.add(
            (name, json.dumps(arguments, sort_keys=True))
            if name and isinstance(arguments, dict)
            else object()
        )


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
    CH_ANALYSIS = "<|channel|>analysis"
    CH_COMMENTARY = "<|channel|>commentary"
    CH_FINAL = "<|channel|>final"
    MSG_TAG = "<|message|>"
    CALL_TAG = "<|call|>"
    KIMI_SEC_START = "<|tool_calls_section_begin|>"
    KIMI_SEC_END = "<|tool_calls_section_end|>"
    KIMI_TC_START = "<|tool_call_begin|>"
    KIMI_ARG_START = "<|tool_call_argument_begin|>"
    KIMI_TC_END = "<|tool_call_end|>"
    UNICODE_TC_BEGIN = "<｜tool▁calls▁begin｜>"
    UNICODE_TC_END = "<｜tool▁calls▁end｜>"
    UNICODE_CALL_BEGIN = "<｜tool▁call▁begin｜>"
    UNICODE_CALL_END = "<｜tool▁call▁end｜>"
    UNICODE_SEP = "<｜tool▁sep｜>"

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
        asks_for_its_result = text.endswith("<|eom_id|>")  # Llama's end of a call
        text = text.removesuffix(cls.MD_END).rstrip()
        if not text.endswith(("}", "]", ">")):
            return False
        last = None
        for last in _CALL_IN_THE_WORDS.finditer(text):
            pass
        if last is None:
            return False
        # GPT-OSS: the mark takes in the brace that opens the arguments
        mark = last.group()
        # ends that only a call has, whatever it holds
        if asks_for_its_result and mark == "<|python_tag|>":
            return True
        if mark == "<function=" and text.endswith("</function>"):
            return True
        begins = last.start()
        if mark.endswith("{") and not mark.startswith("{"):
            begins = last.end() - 1
        rest = _beside_its_values(_PARAMETER.sub(" ", text[begins:]))
        # a function's name, and the word "function" before it, at most
        return len(_WORD.findall(_CALL_MARKS.sub(" ", rest))) <= 2

    # ── Rust-accelerated buffer processor ────────────────────────────────────
    @classmethod
    def _process_buffer_rs(
        cls,
        buffer: str,
        state_str: str,
        json_depth: int,
        has_emitted_text: bool,
        xml_tool_buffer: str,
        run_id: str,
    ):
        """
        Calls the Rust extension to process `buffer` through the state machine.

        Returns:
            (events, new_buffer, new_state_str, new_json_depth,
             new_has_emitted_text, new_xml_tool_buffer)

        The Rust layer emits "tool_call_raw_xml" events when it finishes an
        xml-tool block.  We intercept those here and convert them to proper
        "tool_call" events via _extract_json, keeping JSON parsing in Python.
        A block that cannot be read becomes an "unread_block" event, which the
        caller counts and does not hand on.
        """
        state_int = _PY_STATE_TO_INT.get(state_str, _RS.ST_CONTENT)

        events_raw, new_buf, new_state_int, new_depth, new_het, new_xml = (
            _RS.process_buffer(
                buffer,
                state_int,
                json_depth,
                int(has_emitted_text),
                xml_tool_buffer,
                run_id,
            )
        )

        events_out = []
        for ev in events_raw:
            if ev["type"] == "tool_call_raw_xml":
                parsed = cls._extract_json(ev["content"])
                if parsed:
                    name = parsed.get("name", "unknown_tool")
                    args = parsed.get("arguments", {})
                    if isinstance(args, dict):
                        args = json.dumps(args)
                    events_out.append(
                        {
                            "type": "tool_call",
                            "content": {"name": name, "arguments": args},
                            "run_id": run_id,
                        }
                    )
                else:
                    LOG.warning(
                        "Rust: failed to extract JSON from xml buffer of %d characters.",
                        len(ev["content"]),
                    )
                    events_out.append(
                        {"type": "unread_block", "content": ev["content"]}
                    )
            else:
                events_out.append(ev)

        new_state_str = _INT_TO_PY_STATE.get(new_state_int, "content")
        return (
            events_out,
            new_buf,
            new_state_str,
            new_depth,
            bool(new_het),
            new_xml,
        )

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

    @classmethod
    async def async_iter_deltas(
        cls,
        raw_stream: AsyncGenerator[Any, None],
        run_id: str,
        *,
        strict_native_tool_calls: bool = False,
        native_only: bool = False,
        cut_off_calls: bool = False,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Normalise a provider's stream into Core's events, ending with ``provider_finish``.

        ``cut_off_calls`` is a coding Run's (spec 016, INV-COD-11): a reply that its completion
        budget cut off (finish ``length``) with native tool calls under way hands the engine
        those calls, each with its arguments only when they are complete (else ``{}``), and
        the engine answers them with the cut-off rule's text instead of executing them. Without
        a call it ends like any other, and the engine reads the reason (INV-COD-39). A stream
        with strict native tool calls refuses such a reply for every other Run.

        ``provider_finish`` also names the number of ``calls`` that the reply began, if any. A
        call that cannot be read appears nowhere else, so the engine compares (INV-COD-39). Its
        ``reason`` is Core's word (``finish_word``), and ``refusal`` where a coding Run's model
        declined in the field that a protocol has for it and said nothing else.
        """
        # Structured transports have already parsed model control tokens.
        strict_native_tool_calls = strict_native_tool_calls or native_only
        buffer = ""
        state = "content"
        json_depth = 0
        opening = None  # reads the block in braces that the reply opens with
        has_emitted_text = False
        xml_tool_buffer = ""
        last_finish_reason = None
        sse_done = False
        malformed_frame = False
        declined = False
        begun = _CallsBegun()
        words = []

        pending_tool_calls: dict = defaultdict(
            lambda: {"index": 0, "function": {"name": "", "arguments": ""}}
        )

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

                    LOG.error(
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
                        t_index = tc.get("index", 0)
                        call_id = tc.get("id")
                        fn = tc.get("function", {})
                        fn_name = fn.get("name")
                        fn_args = fn.get("arguments", "")
                    else:
                        t_index = getattr(tc, "index", 0)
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

                    tool_data = pending_tool_calls[t_index]
                    if strict_native_tool_calls and call_id:
                        if tool_data.get("id", call_id) != call_id:
                            raise BrokenAnswer(
                                "Native tool call changed its provider ID"
                            )
                        tool_data["id"] = call_id
                    if fn_name:
                        tool_data["function"]["name"] += fn_name
                        yield {
                            "type": "call_arguments",
                            "content": fn_name,
                            "run_id": run_id,
                        }
                    if fn_args:
                        tool_data["function"]["arguments"] += fn_args
                        yield {
                            "type": "call_arguments",
                            "content": fn_args,
                            "run_id": run_id,
                        }

            seg = seg or ""

            if finish_reason == "tool_calls" and not native_only:
                for data in pending_tool_calls.values():
                    name = data["function"]["name"]
                    args = data["function"]["arguments"]
                    if strict_native_tool_calls and not name:
                        raise BrokenAnswer(
                            "Native tool call is missing its function name"
                        )
                    if name or args.strip() not in ("", "{}"):
                        begun.add(name, args)
                    if name:
                        content = {"name": name, "arguments": args}
                        if strict_native_tool_calls:
                            content["id"] = data.get("id")
                        yield {
                            "type": "tool_call",
                            "content": content,
                            "run_id": run_id,
                        }
                pending_tool_calls.clear()
            elif (
                strict_native_tool_calls
                and pending_tool_calls
                and finish_reason
                and finish_reason != "tool_calls"
                and not (cut_off_calls and finish_reason == "length")
            ):
                raise BrokenAnswer(
                    "Native tool call stream ended without tool_calls finish"
                )

            if not seg:
                continue

            words.append(seg)
            if native_only:
                yield {"type": "content", "content": seg, "run_id": run_id}
                continue

            buffer += seg

            # 2. Buffer → state machine (Rust accelerated when available)
            if _RS_AVAILABLE:
                # The machine stops in front of a brace that opens the reply. What that opens is
                # read by ``opening``, and the machine goes on with what stands behind it.
                while buffer:
                    if state == "naked_json":
                        opening = opening or _OpeningBlock(run_id)
                        events, buffer, over = opening.take(buffer)
                        for ev in events:
                            yield ev
                        if over:
                            opening, state = None, "content"
                        continue
                    (
                        events,
                        buffer,
                        state,
                        json_depth,
                        has_emitted_text,
                        xml_tool_buffer,
                    ) = cls._process_buffer_rs(
                        buffer,
                        state,
                        json_depth,
                        has_emitted_text,
                        xml_tool_buffer,
                        run_id,
                    )
                    for ev in events:
                        if ev["type"] == "unread_block":
                            if cls._is_a_lost_call(ev["content"]):
                                begun.add()
                            continue
                        if ev["type"] == "tool_call":
                            begun.add(**ev["content"])
                        yield ev
                    if state != "naked_json":
                        break
            else:
                # ── Pure-Python fallback ───────────────────────────────────
                while buffer:
                    yielded_something = False

                    if state == "content":
                        if (
                            "<" not in buffer
                            and "`" not in buffer
                            and "{" not in buffer
                        ):
                            if buffer.strip():
                                has_emitted_text = True
                            yield {
                                "type": "content",
                                "content": buffer,
                                "run_id": run_id,
                            }
                            buffer = ""
                            break

                        lt_idx = buffer.find("<")
                        bt_idx = buffer.find("`")
                        cur_idx = buffer.find("{")

                        if has_emitted_text:
                            cur_idx = -1

                        indices = [x for x in [lt_idx, bt_idx, cur_idx] if x != -1]

                        if not indices:
                            if buffer.strip():
                                has_emitted_text = True
                            yield {
                                "type": "content",
                                "content": buffer,
                                "run_id": run_id,
                            }
                            buffer = ""
                            break

                        cutoff = min(indices)

                        if cutoff > 0:
                            text_chunk = buffer[:cutoff]
                            if text_chunk.strip():
                                has_emitted_text = True
                            yield {
                                "type": "content",
                                "content": text_chunk,
                                "run_id": run_id,
                            }
                            buffer = buffer[cutoff:]

                        # What a brace opens that opens the reply is read as a whole block.
                        if not has_emitted_text and buffer.startswith(
                            cls.NAKED_JSON_START
                        ):
                            state = "naked_json"
                            continue

                        all_tags = [
                            (cls.CH_ANALYSIS, "channel_reasoning"),
                            (cls.CH_COMMENTARY, "channel_tool_meta"),
                            (cls.CH_FINAL, None),
                            (cls.MSG_TAG, None),
                            (cls.FC_START, "fc"),
                            (cls.TC_START, "tool_call_xml"),
                            (cls.TCODE_START, "tool_code_xml"),
                            (cls.MD_JSON_START, "md_json_block"),
                            (cls.TH_START, "think"),
                            (cls.DEC_START, "decision"),
                            (cls.PLAN_START, "plan"),
                            (cls.KIMI_SEC_START, "kimi_router"),
                            (cls.UNICODE_TC_BEGIN, "unicode_tool_router"),
                        ]

                        match_found = False
                        for tag, new_state in all_tags:
                            if buffer.startswith(tag):
                                if new_state:
                                    state = new_state
                                    if state in [
                                        "fc",
                                        "tool_call_xml",
                                        "tool_code_xml",
                                    ]:
                                        xml_tool_buffer = ""
                                buffer = buffer[len(tag) :]
                                if tag == cls.MD_JSON_START:
                                    # Markdown is display content, not a tool envelope.
                                    has_emitted_text = True
                                    yield {
                                        "type": "content",
                                        "content": tag,
                                        "run_id": run_id,
                                    }
                                yielded_something = True
                                match_found = True
                                break

                        if match_found:
                            continue

                        is_partial = any(tag.startswith(buffer) for tag, _ in all_tags)
                        if is_partial:
                            break
                        else:
                            char = buffer[0]
                            if char.strip():
                                has_emitted_text = True
                            yield {"type": "content", "content": char, "run_id": run_id}
                            buffer = buffer[1:]
                            yielded_something = True

                    elif state in ["think", "plan", "decision"]:
                        if state == "think":
                            end_tag, type_name = cls.TH_END, "reasoning"
                        elif state == "plan":
                            end_tag, type_name = cls.PLAN_END, "plan"
                        else:
                            end_tag, type_name = cls.DEC_END, "decision"

                        if "<" not in buffer:
                            yield {
                                "type": type_name,
                                "content": buffer,
                                "run_id": run_id,
                            }
                            buffer = ""
                            break

                        lt_idx = buffer.find("<")
                        if lt_idx > 0:
                            yield {
                                "type": type_name,
                                "content": buffer[:lt_idx],
                                "run_id": run_id,
                            }
                            buffer = buffer[lt_idx:]

                        if buffer.startswith(end_tag):
                            buffer = buffer[len(end_tag) :]
                            state = "content"
                            yielded_something = True
                            continue

                        if end_tag.startswith(buffer):
                            break

                        yield {
                            "type": type_name,
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "md_json_block":
                        # Preserve both fences and their payload. Retain only a
                        # possible partial closing delimiter between deltas.
                        end = buffer.find(cls.MD_END)
                        if end >= 0:
                            end += len(cls.MD_END)
                            yield {
                                "type": "content",
                                "content": buffer[:end],
                                "run_id": run_id,
                            }
                            buffer = buffer[end:]
                            state = "content"
                            yielded_something = True
                        else:
                            keep = 0
                            for size in range(1, len(cls.MD_END)):
                                if buffer.endswith(cls.MD_END[:size]):
                                    keep = size
                            cutoff = len(buffer) - keep
                            if cutoff:
                                yield {
                                    "type": "content",
                                    "content": buffer[:cutoff],
                                    "run_id": run_id,
                                }
                            buffer = buffer[cutoff:]
                            break

                    elif state in [
                        "fc",
                        "tool_call_xml",
                        "tool_code_xml",
                    ]:
                        end_tag = {
                            "fc": cls.FC_END,
                            "tool_call_xml": cls.TC_END,
                            "tool_code_xml": cls.TCODE_END,
                        }[state]

                        if buffer.startswith(end_tag):
                            buffer = buffer[len(end_tag) :]
                            state = "content"
                            yielded_something = True

                            if xml_tool_buffer:
                                parsed = cls._extract_json(xml_tool_buffer)
                                if parsed:
                                    name = parsed.get("name", "unknown_tool")
                                    args = parsed.get("arguments", {})
                                    if isinstance(args, dict):
                                        args = json.dumps(args)
                                    begun.add(name, args)
                                    yield {
                                        "type": "tool_call",
                                        "content": {"name": name, "arguments": args},
                                        "run_id": run_id,
                                    }
                                else:
                                    LOG.warning(
                                        "Failed to extract JSON from xml buffer of %d characters.",
                                        len(xml_tool_buffer),
                                    )
                                    if cls._is_a_lost_call(xml_tool_buffer):
                                        begun.add()
                                xml_tool_buffer = ""
                            continue

                        if end_tag.startswith(buffer):
                            break

                        first_char = end_tag[0]
                        idx = buffer.find(first_char)

                        if idx == -1:
                            xml_tool_buffer += buffer
                            yield {
                                "type": "call_arguments",
                                "content": buffer,
                                "run_id": run_id,
                            }
                            buffer = ""
                            break
                        elif idx > 0:
                            xml_tool_buffer += buffer[:idx]
                            yield {
                                "type": "call_arguments",
                                "content": buffer[:idx],
                                "run_id": run_id,
                            }
                            buffer = buffer[idx:]
                            yielded_something = True
                        else:
                            xml_tool_buffer += buffer[0]
                            yield {
                                "type": "call_arguments",
                                "content": buffer[0],
                                "run_id": run_id,
                            }
                            buffer = buffer[1:]
                            yielded_something = True

                    elif state == "naked_json":
                        opening = opening or _OpeningBlock(run_id)
                        events, buffer, over = opening.take(buffer)
                        for ev in events:
                            yield ev
                        if not over:
                            break
                        opening, state = None, "content"
                        yielded_something = True

                    elif state == "kimi_router":
                        if buffer.startswith(cls.KIMI_SEC_END):
                            buffer = buffer[len(cls.KIMI_SEC_END) :]
                            state = "content"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.KIMI_ARG_START):
                            buffer = buffer[len(cls.KIMI_ARG_START) :]
                            state = "kimi_args"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.KIMI_TC_START):
                            buffer = buffer[len(cls.KIMI_TC_START) :]
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.KIMI_TC_END):
                            buffer = buffer[len(cls.KIMI_TC_END) :]
                            yielded_something = True
                            continue
                        router_tags = [
                            cls.KIMI_SEC_END,
                            cls.KIMI_ARG_START,
                            cls.KIMI_TC_START,
                            cls.KIMI_TC_END,
                        ]
                        if any(tag.startswith(buffer) for tag in router_tags):
                            break
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "kimi_args":
                        if buffer.startswith(cls.KIMI_TC_END):
                            buffer = buffer[len(cls.KIMI_TC_END) :]
                            state = "kimi_router"
                            yielded_something = True
                            continue
                        if cls.KIMI_TC_END.startswith(buffer):
                            break
                        yield {
                            "type": "call_arguments",
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "unicode_tool_router":
                        if buffer.startswith(cls.UNICODE_TC_END):
                            buffer = buffer[len(cls.UNICODE_TC_END) :]
                            state = "content"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.UNICODE_CALL_BEGIN):
                            buffer = buffer[len(cls.UNICODE_CALL_BEGIN) :]
                            state = "unicode_tool_parsing"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.UNICODE_CALL_END):
                            buffer = buffer[len(cls.UNICODE_CALL_END) :]
                            yielded_something = True
                            continue
                        router_tags = [
                            cls.UNICODE_TC_END,
                            cls.UNICODE_CALL_BEGIN,
                            cls.UNICODE_CALL_END,
                        ]
                        if any(tag.startswith(buffer) for tag in router_tags):
                            break
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "unicode_tool_parsing":
                        if buffer.startswith(cls.UNICODE_SEP):
                            buffer = buffer[len(cls.UNICODE_SEP) :]
                            state = "unicode_tool_args"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.UNICODE_CALL_END):
                            buffer = buffer[len(cls.UNICODE_CALL_END) :]
                            state = "unicode_tool_router"
                            yielded_something = True
                            continue
                        check_tags = [cls.UNICODE_SEP, cls.UNICODE_CALL_END]
                        if any(tag.startswith(buffer) for tag in check_tags):
                            break
                        yield {
                            "type": "call_arguments",
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "unicode_tool_args":
                        if buffer.startswith(cls.UNICODE_CALL_END):
                            buffer = buffer[len(cls.UNICODE_CALL_END) :]
                            state = "unicode_tool_router"
                            yielded_something = True
                            continue
                        if cls.UNICODE_CALL_END.startswith(buffer):
                            break
                        yield {
                            "type": "call_arguments",
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "channel_reasoning":
                        if buffer.startswith(cls.CH_FINAL):
                            buffer = buffer[len(cls.CH_FINAL) :]
                            state = "content"
                            yielded_something = True
                            continue
                        if buffer.startswith(cls.CH_COMMENTARY):
                            buffer = buffer[len(cls.CH_COMMENTARY) :]
                            state = "channel_tool_meta"
                            yielded_something = True
                            continue
                        specials = [cls.CH_FINAL, cls.CH_COMMENTARY]
                        if any(tag.startswith(buffer) for tag in specials):
                            break
                        yield {
                            "type": "reasoning",
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    elif state == "channel_tool_meta":
                        if cls.MSG_TAG in buffer:
                            _, post = buffer.split(cls.MSG_TAG, 1)
                            state = "channel_tool_payload"
                            buffer = post
                            yielded_something = True
                        elif cls.CH_FINAL in buffer:
                            state = "content"
                            buffer = ""
                            yielded_something = True
                        else:
                            break

                    elif state == "channel_tool_payload":
                        exit_tags = [cls.CALL_TAG, cls.CH_FINAL, cls.CH_ANALYSIS]
                        if any(buffer.startswith(t) for t in exit_tags):
                            matched_t = next(
                                t for t in exit_tags if buffer.startswith(t)
                            )
                            state = (
                                "channel_reasoning"
                                if matched_t == cls.CH_ANALYSIS
                                else "content"
                            )
                            buffer = buffer[len(matched_t) :]
                            yielded_something = True
                            continue
                        if any(t.startswith(buffer) for t in exit_tags):
                            break
                        yield {
                            "type": "call_arguments",
                            "content": buffer[0],
                            "run_id": run_id,
                        }
                        buffer = buffer[1:]
                        yielded_something = True

                    if not yielded_something:
                        break

        # What a reply that ends in its opening block is, is told by what there is of it.
        if opening:
            for ev in opening.end():
                yield ev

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
        elif (
            sse_done
            and last_finish_reason is None
            and state == "content"
            and not buffer
        ):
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
        # and tells it why (INV-COD-39). Any other Run's strict stream refuses the reply.
        cut_off = bool(cut_off_calls and effective_finish_reason == "length")

        if native_only:
            # The managed transport emits DONE only after accounting finalization.
            # A complete batch must be validated before publishing any call.
            if not sse_done or malformed_frame:
                raise BrokenAnswer("Incomplete native inference stream")
            if not cut_off:
                if effective_finish_reason not in {"stop", "tool_calls"}:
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
            for idx, data in list(pending_tool_calls.items()):
                name = data["function"]["name"]
                args = data["function"]["arguments"]
                if name or args.strip() not in ("", "{}"):
                    begun.add(name, args)
                if name:
                    content = {"name": name, "arguments": args}
                    if cut_off:
                        content["arguments"] = cls._cut_off_arguments(name, args)
                        if strict_native_tool_calls:
                            content["id"] = data.get("id")
                    yield {"type": "tool_call", "content": content, "run_id": run_id}

        # ── Calls that are not whole ──────────────────────────────────────────
        if state in ("fc", "tool_call_xml", "tool_code_xml"):
            # The reply never closed this block. A worker closes it and tries to read it.
            block = xml_tool_buffer + buffer
            if parsed := cls._extract_json(block):
                begun.add(parsed["name"], parsed["arguments"])
            elif cls._is_a_lost_call(block, closed=False):
                begun.add()
        if not begun and cls._ends_with_a_call("".join(words)):
            begun.add()

        # ── Flush residual buffer ─────────────────────────────────────────────
        if buffer:
            if state in ["channel_reasoning", "think"]:
                yield {"type": "reasoning", "content": buffer, "run_id": run_id}
            elif state in [
                "channel_tool_payload",
                "fc",
                "tool_call_xml",
                "tool_code_xml",
            ]:
                yield {"type": "call_arguments", "content": buffer, "run_id": run_id}
            elif state == "decision":
                yield {"type": "decision", "content": buffer, "run_id": run_id}
            elif state == "plan":
                yield {"type": "plan", "content": buffer, "run_id": run_id}
            elif state in ("content", "md_json_block"):
                yield {"type": "content", "content": buffer, "run_id": run_id}

        LOG.info(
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
        }
