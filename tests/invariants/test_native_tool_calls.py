"""Run execution context (specs/005-run-execution): INV-RUN-25, a call in its model's own form.

Every model is trained to write a tool call in marks of its own, which its server is meant to read and
to send as data. A server that does not leaves them in the reply's text. Core read a few of these
forms, and of those only some of what their models write; the rest reached the client and the thread as
words, with the markup in them, and nothing was called (GAP-268).

The proofs give the stream normaliser what such a server sends, one transcript for each form. In
test_coding_reply_ends.py every worker that reads its calls from the text plays the forms of its own
models, with the engine and the sandbox's admission behind it. Core's image reads the tags of Core's own
protocol with a compiled module, which this suite does not build: that both readers find the same is
proved by Core's own tests (apps/core/tests/unit/test_native_tool_calls.py), which CI runs over both.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.engine.orchestrator_core import (
    OrchestratorCore,
    StreamState,
)
from src.api.entities_api.services import openai_compat_service as compatible
from src.api.entities_api.services.tool_arguments import shown_functions

#: Two calls that a model makes in one reply. The first one's text holds what marks are made of.
SEARCH = ("file_search", {"query_text": 'say "5 < 6"\n{yes}', "top_k": 5})
SNAPSHOT = ("browser_snapshot", {})
CALLS = [SEARCH, SNAPSHOT]
#: The functions that the model was shown, and the parameters of each.
FUNCTIONS = {
    "file_search": {
        "type": "object",
        "properties": {
            "query_text": {"type": "string"},
            "top_k": {"type": "integer"},
            "exact": {"type": ["boolean", "null"]},
            "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "page": {"type": ["integer", "string"]},
            "paths": {"type": "array"},
        },
    },
    "browser_snapshot": {"type": "object", "properties": {}},
}
TOOLS = [
    {"type": "function", "function": {"name": name, "parameters": parameters}}
    for name, parameters in FUNCTIONS.items()
]

GIVEN = json.dumps(SEARCH[1])
WHOLE = [json.dumps({"name": name, "arguments": given}) for name, given in CALLS]
LLAMA = [json.dumps({"name": name, "parameters": given}) for name, given in CALLS]
TEXT = SEARCH[1]["query_text"]

#: A model of each family, and the two calls as it writes them.
FORMS = {
    "Apriel": (
        "ServiceNow-AI/Apriel-1.6-15b-Thinker",
        f"<tool_calls>[{', '.join(WHOLE)}]</tool_calls>",
    ),
    "DeepSeek V3": (
        "deepseek-ai/DeepSeek-V3",
        "<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>file_search\n"
        f"```json\n{GIVEN}\n```<｜tool▁call▁end｜>\n<｜tool▁call▁begin｜>function<｜tool▁sep｜>"
        "browser_snapshot\n```json\n{}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>",
    ),
    "DeepSeek V3.1": (
        "deepseek-ai/DeepSeek-V3.1",
        f"<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>file_search<｜tool▁sep｜>{GIVEN}<｜tool▁call▁end｜>"
        "<｜tool▁call▁begin｜>browser_snapshot<｜tool▁sep｜>{}<｜tool▁call▁end｜><｜tool▁calls▁end｜>",
    ),
    "DeepSeek V4": (
        "deepseek-ai/DeepSeek-V4-Pro",
        '<｜DSML｜tool_calls>\n<｜DSML｜invoke name="file_search">\n'
        f'<｜DSML｜parameter name="query_text" string="true">{TEXT}</｜DSML｜parameter>\n'
        '<｜DSML｜parameter name="top_k" string="false">5</｜DSML｜parameter>\n</｜DSML｜invoke>\n'
        '<｜DSML｜invoke name="browser_snapshot">\n</｜DSML｜invoke>\n</｜DSML｜tool_calls>',
    ),
    "Gemma": (
        "google/gemma-4-27b-it",
        f'<|tool_call>call:file_search{{query_text:<|"|>{TEXT}<|"|>,top_k:5}}<tool_call|>'
        "<|tool_call>call:browser_snapshot{}<tool_call|>",
    ),
    "GLM": (
        "zai-org/GLM-4.7",
        f"<tool_call>file_search\n<arg_key>query_text</arg_key>\n<arg_value>{TEXT}</arg_value>\n"
        "<arg_key>top_k</arg_key>\n<arg_value>5</arg_value>\n</tool_call>\n"
        "<tool_call>browser_snapshot\n</tool_call>",
    ),
    "GPT-OSS": (
        "openai/gpt-oss-120b",
        "<|start|>assistant<|channel|>commentary to=functions.file_search <|constrain|>json"
        f"<|message|>{GIVEN}<|call|><|start|>assistant to=functions.browser_snapshot"
        "<|channel|>commentary json<|message|>{}<|call|>",
    ),
    "Kimi K2": (
        "moonshotai/Kimi-K2.5",
        "<|tool_calls_section_begin|><|tool_call_begin|>functions.file_search:0"
        f"<|tool_call_argument_begin|>{GIVEN}<|tool_call_end|><|tool_call_begin|>"
        "functions.browser_snapshot:1<|tool_call_argument_begin|>{}<|tool_call_end|>"
        "<|tool_calls_section_end|>",
    ),
    "Kimi K3": (
        "moonshotai/Kimi-K3",
        '<|open|>tools<|sep|><|open|>call tool="file_search" index="1"<|sep|>'
        f'<|open|>argument key="query_text" type="string"<|sep|>{TEXT}<|close|>argument<|sep|>'
        '<|open|>argument key="top_k" type="number"<|sep|>5<|close|>argument<|sep|>'
        '<|close|>call<|sep|><|open|>call tool="browser_snapshot" index="2"<|sep|>'
        "<|close|>call<|sep|><|close|>tools<|sep|>",
    ),
    "Llama 3": (
        "meta-llama/Llama-3.3-70B-Instruct",
        f"<|python_tag|>{'; '.join(LLAMA)}<|eom_id|>",
    ),
    "Llama 3.1": (
        "meta-llama/Meta-Llama-3.1-8B-Instruct",
        f"<function=file_search>{GIVEN}</function><function=browser_snapshot>{{}}</function>",
    ),
    "Llama 4": (
        "meta-llama/Llama-4-Maverick-17B-128E-Instruct",
        f"<|python_start|>[file_search(query_text={TEXT!r}, top_k=5), browser_snapshot()]"
        "<|python_end|>",
    ),
    "Mistral": (
        "mistralai/Mistral-7B-Instruct-v0.3",
        f"[TOOL_CALLS][{', '.join(WHOLE)}]",
    ),
    "Mistral, newer": (
        "mistralai/Ministral-3-14B-Instruct-2512",
        f"[TOOL_CALLS]file_search[ARGS]{GIVEN}[TOOL_CALLS]browser_snapshot[ARGS]{{}}",
    ),
    "Mistral, with ids": (
        "mistralai/Magistral-Small-2507",
        f"[TOOL_CALLS]file_search[CALL_ID]a1b2c3d4e[ARGS]{GIVEN}"
        "[TOOL_CALLS]browser_snapshot[CALL_ID]f5g6h7i8j[ARGS]{}",
    ),
    "Nemotron": (
        "nvidia/NVIDIA-Nemotron-Nano-9B-v2",
        f"<TOOLCALL>[{', '.join(WHOLE)}]</TOOLCALL>",
    ),
    "Qwen": (
        "Qwen/Qwen2.5-72B-Instruct",
        f"<tool_call>\n{WHOLE[0]}\n</tool_call>\n<tool_call>\n{WHOLE[1]}\n</tool_call>",
    ),
    "Qwen Coder": (
        "Qwen/Qwen3-Coder-Next",
        f"<tool_call>\n<function=file_search>\n<parameter=query_text>\n{TEXT}\n</parameter>\n"
        "<parameter=top_k>\n5\n</parameter>\n</function>\n</tool_call>\n<tool_call>\n"
        "<function=browser_snapshot>\n</function>\n</tool_call>",
    ),
}
#: Forms without a mark of their own. They are read where a reply opens with them.
OPENING = {
    "Llama 3": ("meta-llama/Llama-3.3-70B-Instruct", "; ".join(LLAMA)),
    "Llama 4": (
        "meta-llama/Llama-4-Scout-17B-16E-Instruct",
        f"[file_search(query_text={TEXT!r}, top_k=5), browser_snapshot()]",
    ),
    "Phi": ("microsoft/Phi-4-mini-instruct", f"functools[{', '.join(WHOLE)}]"),
    "GPT-OSS": (
        "openai/gpt-oss-120b",
        f"to=functions.file_search<|channel|>commentary json<|message|>{GIVEN}<|call|>"
        "<|start|>assistant<|channel|>commentary to=functions.browser_snapshot json"
        "<|message|>{}<|call|>",
    ),
}
DEEPSEEK, QWEN, GLM, KIMI = (
    FORMS[form][0] for form in ("DeepSeek V4", "Qwen Coder", "GLM", "Kimi K2")
)


def _stream(parts, finish="stop"):
    """What a server sends of a reply that comes in ``parts``: texts, or deltas of another sort."""
    deltas = [{"content": part} if isinstance(part, str) else part for part in parts]

    async def raw():
        for delta in deltas:
            yield {"choices": [{"index": 0, "delta": delta}]}
        yield {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}

    return raw()


def read(parts, model=None, functions=FUNCTIONS, finish="stop"):
    """What the normaliser hands on of a reply."""

    async def go():
        stream = DeltaNormalizer.async_iter_deltas(
            _stream(parts, finish), "run_1", model=model, functions=functions
        )
        return [event async for event in stream]

    *events, end = asyncio.run(go())

    def of(kind):
        return [e["content"] for e in events if e["type"] == kind]

    return SimpleNamespace(
        events=events,
        words="".join(of("content")),
        thoughts="".join(of("reasoning")),
        blocks=[text for text in of("call_arguments") if text],
        calls=[(call["name"], json.loads(call["arguments"])) for call in of("tool_call")],
        begun=end.get("calls", 0),
        unread=end.get("unread", 0),
    )


# --- what is a call --------------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", FORMS)
def test_calls_in_the_form_of_their_model_s_family_are_handed_on_as_core_writes_them(
    form,
):
    model, written = FORMS[form]
    text = f"I look.\n{written}\nI have asked."

    for parts in ([text], list(text)):  # at once, and sign by sign
        reply = read(parts, model)
        assert reply.calls == CALLS
        assert (reply.begun, reply.unread) == (2, 0)
        # the words around them are shown, and not one sign of the calls
        assert reply.words.split() == ["I", "look.", "I", "have", "asked."]
        if form != "Qwen":  # its block is Core's own, and its text is handed on as it comes
            # what a worker keeps of each is in Core's form, whose end no value can hold
            assert [json.loads(block) for block in reply.blocks] == [
                {"name": name, "arguments": given} for name, given in CALLS
            ]
            assert "<" not in "".join(reply.blocks)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", OPENING)
def test_a_form_without_a_mark_is_read_only_where_a_reply_opens_with_it(form):
    model, written = OPENING[form]
    for parts in ([written], list(written), [f"\n{written}\n"]):
        reply = read(parts, model)
        assert (reply.calls, reply.words.strip()) == (CALLS, "")
    # behind words it is none (GPT-OSS's second call has its marks)
    later = read([f"It is {written}"], model)
    assert later.calls == ([SNAPSHOT] if form == "GPT-OSS" else [])
    assert later.words.startswith("It is ") and "5 < 6" in later.words
    # and one that breaks off there was begun
    for parts in ([written[: written.index("5 < 6")]], list(written[: written.index("5 < 6")])):
        broken = read(parts, model)
        assert (broken.calls, broken.words) == ([], "")
        assert (broken.begun, broken.unread) == (1, 1)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", sorted({*FORMS} - {"Qwen"}))
def test_nothing_of_a_call_leaves_before_it_is_whole(form):
    """A part of a call could be run or shown, and the rest might never come. (Qwen's tag is one of
    Core's own protocol as well, whose blocks are handed on as they come.)"""
    model, written = FORMS[form]
    made = []
    for at in range(len(written) + 1):
        reply = read([written[:at]], model)
        made.append(len(reply.calls))
        assert reply.calls == CALLS[: made[-1]]
        # the rest is a call that was begun, or a part of a mark that says of no call yet
        assert reply.begun - made[-1] in (0, 1)
        assert reply.words.strip() in {"", "" if made[-1] else written[:at].strip()}
        assert len(reply.words.strip()) < len("<|tool_calls_section_begin|>")

    assert made == sorted(made) and made[-1] == 2


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", ["DeepSeek V3", "DeepSeek V3.1", "GPT-OSS", "Kimi K2"])
def test_whole_arguments_are_a_call_where_the_mark_behind_them_is_missing(form):
    """Many servers leave out the mark that ended the reply, or stop in the middle of it."""
    model, written = FORMS[form]
    end = written.rindex("}") + 1
    for at in (end, end + 1, len(written) - 1):
        for parts in ([written[:at]], list(written[:at])):
            reply = read(parts, model)
            assert (reply.calls, reply.words.strip(), reply.unread) == (CALLS, "", 0)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", FORMS)
def test_an_operator_s_own_name_for_a_model_says_nothing_of_its_form(form):
    _, written = FORMS[form]
    for name in (None, "our-finetune"):
        assert read([f"I look. {written}"], name).calls == CALLS


@pytest.mark.invariant("INV-RUN-25")
def test_a_value_has_the_type_that_its_function_declares():
    """Qwen and GLM write every value as text, and so may DeepSeek."""

    def in_tags(key, value):
        return (
            f"<tool_call><function=file_search><parameter={key}>\n{value}\n</parameter>"
            "</function></tool_call>"
        )

    for key, written, value in (
        ("query_text", "5", "5"),
        ("query_text", '"5"', '"5"'),
        ("page", "5", "5"),
        ("query_text", "  a\n\nb ", "  a\n\nb "),
        ("top_k", "5", 5),
        ("top_k", "5.0", 5),
        # one that does not fit stays as it is: the check of the arguments says what is wrong with it
        ("top_k", "many", "many"),
        ("top_k", "[5]", "[5]"),
        ("top_k", "true", "true"),
        ("exact", "true", True),
        ("exact", "True", True),
        ("exact", "null", None),
        ("note", "null", None),
        ("note", "true", "true"),
        ("paths", '["a", "b"]', ["a", "b"]),
        ("paths", "['a', 'b']", ["a", "b"]),
        ("unknown", "5", "5"),
    ):
        for parts in ([in_tags(key, written)], list(in_tags(key, written))):
            ((_, given),) = read(parts, QWEN).calls
            assert json.dumps(given) == json.dumps({key: value})  # 5 and not 5.0
    glm = "<tool_call>file_search<arg_key>top_k</arg_key><arg_value>5</arg_value></tool_call>"
    assert read([glm], GLM).calls == [("file_search", {"top_k": 5})]
    assert read([glm], GLM, functions=None).calls == [("file_search", {"top_k": "5"})]
    dsml = (
        '<｜DSML｜invoke name="file_search"><｜DSML｜parameter name="top_k">5</｜DSML｜parameter>'
        "</｜DSML｜invoke>"
    )
    assert read([dsml], DEEPSEEK).calls == [("file_search", {"top_k": 5})]


@pytest.mark.invariant("INV-RUN-25")
def test_the_functions_that_a_model_was_shown_are_those_of_its_instructions():
    message = f"You are an agent.\ntools:\n{json.dumps(TOOLS)}"
    assert shown_functions(message) == FUNCTIONS
    for nothing in ("You are an agent.", "tools:\n[{", None):
        assert shown_functions(nothing) == {}


#: What ends a text, or a whole call, in the forms that write a text as it is.
CLOSES = {
    "DeepSeek V4": "</｜DSML｜parameter>",
    "Gemma": "<tool_call|>",
    "GLM": "</arg_value>",
    "Kimi K3": "<|close|>argument<|sep|>",
    "Qwen Coder": "</parameter>",
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", CLOSES)
def test_a_value_may_hold_the_end_of_its_own_form(form):
    """An agent that works on the code of a reader of such calls writes them into its files."""
    model, written = FORMS[form]
    value = f"{CLOSES[form]} ends a text"
    text = written.replace(TEXT, value)
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert reply.calls == [("file_search", {"query_text": value, "top_k": 5}), SNAPSHOT]
        assert reply.words.strip() == ""


#: Calls of DeepSeek's in ways that its replies were seen to have and its template has not.
SEEN = {
    "a call that is a parameter, in our tags": '<fc>\n<｜DSML｜ parameter name="file_search">'
    '<｜DSML｜ parameter name="top_k" string="false">5</｜DSML｜ parameter></｜DSML｜ parameter>\n</fc>'
    "\n</fc>",
    "its bars lost on the way": '<?DSML? invoke name="file_search"><?DSML? parameter name="top_k" '
    'string="false">5</?DSML? parameter></?DSML? invoke>',
    "its arguments in one": '<｜DSML｜invoke name="file_search"><｜DSML｜parameter name="arguments" '
    'string="false">{"top_k": 5}</｜DSML｜parameter></｜DSML｜invoke>',
    "its arguments as JSON": '<｜DSML｜invoke name="file_search">{"top_k": 5}</｜DSML｜invoke>',
    "its marks with a space": '<｜DSML｜ calls>\n<｜DSML｜ invoke name="file_search">\n<｜DSML｜ '
    'parameter name="top_k" string="false">5</｜DSML｜ parameter>\n</｜DSML｜ invoke>\n</｜DSML｜ calls>',
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("way", SEEN)
def test_deepseek_s_markup_is_read_in_the_ways_that_it_was_seen(way):
    text = f"Here are the facts.\n{SEEN[way]}"
    for parts in ([text], list(text)):
        reply = read(parts, DEEPSEEK)
        assert reply.calls == [("file_search", {"top_k": 5})]
        assert (reply.words.strip(), reply.begun) == ("Here are the facts.", 1)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", ["DeepSeek V3.1", "DeepSeek V4", "GLM", "Kimi K2", "Qwen Coder"])
def test_a_call_among_the_thoughts_is_made_and_the_thoughts_go_on(form):
    model, written = FORMS[form]
    text = f"<think>I look.{written} And then?</think>Here it is."
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert reply.calls == CALLS
        assert reply.thoughts.split() == ["I", "look.", "And", "then?"]
        assert reply.words == "Here it is."


# --- what is none -----------------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", FORMS)
def test_a_form_that_stands_in_code_is_shown_as_written(form):
    model, written = FORMS[form]
    if "```" in written:
        return  # its own marks end the block of code
    text = f"It writes:\n\n```\n{written}\n```\n\nand `{written.splitlines()[0]}` begins it."
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.words, reply.begun) == ([], text, 0)


#: What stands before a form that Markdown shows as code without a fence, and before its lines.
BLOCKS = {
    "indented": ("Like this:\n\n", "    "),
    "indented with tabs, behind a heading": ("## Like this\n", "\t"),
    "indented, behind a rule": ("Like this:\n\n---\n", "    "),
    "indented, behind a block with a fence": ("Like this:\n\n~~~\nls\n~~~\n", "    "),
    "indented, behind a line of code": ("Like this:\n\n    ls\n", "    "),
    "indented, behind a list": ("- Write it.\n\nLike this:\n\n", "    "),
    "indented in an item of a list": ("- Write it.\n- Like this:\n\n", " " * 6),
    "indented in an item of an item": ("1. So:\n\n   - Like this:\n\n", " " * 9),
    "indented in a quote": ("> Like this:\n>\n", ">     "),
    "behind a mark for such a block": ("Like this:\n\n<pre>\n", ""),
    "behind such a mark with words of its own": ('Like this:\n\n<pre class="x">ls\n', ""),
    "in a fence that holds another, indented": ("Like this:\n\n```\nls\n    ```\n", ""),
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("block", BLOCKS)
@pytest.mark.parametrize("form", FORMS)
def test_a_form_in_a_block_of_code_without_a_fence_is_shown_as_written(form, block):
    (model, written), (before, indent) = FORMS[form], BLOCKS[block]
    shown = "".join(indent + line for line in written.splitlines(True))
    text = f"{before}{shown}\n\nThat is all."
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.words, reply.begun) == ([], text, 0)


#: What may stand before a call, and is no sign that the call is one that is only shown.
BEFORE = {
    "a list": "1. Look at it.\n2. Search for it.\n\n",
    "the item of a list that it stands in": "1. Search for it:\n   ",
    "the item of an item": "- Then:\n  - Search for it:\n\n    ",
    "white space alone": "\n     ",
    "a block": "Look:\n\n```\n`ls\n```\n",
    "a block in an item of a list": "- Look:\n\n  ~~~~\n  ~~~\n  ~~~~\n\nSo:\n",
    "a block that is an item of an item": "1. Look:\n   - ```\n     ls\n     ```\n",
    "an indented block": "Look:\n\n    ls `-l\n\n",
    "the last line of an indented block": "The fix:\n\n    return x + 1",
    "that of one behind an example": "So:\n\n    <tool_call>\n\nIt is:\n\n    return x + 1",
    "an indented line behind words": "I look:\n    ",
    "a line of an item whose words went on": "- Look at it,\nall of it:\n\n    ",
    "an indented item of a list": "Plan:\n\n    - look",
    "items behind words, and one in the next line": "Plan:\n    - look\n      - search\n        ",
    "another sort of block": "Look:\n\n<PRE>\nls\n</PRE>\n",
    "one that ends in its line": "Look:\n\n<pre>ls</pre>\n",
    "the name of such a block": "<pre> is the tag for that.\n",
    "a fence in an indented block": "Like this:\n\n    ```\n\n",
    "code in a line": "I look with ``ls`` and `ls -l`, and then I search. ",
    "a sign of code that ends with its line": "It's `ls that\n",
    "three signs around code in a line": "```ls``` shows it.\n",
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("before", BEFORE)
def test_a_call_behind_code_or_in_a_list_is_made(before):
    model, written = FORMS["Qwen Coder"]
    for parts in ([BEFORE[before] + written], list(BEFORE[before] + written)):
        reply = read(parts, model)
        assert (reply.calls, reply.words, reply.begun) == (CALLS, BEFORE[before], 2)


#: How two calls stand in indented lines that are no block of code: they go on with the words before.
INDENTED = {
    "one below the other": "{}\n    {}",
    "an empty line between them": "{}\n\n    {}",
    "words between them": "{}\n    Then this one:\n    {}",
    "behind one that nobody can read": "<tool_call>{{}}</tool_call>\n    {}\n    {}",
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("way", INDENTED)
@pytest.mark.parametrize("form", ["GLM", "Qwen", "Qwen Coder"])
def test_each_call_of_several_in_indented_lines_is_made(form, way):
    """The line of a call that was made looked like an empty one, and so the next line like code."""
    model, written = FORMS[form]
    first, second = (f"{call}</tool_call>" for call in written.split("</tool_call>")[:2])
    shown = "\n\nI wrote:\n\n    " + second.strip().replace("\n", "\n    ")
    text = "I do both:\n    " + INDENTED[way].format(first, second.strip()) + shown
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert reply.calls == CALLS
        # what it shows afterwards is an example again
        assert reply.words.endswith(shown) and reply.words.count("<tool_call>") == 1


#: Replies that hold marks and make no call, and who wrote them.
WORDS = {
    "another family's form": (KIMI, f"DeepSeek writes {FORMS['DeepSeek V4'][1]} there."),
    "and one in tags": (DEEPSEEK, "<function=browser_snapshot>\n</function> is how Qwen writes."),
    "the name of a mark": (DEEPSEEK, "It begins with <｜DSML｜invoke name=\"x\"> and a value."),
    "a mark alone": (KIMI, "The reader stops at <|tool_call_begin|> and reads on from there."),
    "one at the end": (KIMI, "The reader stops at <|tool_call_begin|>."),
    "DeepSeek's at the end": (DEEPSEEK, "I open each one with <｜tool▁call▁begin｜>."),
    "a tag at the end": ("zai-org/GLM-4.6", "(A call of mine opens with <tool_call>)."),
    "a name at the end": (QWEN, "Does yours open with <function=?"),
    "markup at the end": (DEEPSEEK, "Every one of them opens with <｜DSML｜."),
    "a word at the end": ("mistralai/Mistral-Small-3.2", "The marker is [TOOL_CALLS]."),
    "a comparison": (None, "Use a < b and b <| c, not [1, 2] or {x}, in <b>one</b> line."),
    "the mark of a call of K3's": (KIMI, 'It opens with <|open|>call tool="x"<|sep|> and a value.'),
    "a heading of a message": ("openai/gpt-oss-120b", "<|channel|>final<|message|>It is done."),
    "a list": (None, '["file_search", "browser_snapshot"] are the two functions.'),
    "a link": ("meta-llama/Llama-4-Scout-17B", "[file_search(x)](https://a.test) finds it."),
    "a function's own declaration": (
        "meta-llama/Llama-3.3-70B-Instruct",
        json.dumps({"name": "file_search", "parameters": FUNCTIONS["file_search"]}),
    ),
    "an object with another name": (
        "meta-llama/Llama-3.3-70B-Instruct",
        json.dumps({"name": "Ada", "parameters": {"age": 36}}),
    ),
}


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("what", WORDS)
def test_what_is_no_call_stays_the_words_that_it_is(what):
    model, text = WORDS[what]
    shown = text.rpartition("<|message|>")[2]  # GPT-OSS's heading is no word of its reply
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.words, reply.begun) == ([], shown, 0)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", ["GPT-OSS", "Llama 3", "Llama 4", "Nemotron", "Apriel", "Gemma"])
def test_a_thought_about_a_form_is_no_call_where_its_makers_read_none_there(form):
    model, written = FORMS[form]
    for name in (model, None):
        reply = read([f"<think>I could write {written}.</think>Done."], name)
        assert (reply.calls, reply.words) == ([], "Done.")
        assert "file_search" in reply.thoughts


@pytest.mark.invariant("INV-RUN-25")
def test_the_thoughts_and_the_words_of_gpt_oss_s_channels_are_told_apart():
    text = (
        "<|channel|>analysis<|message|>Hm.<|end|><|start|>assistant<|channel|>commentary<|message|>I "
        "look.<|end|><|start|>assistant<|channel|>commentary to=functions.browser_snapshot json"
        "<|message|>{}<|call|>"
    )
    for parts in ([text], list(text)):
        reply = read(parts, "openai/gpt-oss-120b")
        assert (reply.thoughts, reply.words) == ("Hm.", "I look.")
        assert (reply.calls, reply.begun) == ([SNAPSHOT], 1)


# --- what cannot be read ----------------------------------------------------------------------------


@pytest.mark.invariant("INV-RUN-25", "INV-COD-39")
@pytest.mark.parametrize("form", sorted({*FORMS} - {"Qwen"}))
def test_a_call_that_breaks_off_is_counted_and_neither_run_nor_shown(form):
    model, written = FORMS[form]
    text = "I look. " + written[: written.index("5 < 6")]
    for name in (model, None):
        for parts in ([text], list(text)):
            reply = read(parts, name)
            assert (reply.calls, reply.blocks) == ([], [])
            assert (reply.begun, reply.unread) == (1, 1)
            assert reply.words.strip() == "I look."


@pytest.mark.invariant("INV-RUN-25", "INV-COD-39")
@pytest.mark.parametrize("form", sorted({*FORMS} - {"Qwen"}))
def test_a_call_that_breaks_off_in_its_name_is_counted_and_not_shown(form):
    model, written = FORMS[form]
    text = "I look. " + written[: written.index("file_search") + 4]
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.words.strip()) == ([], "I look.")
        assert (reply.begun, reply.unread) == (1, 1)


def _dsml(name, *parameters, end="</｜DSML｜invoke>"):
    return f'<｜DSML｜invoke name="{name}">{"".join(parameters)}{end}'


def _parameter(key, value, attributes=""):
    return f'<｜DSML｜parameter name="{key}"{attributes}>{value}</｜DSML｜parameter>'


#: Calls that were begun and hold what no call can hold.
BROKEN = {
    "a name that no function has": (DEEPSEEK, _dsml("../../evil")),
    "a key twice": (DEEPSEEK, _dsml("f", _parameter("a", "1"), _parameter("a", "2"))),
    "no JSON where it says so": (DEEPSEEK, _dsml("f", _parameter("a", "x y", ' string="false"'))),
    "words in the call": (DEEPSEEK, _dsml("f", _parameter("a", "1"), "and so on")),
    "another call in it": (DEEPSEEK, _dsml("f", _dsml("g", _parameter("a", "1")), end="")),
    "closed by the wrong tag": (
        DEEPSEEK,
        f"<｜DSML｜calls>{_dsml('f', end='</｜DSML｜calls>')}",
    ),
    "a number that is none": (
        KIMI,
        '<|tool_call_begin|>f:0<|tool_call_argument_begin|>{"a": NaN}<|tool_call_end|>',
    ),
    "a key twice in JSON": (
        KIMI,
        '<|tool_call_begin|>f:0<|tool_call_argument_begin|>{"a": 1, "a": 2}<|tool_call_end|>',
    ),
    "no object": (KIMI, "<|tool_call_begin|>f:0<|tool_call_argument_begin|>[1]<|tool_call_end|>"),
    "a parameter twice in tags": (
        QWEN,
        "<tool_call><function=f><parameter=a>\n1\n</parameter><parameter=a>\n2\n</parameter>"
        "</function></tool_call>",
    ),
    "a value without its key": (
        GLM,
        "<tool_call>f<arg_key>a</arg_key>1</tool_call>",
    ),
    "a tool of Llama's own": (
        "meta-llama/Llama-3.3-70B-Instruct",
        '<|python_tag|>brave_search.call(query="Paris")<|eom_id|>',
    ),
    "a list that is not whole": ("mistralai/Mistral-7B", '[TOOL_CALLS][{"name": "f"'),
}


@pytest.mark.invariant("INV-RUN-25", "INV-COD-39")
@pytest.mark.parametrize("what", BROKEN)
def test_a_call_that_nobody_can_read_is_counted_and_neither_run_nor_shown(what):
    model, written = BROKEN[what]
    text = f"I look. {written}"
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.blocks) == ([], [])
        assert (reply.begun, reply.unread) == (1, 1)
        assert reply.words.strip() == "I look."


@pytest.mark.invariant("INV-RUN-25", "INV-COD-39")
def test_an_engine_hears_of_a_call_while_it_still_comes():
    """A coding Run may be stopped in the middle of a long argument: each piece is an event."""
    _, written = FORMS["Qwen Coder"]
    at = written.index(TEXT)
    pieces = [written[:at], *TEXT, written[at + len(TEXT) :]]
    empty = [e for e in read(pieces, QWEN).events if e["type"] == "call_arguments"]
    assert len([e for e in empty if not e["content"]]) >= len(TEXT)
    # and a reply that only opens with a brace is no call on its way
    assert not [e for e in read(list('{"a": 1}'), None).events if e["type"] != "content"]


@pytest.mark.invariant("INV-RUN-25")
def test_a_worker_s_text_holds_each_call_once_and_no_empty_one():
    """Two readers of the events keep the text of a turn, and a turn's calls are read from it."""

    class Worker(OrchestratorCore):
        stream = _execute_stream_request = _get_client_instance = None

    core = object.__new__(Worker)
    _, written = FORMS["Qwen Coder"]
    broken = written[: written.index("5 < 6")]
    for text, calls in ((f"I look.{written}", CALLS), (f"I look.{broken}", [])):
        block, kept, state = None, "", StreamState()
        for event in read(list(text), QWEN).events:
            core._update_stream_state(event, state)
            block, kept, *_ = core._handle_chunk_accumulation(event, block, kept, "", "")
        for turn in (kept, state.accumulated):
            words, *blocks = turn.split("<fc>")
            assert words.strip() == "I look."
            held = [json.loads(block.strip().removesuffix("</fc>")) for block in blocks]
            assert [(call["name"], call["arguments"]) for call in held] == calls


@pytest.mark.invariant("INV-RUN-25")
def test_a_reply_that_repeats_itself_or_has_no_lines_is_read_in_its_time():
    """A model in a loop writes the same mark for ever, and one line can be a whole reply. Other
    Runs of the process wait while it is read."""
    for mark in ("<fc>", "<fc> ", "<fc><tool_call>", "<tool_call>", "`<fc>` "):
        assert read([mark * 3_000], QWEN).calls == []
    began, line = time.monotonic(), ("a<b " + "x" * 36) * 50_000
    reply = read([line[at : at + 50] for at in range(0, len(line), 50)], QWEN)
    assert reply.words == line and time.monotonic() - began < 4


# --- one call, once ---------------------------------------------------------------------------------


def _data(*calls, **numbers):
    return {
        "tool_calls": [
            {**numbers, "id": identity, "function": {"name": name, "arguments": written}}
            for identity, name, written in calls
        ]
    }


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("finish", ["tool_calls", "stop"])
def test_a_call_that_came_as_data_and_stands_in_the_text_is_made_once(finish):
    """Some servers send the call and leave its text in the reply."""
    _, written = FORMS["Qwen Coder"]
    data = _data(("call_1", "file_search", GIVEN), index=0)
    for parts in ([data, written], [written, data]):
        reply = read(parts, QWEN, finish=finish)
        assert sorted(reply.calls) == sorted(CALLS) and reply.begun == 2
        assert len(reply.blocks) == 2
    # twice as data is two, as the server says, and a worker runs the same call once
    twice = [_data((f"call_{n}", "file_search", GIVEN), index=n) for n in range(2)]
    assert read([*twice, written], QWEN, finish=finish).calls.count(SEARCH) == 2


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("finish", ["tool_calls", "stop"])
@pytest.mark.parametrize("form", ["DeepSeek V3", "DeepSeek V3.1", "GPT-OSS", "Kimi K2"])
def test_so_it_is_where_the_mark_that_ends_its_text_is_missing(form, finish):
    """Such a call is whole only once the reply has ended."""
    model, written = FORMS[form]
    left = written[: written.rindex("}") + 1]
    data = _data(("call_1", *map(str, (SNAPSHOT[0], SNAPSHOT[1]))), index=0)
    for parts in ([data, left], [left, data]):
        reply = read(parts, model, finish=finish)
        assert (reply.calls, reply.begun, len(reply.blocks)) == (CALLS, 2, 2)


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("numbers", [{}, {"index": 0}], ids=["without", "all the same"])
def test_calls_as_data_are_told_apart_where_their_server_does_not_number_them(numbers):
    parts = [
        _data(("a", "file_search", GIVEN[:9]), **numbers),
        _data((None, None, GIVEN[9:]), **numbers),
        _data(("b", "browser_snapshot", "{}"), **numbers),
    ]
    reply = read(parts, finish="tool_calls")
    assert (reply.calls, reply.begun) == (CALLS, 2)
    assert [json.loads(block)["name"] for block in reply.blocks] == [n for n, _ in CALLS]


# --- the compatible route ---------------------------------------------------------------------------


def _local(text, model, tools=TOOLS):
    parts = [text] if isinstance(text, str) else text

    async def go():
        reply = compatible.local_reply(_stream(parts), "req_1", model=model, tools=tools)
        return [event async for event in reply]

    return asyncio.run(go())


@pytest.mark.invariant("INV-RUN-25")
@pytest.mark.parametrize("form", FORMS)
def test_a_client_of_the_compatible_route_gets_the_calls_as_data(form):
    model, written = FORMS[form]
    events = _local(f"I look. {written}", model)
    made = [value for kind, value in events if kind == "tool_call"]
    assert [(call["name"], json.loads(call["arguments"])) for call in made] == CALLS
    assert [call["index"] for call in made] == [0, 1]
    said = "".join(value for kind, value in events if kind == "content")
    assert said.strip() == "I look." and ("finish", "tool_calls") in events


@pytest.mark.invariant("INV-RUN-25")
def test_a_client_of_the_compatible_route_is_told_of_a_call_that_nobody_can_read():
    """It would take the words before the call for the whole answer."""
    for model, written in BROKEN.values():
        with pytest.raises(compatible.ProviderProtocolError):
            _local(f"I look. {written}", model)
    # words that only speak of a form are an answer
    model, text = WORDS["another family's form"]
    events = _local(text, model)
    assert "".join(value for kind, value in events if kind == "content") == text
    assert ("finish", "stop") in events


@pytest.mark.invariant("INV-RUN-25")
def test_a_client_of_the_compatible_route_hears_nothing_of_an_empty_slot():
    """Some servers send one beside the words of a reply. It says of a call, and there is none."""
    slot = {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}
    events = _local(["It is", slot, " done."], KIMI)
    assert events == [("content", "It is"), ("content", " done."), ("finish", "stop"), ("done", None)]
