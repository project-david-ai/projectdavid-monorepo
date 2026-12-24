"""Offline unit tests for Bedrock prompt caching capabilities, validation,
context prefix ordering, and OpenAI-compatible cache_write_tokens reporting.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from src.api.entities_api.clients.bedrock_models import (
    MODELS,
    valid_prompt_cache_breakpoint,
    valid_prompt_cache_options,
)
from src.api.entities_api.clients.managed_vision import prepare_managed_vision_request
from src.api.entities_api.services.coding_tool import extend_system_message
from src.api.entities_api.services.openai_compat_service import usage_body

# Load standalone module directly so tests avoid importing mixins/__init__.py
# (which pulls optional Playwright browser dependencies).
_LOCAL_CAP_PATH = (
    Path(__file__).resolve().parents[2]
    / "src/api/entities_api/orchestration/mixins/local_tool_capability.py"
)
_local_cap_spec = importlib.util.spec_from_file_location(
    "local_tool_capability_cache_test", _LOCAL_CAP_PATH
)
_local_cap = importlib.util.module_from_spec(_local_cap_spec)
_local_cap_spec.loader.exec_module(_local_cap)
build_tool_free_system_message = _local_cap.build_tool_free_system_message


def test_kimi_models_declare_prompt_caching_only():
    caching_models = {m for m, spec in MODELS.items() if spec.prompt_caching}
    assert caching_models == {
        "global.moonshotai.kimi-k3",
        "global.moonshotai.kimi-k3.1",
    }


@pytest.mark.parametrize(
    "options,expected",
    [
        ({"mode": "explicit"}, True),
        ({"mode": "explicit", "ttl": "30m"}, True),
        ({"mode": "implicit"}, False),
        ({"mode": "explicit", "ttl": "5m"}, False),
        ({"mode": "explicit", "extra": 1}, False),
        ("explicit", False),
        ({}, False),
        (None, False),
    ],
)
def test_valid_prompt_cache_options(options, expected):
    assert valid_prompt_cache_options(options) is expected


@pytest.mark.parametrize(
    "breakpoint_obj,expected",
    [
        ({"mode": "explicit"}, True),
        ({"mode": "implicit"}, False),
        ({"mode": "explicit", "ttl": "30m"}, False),
        ({}, False),
        ("explicit", False),
    ],
)
def test_valid_prompt_cache_breakpoint(breakpoint_obj, expected):
    assert valid_prompt_cache_breakpoint(breakpoint_obj) is expected


def test_managed_vision_preserves_breakpoint_only_when_allowed():
    messages = [
        {
            "role": "system",
            "content": [
                {
                    "type": "text",
                    "text": "Stable system prompt",
                    "prompt_cache_breakpoint": {"mode": "explicit"},
                }
            ],
        },
        {"role": "user", "content": "Hello"},
    ]
    # Disallowed by default (e.g. Qwen VL or requests without prompt_cache_options)
    with pytest.raises(ValueError, match="Unsupported text block fields"):
        prepare_managed_vision_request(messages)

    # Allowed strictly when opted in
    out = prepare_managed_vision_request(messages, allow_prompt_cache_breakpoint=True)
    assert out[0]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}

    # Invalid breakpoint value still fails closed
    bad = [
        {
            "role": "system",
            "content": [
                {
                    "type": "text",
                    "text": "Stable system prompt",
                    "prompt_cache_breakpoint": {"mode": "explicit", "ttl": "1h"},
                }
            ],
        }
    ]
    with pytest.raises(ValueError, match="Unsupported text block fields"):
        prepare_managed_vision_request(bad, allow_prompt_cache_breakpoint=True)


def test_tool_free_system_message_places_timestamp_last():
    msg = build_tool_free_system_message({"instructions": "Be concise."})
    assert msg["role"] == "system"
    assert msg["content"].startswith("### ASSISTANT INSTRUCTIONS\n")
    assert "\n\nToday's date and time: " in msg["content"]
    assert msg["content"].index("Be concise.") < msg["content"].index(
        "Today's date and time:"
    )


def test_coding_extend_system_message_keeps_tail_timestamp_and_sorts_tools():
    base = (
        "### OPERATIONAL PROTOCOLS\n\nFollow rules.\n\n"
        "### AVAILABLE TOOLS\n\n"
        'tools:\n[{"type":"function","function":{"name":"z_tool","parameters":{"b":2,"a":1}}}]\n\n'
        "Today's date and time: 2026-12-23 18:00:00 UTC"
    )
    extended = extend_system_message(base, {"mode": "plan", "environment": "standard"})
    assert extended.startswith("### OPERATIONAL PROTOCOLS")
    assert extended.endswith("Today's date and time: 2026-12-23 18:00:00 UTC")
    tools_line = extended.split("tools:\n", 1)[1].split("\n", 1)[0]
    parsed = json.loads(tools_line)
    # Deterministic sorted keys on tool definitions
    assert tools_line == json.dumps(parsed, sort_keys=True)


def test_openai_compat_usage_body_exposes_cache_write_tokens():
    full = usage_body(
        {
            "prompt_tokens": 10000,
            "completion_tokens": 500,
            "total_tokens": 10500,
            "prompt_tokens_details": {
                "cached_tokens": 8000,
                "cache_write_tokens": 1500,
            },
            "completion_tokens_details": {"reasoning_tokens": 200},
        }
    )
    assert full["prompt_tokens_details"] == {
        "cached_tokens": 8000,
        "cache_write_tokens": 1500,
    }
    assert full["completion_tokens_details"] == {"reasoning_tokens": 200}

    # Missing cache_write_tokens stays omitted rather than fabricated as zero
    legacy = usage_body(
        {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": 25},
        }
    )
    assert legacy["prompt_tokens_details"] == {"cached_tokens": 25}
    assert "cache_write_tokens" not in legacy["prompt_tokens_details"]

    # Explicit zero cache_write_tokens is preserved
    zero = usage_body(
        {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": 25, "cache_write_tokens": 0},
        }
    )
    assert zero["prompt_tokens_details"] == {
        "cached_tokens": 25,
        "cache_write_tokens": 0,
    }
