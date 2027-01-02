"""Calls in the forms that models write of themselves, read by both engines of the normaliser.

Each family's form is written by a builder below, as the model's own chat template or its server's
reader has it. No external services.
"""

import asyncio
import json
import os
import random
from types import SimpleNamespace

import pytest

from src.api.entities_api.clients import delta_normalizer as module
from src.api.entities_api.clients import native_tool_calls as native
from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer
from src.api.entities_api.orchestration.engine.orchestrator_core import (
    OrchestratorCore,
    StreamState,
)
from src.api.entities_api.services.openai_compat_service import (
    ProviderProtocolError,
    local_reply,
)
from src.api.entities_api.services.tool_arguments import shown_functions

BAR, JOIN = "\uff5c", "\u2581"
DSML = f"{BAR}DSML{BAR}"


# --- the forms ------------------------------------------------------------------------------------


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _text(value):
    return value if isinstance(value, str) else _json(value)


def _listed(calls):
    return _json([{"name": name, "arguments": given} for name, given in calls])


def _token(*words):
    return f"<{BAR}{JOIN.join(words)}{BAR}>"


def hermes(calls):
    return "\n".join(
        f'<tool_call>\n{_json({"name": name, "arguments": given})}\n</tool_call>'
        for name, given in calls
    )


def qwen_bare(calls):
    def one(name, given):
        pairs = (
            f"<parameter={key}>\n{_text(value)}\n</parameter>\n"
            for key, value in given.items()
        )
        return f"<function={name}>\n{''.join(pairs)}</function>"

    return "\n".join(one(*call) for call in calls)


def qwen_coder(calls):
    return "\n".join(
        f"<tool_call>\n{qwen_bare([call])}\n</tool_call>" for call in calls
    )


def glm(calls):
    def one(name, given):
        pairs = (
            f"<arg_key>{key}</arg_key>\n<arg_value>{_text(value)}</arg_value>\n"
            for key, value in given.items()
        )
        return f"\n<tool_call>{name}\n{''.join(pairs)}</tool_call>"

    return "".join(one(*call) for call in calls)


def kimi(calls):
    return (
        "<|tool_calls_section_begin|>"
        + "".join(
            f"<|tool_call_begin|>functions.{name}:{index}<|tool_call_argument_begin|>"
            f"{_json(given)}<|tool_call_end|>"
            for index, (name, given) in enumerate(calls)
        )
        + "<|tool_calls_section_end|>"
    )


def kimi_k3(calls):
    kinds = {
        str: "string",
        bool: "boolean",
        int: "number",
        list: "array",
        dict: "object",
    }

    def one(index, name, given):
        pairs = (
            f'<|open|>argument key="{key}" type="{kinds[type(value)]}"<|sep|>'
            f"{_text(value)}<|close|>argument<|sep|>"
            for key, value in given.items()
        )
        return (
            f'<|open|>call tool="{name}" index="{index}"<|sep|>{"".join(pairs)}'
            "<|close|>call<|sep|>"
        )

    made = "".join(one(index, *call) for index, call in enumerate(calls, start=1))
    return f"<|open|>tools<|sep|>{made}<|close|>tools<|sep|>"


def deepseek_v3(calls):
    begin, sep = _token("tool", "call", "begin"), _token("tool", "sep")
    made = "\n".join(
        f"{begin}function{sep}{name}\n```json\n{_json(given)}\n```"
        + _token("tool", "call", "end")
        for name, given in calls
    )
    return _token("tool", "calls", "begin") + made + _token("tool", "calls", "end")


def deepseek_v31(calls):
    begin, sep = _token("tool", "call", "begin"), _token("tool", "sep")
    made = "".join(
        f"{begin}{name}{sep}{_json(given)}{_token('tool', 'call', 'end')}"
        for name, given in calls
    )
    return _token("tool", "calls", "begin") + made + _token("tool", "calls", "end")


def invoke(name, given, mark=DSML):
    pairs = "".join(
        f'<{mark}parameter name="{key}" string="{_json(isinstance(value, str))}">'
        f"{_text(value)}</{mark}parameter>\n"
        for key, value in given.items()
    )
    return f'<{mark}invoke name="{name}">\n{pairs}</{mark}invoke>\n'


def dsml(around, mark=DSML):
    def write(calls):
        made = "".join(invoke(name, given, mark) for name, given in calls)
        return f"<{mark}{around}>\n{made}</{mark}{around}>"

    return write


def gpt_oss(calls):
    return "<|channel|>analysis<|message|>Let me see.<|end|>" + "".join(
        f"<|start|>assistant<|channel|>commentary to=functions.{name} "
        f"<|constrain|>json<|message|>{_json(given)}<|call|>"
        for name, given in calls
    )


def gpt_oss_role(calls):
    return "".join(
        f"<|start|>assistant to=functions.{name}<|channel|>commentary json<|message|>"
        f"{_json(given)}<|call|>"
        for name, given in calls
    )


def llama_bare(calls):
    return "; ".join(
        _json({"name": name, "parameters": given}) for name, given in calls
    )


def llama_tag(calls):
    return f"<|python_tag|>{llama_bare(calls)}<|eom_id|>"


def llama_function(calls):
    return "".join(
        f"<function={name}>{_json(given)}</function>" for name, given in calls
    )


def llama4_bare(calls):
    def one(name, given):
        return (
            f"{name}({', '.join(f'{key}={value!r}' for key, value in given.items())})"
        )

    return f"[{', '.join(one(*call) for call in calls)}]"


def llama4(calls):
    return f"<|python_start|>{llama4_bare(calls)}<|python_end|>"


def mistral_list(calls):
    return f"[TOOL_CALLS]{_listed(calls)}"


def mistral_args(calls):
    return "".join(f"[TOOL_CALLS]{name}[ARGS]{_json(given)}" for name, given in calls)


def mistral_plain(calls):
    return "".join(f"[TOOL_CALLS]{name}{_json(given)}" for name, given in calls)


def phi(calls):
    return f"functools{_listed(calls)}"


def gemma(calls):
    def put(value):
        if isinstance(value, str):
            return f'<|"|>{value}<|"|>'
        if isinstance(value, dict):
            return "{" + ",".join(f"{k}:{put(v)}" for k, v in value.items()) + "}"
        if isinstance(value, list):
            return f"[{','.join(map(put, value))}]"
        return _json(value)

    return "".join(
        f"<|tool_call>call:{name}{put(given)}<tool_call|>" for name, given in calls
    )


def nemotron(calls):
    return f"<TOOLCALL>{_listed(calls)}</TOOLCALL>"


def apriel(calls):
    return f"<tool_calls>{_listed(calls)}</tool_calls>"


#: Every form, and a model that writes it.
FORMS = {
    "apriel": (apriel, "ServiceNow-AI/Apriel-1.6-15b-Thinker"),
    "deepseek_v3": (deepseek_v3, "deepseek-ai/DeepSeek-V3"),
    "deepseek_v31": (deepseek_v31, "deepseek-ai/DeepSeek-V3.1"),
    "deepseek_v32": (dsml("function_calls"), "deepseek-ai/DeepSeek-V3.2"),
    "deepseek_v4": (dsml("tool_calls"), "deepseek-ai/DeepSeek-V4-Pro"),
    "deepseek_v41": (dsml("calls", f"{DSML} "), "deepseek-ai/DeepSeek-V4.1"),
    "gemma": (gemma, "google/gemma-4-27b-it"),
    "glm": (glm, "zai-org/GLM-4.7"),
    "gpt_oss": (gpt_oss, "openai/gpt-oss-120b"),
    "gpt_oss_role": (gpt_oss_role, "openai/gpt-oss-20b"),
    "hermes": (hermes, "Qwen/Qwen2.5-72B-Instruct"),
    "kimi": (kimi, "moonshotai/Kimi-K2.5"),
    "kimi_k3": (kimi_k3, "moonshotai/Kimi-K3"),
    "llama4": (llama4, "meta-llama/Llama-4-Maverick-17B-128E-Instruct"),
    "llama4_bare": (llama4_bare, "meta-llama/Llama-4-Scout-17B-16E-Instruct"),
    "llama_bare": (llama_bare, "meta-llama/Llama-3.3-70B-Instruct"),
    "llama_function": (llama_function, "meta-llama/Meta-Llama-3.1-8B-Instruct"),
    "llama_tag": (llama_tag, "meta-llama/Llama-3.3-70B-Instruct"),
    "mistral_args": (mistral_args, "mistralai/Ministral-3-14B-Instruct-2512"),
    "mistral_list": (mistral_list, "mistralai/Mistral-7B-Instruct-v0.3"),
    "mistral_plain": (mistral_plain, "mistralai/Mistral-Small-24B-Instruct-2501"),
    "nemotron": (nemotron, "nvidia/NVIDIA-Nemotron-Nano-9B-v2"),
    "nemotron3": (qwen_coder, "nvidia/Nemotron-3-Nano-30B"),
    "phi": (phi, "microsoft/Phi-4-mini-instruct"),
    "qwen_bare": (qwen_bare, "Qwen/Qwen3-Coder-480B-A35B-Instruct"),
    "qwen_coder": (qwen_coder, "Qwen/Qwen3-Coder-Next"),
}
#: Those that have no mark of their own. They are read only where they open the reply.
WITHOUT_A_MARK = {"llama4_bare", "llama_bare", "phi"}
#: Those that a model may write before its thoughts have ended, and their forms do it.
IN_THOUGHT = {
    *(form for form in FORMS if form.startswith(("deepseek", "kimi", "mistral"))),
    "glm",
    "nemotron3",
    "qwen_coder",
}

_STRING, _INTEGER = {"type": "string"}, {"type": "integer"}
#: The functions that the model was shown, and the parameters of each.
FUNCTIONS = {
    "get_weather": {
        "type": "object",
        "properties": {
            "city": _STRING,
            "days": _INTEGER,
            "units": {"type": "object"},
            "hours": {"type": "array"},
            "exact": {"type": "boolean"},
        },
    },
    "file_search": {
        "type": "object",
        "properties": {"query_text": _STRING, "top_k": _INTEGER},
    },
    "browser_snapshot": {"type": "object", "properties": {}},
}
TOOLS = [
    {"type": "function", "function": {"name": name, "parameters": parameters}}
    for name, parameters in FUNCTIONS.items()
]
WEATHER = (
    "get_weather",
    {
        "city": 'São Paulo, "SP" <b>\nline {two}',
        "days": 3,
        "units": {"temp": "C"},
        "hours": [1, 2],
        "exact": True,
    },
)
SEARCH = ("file_search", {"query_text": "it's 5 < 6", "top_k": 5})
SNAPSHOT = ("browser_snapshot", {})
CALLS = [WEATHER, SEARCH, SNAPSHOT]


# --- reading them ---------------------------------------------------------------------------------


@pytest.fixture(params=["python", "rust"])
def engine(request, monkeypatch):
    rust = request.param == "rust"
    if rust and not module._RS_AVAILABLE:
        if os.environ.get("PD_REQUIRE_RUST_PARITY") == "1":
            pytest.fail("Compiled Rust accelerator is required for parity acceptance")
        pytest.skip("Rust accelerator not installed")
    monkeypatch.setattr(module, "_RS_AVAILABLE", rust)
    return request.param


def read(parts, model=None, functions=FUNCTIONS, finish="stop", field="content"):
    """What is handed on of a reply that comes in ``parts``: texts of ``field``, or whole deltas."""
    deltas = [{field: part} if isinstance(part, str) else part for part in parts]

    async def raw():
        for delta in deltas:
            yield {"choices": [{"delta": delta}]}
        yield {"choices": [{"delta": {}, "finish_reason": finish}]}
        yield {"_projectdavid_sse_done": True}

    async def go():
        stream = DeltaNormalizer.async_iter_deltas(
            raw(), "run", model=model, functions=functions
        )
        return [event async for event in stream]

    *events, end = asyncio.run(go())
    assert end["type"] == "provider_finish"

    def joined(kind):
        return "".join(e["content"] for e in events if e["type"] == kind)

    made = [e["content"] for e in events if e["type"] == "tool_call"]
    return SimpleNamespace(
        events=events,
        content=joined("content"),
        reasoning=joined("reasoning"),
        blocks=[
            e["content"]
            for e in events
            if e["type"] == "call_arguments" and e["content"]
        ],
        calls=[(call["name"], json.loads(call["arguments"])) for call in made],
        begun=end.get("calls", 0),
        unread=end.get("unread", 0),
        reason=end["reason"],
    )


def told(reply):
    """All that a reader learns of a reply, however its text was cut."""
    return (
        reply.content,
        reply.reasoning,
        reply.calls,
        reply.begun,
        reply.unread,
        reply.reason,
    )


def is_one_call(reply, name, arguments):
    return reply.calls == [(name, arguments)] and (reply.begun, reply.unread) == (1, 0)


# --- every family -----------------------------------------------------------------------------------


@pytest.mark.parametrize("form", FORMS)
def test_every_family_s_calls_are_read(engine, form):
    write, model = FORMS[form]
    words = "" if form in WITHOUT_A_MARK else "I will look."

    reply = read([words + write(CALLS)], model)

    assert reply.calls == CALLS
    assert (reply.begun, reply.unread) == (3, 0)
    assert reply.content.strip() == words
    assert reply.reasoning == ("Let me see." if form == "gpt_oss" else "")
    # every call is handed on as Core's own protocol has it, and none of its values ends the block
    if form != "hermes":
        assert [json.loads(block) for block in reply.blocks] == [
            {"name": name, "arguments": given} for name, given in CALLS
        ]
        assert "<" not in "".join(reply.blocks)


@pytest.mark.parametrize("form", FORMS)
def test_how_the_stream_was_cut_changes_nothing(engine, form):
    write, model = FORMS[form]
    words = "" if form in WITHOUT_A_MARK else "I will look."
    text = words + write(CALLS) + "\n"
    whole = told(read([text], model))

    assert told(read(list(text), model)) == whole
    short = words + write([SEARCH])
    alone = told(read([short], model))
    for at in range(1, len(short)):
        assert told(read([short[:at], short[at:]], model)) == alone, short[:at]


@pytest.mark.parametrize("form", FORMS)
def test_a_model_of_no_known_family_may_write_any_form(engine, form):
    """An operator's own server tells Core a name of its own choice."""
    write, _ = FORMS[form]
    for model in (None, "", "our-own-finetune"):
        assert read([write([SEARCH, WEATHER])], model).calls == [SEARCH, WEATHER]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_call_that_breaks_off_is_counted_and_neither_run_nor_shown(engine, form):
    write, model = FORMS[form]
    words = "" if form in WITHOUT_A_MARK else "I will look."
    text = words + write([SEARCH])
    at = text.index("it's 5") + 4

    for parts in ([text[:at]], list(text[:at])):
        reply = read(parts, model)
        assert reply.calls == []
        assert reply.begun == 1
        if (
            form == "hermes"
        ):  # Core's own way with that tag: the worker tries to read the rest
            continue
        assert (reply.unread, reply.blocks) == (1, [])
        assert reply.content.strip() == words


@pytest.mark.parametrize("form", FORMS)
def test_a_form_that_a_reply_shows_is_no_call(engine, form):
    write, model = FORMS[form]
    shown = write([SEARCH])
    for text in (f"It writes:\n```\n{shown}\n```\nSo it is.", f"It writes `{shown}`."):
        if "\n" in shown.strip() and "```\n" not in text:
            continue  # code between single backticks stands in one line
        if form.startswith("deepseek_v3") and "```json" in shown:
            continue  # its own marks end the block
        for parts in ([text], list(text)):
            reply = read(parts, model)
            assert reply.calls == []
            assert reply.content + "".join(reply.blocks) == text


@pytest.mark.parametrize("form", sorted(IN_THOUGHT))
def test_a_call_among_the_thoughts_is_read_and_the_thoughts_go_on(engine, form):
    write, model = FORMS[form]
    text = f"<think>I look.{write([SEARCH])} And then?</think>Here it is."

    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert is_one_call(reply, *SEARCH)
        assert reply.reasoning.split() == ["I", "look.", "And", "then?"]
        assert reply.content == "Here it is."


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_thought_about_a_form_is_no_call_for_any_other_model(engine, form):
    """Only a model whose own makers read a call there is taken at its word."""
    write, model = FORMS[form]
    text = f"<think>I would write {write([SEARCH])}</think>Done."
    for name in {None, model} - ({model} if form in IN_THOUGHT else set()):
        reply = read([text], name)
        assert (reply.calls, reply.content) == ([], "Done.")
        assert "it's 5 < 6" in json.dumps(reply.reasoning, ensure_ascii=False)


@pytest.mark.parametrize(
    "form, model",
    [
        ("deepseek_v4", "moonshotai/Kimi-K2.5"),
        ("kimi", "deepseek-ai/DeepSeek-V3.2"),
        ("glm", "Qwen/Qwen3-Coder-Next"),
        ("gpt_oss_role", "mistralai/Mistral-7B-Instruct-v0.3"),
        ("mistral_list", "openai/gpt-oss-120b"),
        ("nemotron", "zai-org/GLM-4.7"),
        ("qwen_bare", "google/gemma-4-27b-it"),
    ],
)
def test_the_form_of_another_family_stays_the_text_that_it_is(engine, form, model):
    """A model that speaks of another one's marks does not call anything."""
    write, _ = FORMS[form]
    text = f"The other one writes {write([SNAPSHOT])} there."
    for parts in ([text], list(text)):
        reply = read(parts, model)
        assert (reply.calls, reply.content) == ([], text)


@pytest.mark.parametrize("form", sorted(set(FORMS) - WITHOUT_A_MARK))
def test_words_behind_a_call_are_shown(engine, form):
    write, model = FORMS[form]
    reply = read([write([SEARCH]) + "\nI have asked for it."], model)
    assert is_one_call(reply, *SEARCH)
    assert reply.content.strip() == "I have asked for it."


@pytest.mark.parametrize("form", sorted(set(FORMS) - {"hermes"}))
def test_a_name_that_no_function_can_have_is_never_called(engine, form):
    write, model = FORMS[form]
    reply = read([write([("../../evil", {"query_text": "x"})])], model)
    assert reply.calls == [] and reply.blocks == []


def test_the_two_engines_agree_on_any_text():
    """Marks, names and words in any order, cut anywhere: always the same calls and words."""
    engines = [False, True] if module._RS_AVAILABLE else [False]
    if os.environ.get("PD_REQUIRE_RUST_PARITY") == "1":
        assert engines == [False, True]
    marks = [mark for mark in native._OPENERS + native._OPENS_THE_REPLY]
    marks += [f"</{mark[1:]}" for mark in marks if mark.startswith("<")]
    marks += ["<think>", "</think>", "```", "`", "\n", " ", "word", "get_weather", '"']
    marks += ["{", "}", "[", "]", "|>", f"{BAR}>", '{"city": "a<b"}', "[ARGS]", ";"]
    rng = random.Random(20270101)
    for _ in range(300):
        write, model = rng.choice(list(FORMS.values()))
        text = write(rng.sample(CALLS, 2))
        at = rng.randrange(len(text))
        noise = "".join(rng.choices(marks, k=rng.randint(0, 6)))
        text = text[:at] + noise + text[at + rng.randint(0, 3) :]
        cuts = sorted(rng.sample(range(1, len(text)), 5))
        pieces = [text[a:b] for a, b in zip([0, *cuts], [*cuts, None])]
        found = []
        for rust in engines:
            with pytest.MonkeyPatch.context() as patched:
                patched.setattr(module, "_RS_AVAILABLE", rust)
                found += [told(read(parts, model)) for parts in ([text], pieces)]
        assert all(one == found[0] for one in found), (model, text, cuts)


# --- DeepSeek's markup, as it was seen to go wrong ------------------------------------------------

DEEPSEEK = "deepseek-ai/DeepSeek-V4-Pro"


def tag(kind, attributes="", bar=BAR):
    return f"<{bar}DSML{bar} {kind}{attributes}>"


def close(kind, bar=BAR):
    return f"</{bar}DSML{bar} {kind}>"


def parameter(name, value, attributes=""):
    return tag("parameter", f' name="{name}"{attributes}') + value + close("parameter")


def invoked(name, *inside):
    return tag("invoke", f' name="{name}"') + "".join(inside) + close("invoke")


@pytest.mark.parametrize("bar", [BAR, "|", "?"])
def test_a_call_written_as_a_parameter_inside_our_own_tags_is_read(engine, bar):
    """The reply that DeepSeek gave in the Playground, whose markup a person was shown."""
    text = (
        "<think></think>I have the core candidate facts.\n<fc>\n"
        + tag("parameter", ' name="file_search"', bar)
        + tag("parameter", ' name="query_text" string="true"', bar)
        + "LinkedIn profile details"
        + close("parameter", bar)
        + close("parameter", bar)
        + "\n</fc>\n</fc>"
    )
    for parts in ([text], list(text)):
        reply = read(parts, DEEPSEEK)
        assert is_one_call(
            reply, "file_search", {"query_text": "LinkedIn profile details"}
        )
        assert reply.content.strip() == "I have the core candidate facts."


def test_values_are_what_the_markup_says_they_are(engine):
    calls = (
        tag("calls")
        + invoked("browser_snapshot")
        + invoked(
            "file_search",
            parameter("query_text", "R&D &amp; 5", ' string="true"'),
            parameter("top_k", "5", ' string="false"'),
        )
        + close("calls")
    )
    reply = read([calls], DEEPSEEK)
    # DeepSeek's own reader takes a text as it stands there and resolves no entities in it
    assert reply.calls == [
        ("browser_snapshot", {}),
        ("file_search", {"query_text": "R&D &amp; 5", "top_k": 5}),
    ]


def test_a_value_without_its_type_has_the_type_that_the_function_gives_it(engine):
    call = invoked("file_search", parameter("query_text", "5"), parameter("top_k", "5"))
    assert is_one_call(
        read([call], DEEPSEEK), "file_search", {"query_text": "5", "top_k": 5}
    )
    # and it stays a text where nobody knows the function
    for unknown in ({}, None):
        reply = read([call], DEEPSEEK, functions=unknown)
        assert is_one_call(reply, "file_search", {"query_text": "5", "top_k": "5"})


@pytest.mark.parametrize("around", ["{}", "<fc>{}</fc>"])
def test_arguments_put_together_into_one_are_taken_apart(engine, around):
    given = parameter("arguments", '{"query_text": "x"}', ' string="false"')
    text = around.format(tag("calls") + invoked("file_search", given) + close("calls"))
    assert is_one_call(read([text], DEEPSEEK), "file_search", {"query_text": "x"})


def test_arguments_as_json_in_the_place_of_parameters_are_read(engine):
    text = parameter("file_search", '{"query_text":"AI engineer","top_k":5}')
    reply = read([text], DEEPSEEK)
    assert is_one_call(reply, "file_search", {"query_text": "AI engineer", "top_k": 5})


@pytest.mark.parametrize("around", ["{}", "<fc>{}</fc>"])
def test_the_tag_that_says_no_arguments_and_never_closes_is_read(engine, around):
    odd = f'<{DSML} parameter name="arguments": {{}}{close("parameter")}'
    made = tag("calls") + invoked("browser_snapshot", odd) + close("calls")
    assert is_one_call(read([around.format(made)], DEEPSEEK), "browser_snapshot", {})


def test_a_value_that_holds_our_own_end_tag_does_not_end_the_block(engine):
    call = invoked("file_search", parameter("query_text", "}</fc>", ' string="true"'))
    reply = read([call], DEEPSEEK)
    assert is_one_call(reply, "file_search", {"query_text": "}</fc>"})
    assert "</fc>" not in reply.blocks[0]


def test_calls_between_words_and_beside_our_own_form_are_all_read(engine):
    ours = '<fc>{"name":"existing","arguments":{}}</fc>'
    snapshot = invoked("browser_snapshot")
    reply = read([f"{ours}{snapshot}\nAnd again:\n{snapshot}"], DEEPSEEK)
    assert [name for name, _ in reply.calls] == [
        "existing",
        "browser_snapshot",
        "browser_snapshot",
    ]
    assert reply.content.strip() == "And again:"


@pytest.mark.parametrize(
    "broken",
    [
        tag("invoke", ' name="file_search"')
        + tag("parameter", ' name="query_text"')
        + "x",
        invoked("file_search", *[parameter("query_text", value) for value in "xy"]),
        invoked("file_search", parameter("top_k", "no JSON", ' string="false"')),
        invoked("../../evil"),
        tag("calls") + tag("invoke", ' name="browser_snapshot"') + close("calls"),
        invoked("browser_snapshot", parameter("a", "b"), "random prose"),
        tag("invoke", ' name="broken"') + invoked("file_search", parameter("a", "b")),
        invoked("file_search", tag("script"), "alert(1)", close("script")),
        *[
            invoked(
                "file_search", parameter("a", f'{{"v":{value}}}', ' string="false"')
            )
            for value in ("NaN", "Infinity", "1e400")
        ],
    ],
    ids=[
        "a tag that never closes",
        "a key twice",
        "a value that is no JSON",
        "a name that is none",
        "a wrapper closed over an open call",
        "prose in a call",
        "a call in a call that never closed",
        "a tag that nobody knows",
        "no number",
        "no end",
        "too large a number",
    ],
)
def test_a_broken_call_is_never_run(engine, broken):
    for parts in ([broken], list(broken)):
        reply = read(parts, DEEPSEEK)
        assert (reply.calls, reply.blocks) == ([], [])
        assert reply.begun == 1


def test_words_that_speak_of_the_markup_are_shown(engine):
    for text in (
        f'DeepSeek writes <{DSML}invoke name="x"> there, and then the values.',
        f"The mark is <{DSML} and nothing else.",
        parameter("query_text", "not a tool call") + " is how a value looks.",
    ):
        for parts in ([text], list(text)):
            reply = read(parts, DEEPSEEK)
            assert reply.calls == []
            if "not a tool call" not in text:
                assert reply.content == text


# --- what the other makers' forms allow -----------------------------------------------------------


def test_a_value_keeps_the_line_breaks_that_are_its_own(engine):
    text = "<tool_call>\n<function=file_search>\n<parameter=query_text>\n\n  a\nb\n\n</parameter>\n"
    reply = read([text + "</function>\n</tool_call>"], "Qwen/Qwen3-Coder-Next")
    assert is_one_call(reply, "file_search", {"query_text": "\n  a\nb\n"})


def test_a_value_may_hold_the_marks_of_its_own_form(engine):
    """An agent that works on the code of a parser writes them into files."""
    for value in ("</parameter> is a tag", "<tool_call>", "</tool_call> ends it"):
        call = ("file_search", {"query_text": value})
        for form in ("qwen_coder", "glm", "kimi", "deepseek_v4", "mistral_args"):
            write, model = FORMS[form]
            if form == "glm" and value.startswith("</tool_call>"):
                continue
            assert read(list(write([call])), model).calls == [call], (form, value)


def test_a_json_object_that_opens_a_reply_is_a_call_only_in_the_form_of_one(engine):
    llama = "meta-llama/Llama-3.3-70B-Instruct"
    declared = {"name": "file_search", "parameters": FUNCTIONS["file_search"]}
    for words in (
        _json({"name": "Ada", "parameters": {"age": 3}}),  # no function of that name
        _json(declared),  # the declaration of a function, asked for and written
        _json(declared)[:-20],
        _json({"name": "file_search", "total": 3}),
        "[1, 2, 3]",
        "[file_search](https://example.test) is the function.",
    ):
        for parts in ([words], list(words)):
            reply = read(parts, llama)
            assert (reply.calls, reply.content) == ([], words)


def test_a_function_of_llama_s_own_is_counted_and_not_run(engine):
    text = '<|python_tag|>brave_search.call(query="weather in Paris")<|eom_id|>'
    reply = read([text], "meta-llama/Llama-3.3-70B-Instruct")
    assert (reply.calls, reply.content) == ([], "")
    assert (reply.begun, reply.unread) == (1, 1)


def test_gpt_oss_s_channels_are_told_apart(engine):
    text = (
        "<|channel|>analysis<|message|>Hm.<|end|><|start|>assistant<|channel|>commentary"
        "<|message|>I look it up.<|end|><|start|>assistant<|channel|>commentary "
        'to=functions.file_search <|constrain|>json<|message|>{"query_text": "x"}<|call|>'
    )
    for parts in ([text], list(text)):
        reply = read(parts, "openai/gpt-oss-120b")
        assert is_one_call(reply, "file_search", {"query_text": "x"})
        assert (reply.reasoning, reply.content) == ("Hm.", "I look it up.")


# --- calls that come as data ----------------------------------------------------------------------


def _made(name=None, arguments=None, **more):
    return {
        "tool_calls": [{**more, "function": {"name": name, "arguments": arguments}}]
    }


def test_a_call_that_came_as_data_and_stands_in_the_text_is_one(engine):
    write, model = FORMS["qwen_coder"]
    data = _made("file_search", _json(SEARCH[1]), index=0, id="call_1")
    for parts in ([write([SEARCH]), data], [data, write([SEARCH])]):
        for finish in ("stop", "tool_calls"):
            reply = read(parts, model, finish=finish)
            assert is_one_call(reply, *SEARCH)
            assert len(reply.blocks) == 1


@pytest.mark.parametrize("numbers", [{}, {"index": 0}], ids=["none", "all the same"])
def test_calls_that_their_server_does_not_number_are_told_apart(engine, numbers):
    parts = [
        _made("file_search", '{"query_text": ', id="a", **numbers),
        _made(None, '"x"}', **numbers),
        _made("browser_snapshot", "{}", id="b", **numbers),
    ]
    assert read(parts, finish="tool_calls").calls == [
        ("file_search", {"query_text": "x"}),
        ("browser_snapshot", {}),
    ]


def test_an_engine_hears_of_a_call_while_its_arguments_still_come(engine):
    """A coding Run may be stopped in the middle of a long argument, so each piece is an event."""
    write, model = FORMS["qwen_coder"]
    text = write([("file_search", {"query_text": "x" * 50})])
    at = text.index("xxx")
    reply = read([text[:at], *text[at : at + 50], text[at + 50 :]], model)
    empty = [
        e for e in reply.events if e == {**e, "type": "call_arguments", "content": ""}
    ]
    assert len(empty) >= 50
    assert len(reply.blocks) == 1


# --- those who read on ----------------------------------------------------------------------------


def test_a_worker_s_text_holds_every_call_once_as_core_writes_it():
    """An empty piece of a call opens no block, and two calls one behind the other are two."""

    class Worker(OrchestratorCore):
        stream = _execute_stream_request = _get_client_instance = None

    core, state = object.__new__(Worker), StreamState()
    write, model = FORMS["deepseek_v4"]
    for event in read(list(write([SEARCH, SNAPSHOT])), model).events:
        core._update_stream_state(event, state)
    if state.current_block == "fc":
        state.accumulated += "</fc>"
    parts = state.accumulated.split("</fc>")
    assert parts.pop() == ""
    assert [json.loads(part.strip().removeprefix("<fc>")) for part in parts] == [
        {"name": name, "arguments": given} for name, given in (SEARCH, SNAPSHOT)
    ]


def test_the_functions_that_a_model_was_shown_are_read_from_its_instructions():
    message = f"You are an agent.\ntools:\n{_json(TOOLS)}"
    assert shown_functions(message) == FUNCTIONS
    assert shown_functions(f"{message}\nAnd one more line.") == FUNCTIONS
    for nothing in ("You are an agent.", "tools:\n[{", "tools:\n{}", "", None):
        assert shown_functions(nothing) == {}


def _compatible(parts, model, tools=None):
    async def raw():
        for part in parts:
            yield {"choices": [{"delta": {"content": part}}]}
        yield {"choices": [{"delta": {}, "finish_reason": "stop"}]}
        yield {"_projectdavid_sse_done": True}

    async def go():
        reply = local_reply(raw(), "request", model=model, tools=tools)
        return [event async for event in reply]

    return asyncio.run(go())


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_compatible_route_sends_every_form_as_data(engine, form):
    write, model = FORMS[form]
    events = _compatible([write(CALLS)], model, TOOLS)
    said = "".join(value for kind, value in events if kind == "content")
    assert not said.strip()
    made = [value for kind, value in events if kind == "tool_call"]
    assert [(call["name"], json.loads(call["arguments"])) for call in made] == CALLS
    assert ("finish", "tool_calls") in events


def test_the_compatible_route_reports_a_call_that_nobody_can_read(engine):
    """Its client would take the words before the call for the whole answer."""
    write, model = FORMS["deepseek_v4"]
    text = "I look. " + write([SEARCH])
    with pytest.raises(ProviderProtocolError):
        _compatible([text[: text.index("it's") + 2]], model, TOOLS)
